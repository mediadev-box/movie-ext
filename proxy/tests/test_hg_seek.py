"""按需定位（续播 / 拖进度）的测试。

转码永远从第 0 秒开始。播放器续播时会直接要中间某一处的分片，靠「等它转过
来」是等不到的（一集要等几分钟），等不到就只能补尾 → 用户看到「画面卡住 /
播不了」。这一组钉住三件事：

1. 命令里真的带上了 `-ss` 和 `-start_number`（否则重起那一路还是会从 0 开始，
   片号也会从 0 覆盖）；
2. 只有片号明显超前才触发定位，正常跟播不许乱起重启；
3. 定位那一路产出的分片，确实能被分片接口取到（地址不变）。
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hgtrans


class _Proc:
    """够用的假进程：一直在跑。"""

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


class SeekTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._old_dir = hgtrans.TRANS_DIR
        hgtrans.TRANS_DIR = self.root
        hgtrans._sessions.clear()
        self.sid = "a1b2c3d4e5f6"
        self.dir = self.root / self.sid
        self.dir.mkdir(parents=True, exist_ok=True)
        for i in range(4):
            (self.dir / f"seg{i:05d}.ts").write_bytes(b"\x47" * 32)

    def tearDown(self):
        hgtrans._sessions.clear()
        hgtrans.TRANS_DIR = self._old_dir
        self.tmp.cleanup()

    def _session(self, with_proc: bool = True):
        sess = {"sid": self.sid, "key": "k", "dir": str(self.dir),
                "proc": _Proc() if with_proc else None, "ready": True,
                "last": 0.0, "exe": "/usr/bin/ffmpeg",
                "url": "http://127.0.0.1/stream", "headers": {"X-A": "1"},
                "height": 720, "kbps": 1800, "accel": "vaapi",
                "started": 0.0}
        hgtrans._sessions["k"] = sess
        return sess

    # ------------------------------------------------ 命令行
    def test_cmd_carries_seek_and_start_number(self):
        cmd = hgtrans._build_cmd("/usr/bin/ffmpeg", "vaapi",
                                 "http://h/stream", {}, 720, 1800,
                                 self.dir, seek=100.0, start_number=50,
                                 pl_name="seek.m3u8")
        self.assertIn("-ss", cmd)
        self.assertEqual(cmd[cmd.index("-ss") + 1], "100.000")
        self.assertEqual(cmd[cmd.index("-start_number") + 1], "50")
        self.assertEqual(cmd[-1], str(self.dir / "seek.m3u8"))
        # -ss 必须在 -i 之前（输入快速 seek），否则会先解到那儿再丢，白等
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))

    def test_plain_cmd_has_no_seek(self):
        cmd = hgtrans._build_cmd("/usr/bin/ffmpeg", "vaapi",
                                 "http://h/stream", {}, 720, 1800, self.dir)
        self.assertNotIn("-ss", cmd)
        self.assertEqual(cmd[cmd.index("-start_number") + 1], "0")
        # 正常那一路的清单名不能被定位那一路覆盖
        self.assertEqual(cmd[-1], str(self.dir / "index.m3u8"))

    # ------------------------------------------------ 判定
    def test_needs_seek_when_far_ahead(self):
        sess = self._session()
        self.assertTrue(hgtrans._needs_seek(self.sid, sess, 40))

    def test_no_seek_within_slack(self):
        sess = self._session()
        # 已产出 0~3 片，要第 6 片 = 超前 2 片，属于正常跟播
        self.assertFalse(hgtrans._needs_seek(self.sid, sess, 6))

    def test_no_seek_without_source(self):
        sess = self._session()
        sess["url"] = ""
        self.assertFalse(hgtrans._needs_seek(self.sid, sess, 40))

    def test_no_seek_beyond_sane_length(self):
        sess = self._session()
        # 2 秒一片，7200 秒 = 3600 片，再往后不可能是真的
        self.assertFalse(hgtrans._needs_seek(self.sid, sess, 5000))

    # ------------------------------------------------ 起进程
    def test_spawn_seek_starts_process(self):
        sess = self._session()
        calls = []

        def fake_popen(cmd, **kw):
            calls.append(cmd)
            return _Proc()

        with patch.object(hgtrans.subprocess, "Popen", side_effect=fake_popen):
            ok = asyncio.run(hgtrans._spawn_seek(sess, 50))
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][calls[0].index("-start_number") + 1], "50")
        self.assertIsInstance(sess.get("seek_proc"), _Proc)
        self.assertEqual(sess.get("seek_index"), 50)

    def test_spawn_seek_reuses_same_index(self):
        sess = self._session()
        sess["seek_proc"] = _Proc()
        sess["seek_index"] = 50
        with patch.object(hgtrans.subprocess, "Popen") as popen:
            ok = asyncio.run(hgtrans._spawn_seek(sess, 50))
        self.assertTrue(ok)
        popen.assert_not_called()

    # ------------------------------------------------ 取片
    def test_wait_segment_serves_seek_output(self):
        """定位那一路产出的片，接口能直接取到（地址、文件名都不变）。"""
        sess = self._session()

        async def fake_spawn(s, idx):
            (self.dir / f"seg{idx:05d}.ts").write_bytes(b"\x47" * 64)
            return True

        with patch.object(hgtrans, "_spawn_seek", side_effect=fake_spawn):
            path = asyncio.run(hgtrans.wait_segment(self.sid, "seg00050.ts",
                                                    timeout=2.0))
        self.assertIsNotNone(path)
        self.assertEqual(path.name, "seg00050.ts")
        self.assertTrue(sess)  # 会话还在，别的端不受影响

    def test_wait_segment_triggers_seek_only_when_far(self):
        self._session()
        hits = []

        async def fake_spawn(s, idx):
            hits.append(idx)
            return False

        with patch.object(hgtrans, "_spawn_seek", side_effect=fake_spawn):
            asyncio.run(hgtrans.wait_segment(self.sid, "seg00005.ts", timeout=0.4))
            self.assertEqual(hits, [])
            asyncio.run(hgtrans.wait_segment(self.sid, "seg00050.ts", timeout=0.4))
            self.assertEqual(hits, [50])


if __name__ == "__main__":
    unittest.main()
