"""整集 MP4 交付：给不认直播清单的老播放器的兜底方案。

现场证据：Android 5.1 的老盒子拿到转码 HLS 清单后，播完手上那几片就判
「这一集结束」，2 秒自动跳下一集。它不会重拉清单，所以边转边播这条路对
它走不通 —— 只能整集转完、当一个普通 MP4 交给它。

这些测试盯住三件事：
1. 命令行是「转成 MP4 文件」而不是「切 HLS」，且 moov 前置（未下完就能播）；
2. 时长/完整性判定：上游断流只出 2 秒的产物绝不当成整集；
3. 交付路径与文件路径一一对应（.mp4 后缀 ↔ 真 MP4）。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hgtrans
import hginject as hgi

SERIES = "700001"
EP = 3


def _media_path(quality="h264", delivery="hls"):
    """接管层路径（真实 token 格式：s<series>:e<ep>:档位:决定位）。"""
    guid = hgi.hg.media_guid(hgi.hg.episode_guid(SERIES, EP))
    # 决定位照着「h264 档＝这次转码」传：现实里这段地址就是载荷出口
    # 定完转不转才发的，h264 档正是勾了转码的端。
    return hgi.media_path(guid, quality, delivery,
                          transcode=(quality == "h264"))


def _relay(quality="h264", delivery="mp4"):
    return hgi.parse_media_path(_media_path(quality, delivery))


class Mp4CmdTests(unittest.TestCase):
    def test_cmd_writes_single_mp4_not_hls(self):
        cmd = hgtrans._build_mp4_cmd("/usr/bin/ffmpeg", "soft",
                                     "http://src/a.m3u8", {"a": "b"},
                                     720, 1800, Path("/tmp/out.mp4"))
        self.assertNotIn("-hls_time", cmd)
        self.assertNotIn("index.m3u8", " ".join(cmd))
        self.assertEqual(str(cmd[-1]), str(Path("/tmp/out.mp4")))
        self.assertIn("-f", cmd)
        self.assertEqual(cmd[cmd.index("-f") + 1], "mp4")
        # moov 前置：边下边播、未下完也能拖动
        self.assertIn("+faststart", cmd)

    def test_cmd_keeps_headers_and_codec_chain(self):
        cmd = hgtrans._build_mp4_cmd("/usr/bin/ffmpeg", "vaapi",
                                     "http://src/a.m3u8", {"Referer": "x"},
                                     720, 1800, Path("/tmp/out.mp4"))
        joined = " ".join(cmd)
        self.assertIn("Referer: x", joined)
        self.assertIn("h264_vaapi", joined)


class DurationTests(unittest.TestCase):
    def test_parse_duration_from_ffmpeg_log(self):
        import subprocess as sp

        class _R:
            stderr = ("  Duration: 00:02:13.45, start: 0.000000, bitrate: 900 kb/s")
            returncode = 1

        with patch.object(hgtrans, "_find_ffmpeg", lambda: "ffmpeg"), \
                patch.object(sp, "run", lambda *a, **k: _R()):
            secs = hgtrans._media_duration(Path("x.mp4"))
        self.assertAlmostEqual(secs, 133.45, places=2)

    def test_unreadable_duration_is_zero(self):
        import subprocess as sp

        class _R:
            stderr = "Invalid data found when processing input"
            returncode = 1

        with patch.object(hgtrans, "_find_ffmpeg", lambda: "ffmpeg"), \
                patch.object(sp, "run", lambda *a, **k: _R()):
            self.assertEqual(hgtrans._media_duration(Path("x.mp4")), 0.0)

    def test_no_ffmpeg_is_zero(self):
        with patch.object(hgtrans, "_find_ffmpeg", lambda: ""):
            self.assertEqual(hgtrans._media_duration(Path("x.mp4")), 0.0)


class ReadyTests(unittest.TestCase):
    """只有「跑完了 + 文件够大 + 时长够一集」才算可用。"""

    def _sess(self, td, size=200000, rc=0, secs=None):
        f = Path(td) / "out.mp4"
        f.write_bytes(b"0" * size)
        return {"proc": object(), "rc": rc, "dir": td, "secs": secs,
                "_rc": rc}

    def test_short_output_not_ready(self):
        with tempfile.TemporaryDirectory() as td:
            sess = self._sess(td, secs=2.0)
            with patch.object(hgtrans, "_proc_returncode", lambda s: 0):
                self.assertFalse(hgtrans._mp4_ready(sess))

    def test_full_output_ready(self):
        with tempfile.TemporaryDirectory() as td:
            sess = self._sess(td, secs=132.0)
            with patch.object(hgtrans, "_proc_returncode", lambda s: 0):
                self.assertTrue(hgtrans._mp4_ready(sess))

    def test_nonzero_exit_not_ready(self):
        with tempfile.TemporaryDirectory() as td:
            sess = self._sess(td, secs=132.0)
            with patch.object(hgtrans, "_proc_returncode", lambda s: 1):
                self.assertFalse(hgtrans._mp4_ready(sess))

    def test_tiny_or_missing_file_not_ready(self):
        with tempfile.TemporaryDirectory() as td:
            sess = self._sess(td, size=1024, secs=132.0)
            with patch.object(hgtrans, "_proc_returncode", lambda s: 0):
                self.assertFalse(hgtrans._mp4_ready(sess))
            with patch.object(hgtrans, "_proc_returncode", lambda s: 0):
                self.assertFalse(hgtrans._mp4_ready({"proc": object(),
                                                     "dir": td + "/nope"}))


class PathTests(unittest.TestCase):
    def test_mp4_delivery_uses_mp4_suffix(self):
        relay = _relay()
        hls = _media_path("h264", "hls")
        mp4 = _media_path("h264", "mp4")
        self.assertTrue(hls.endswith(".m3u8"))
        self.assertTrue(mp4.endswith(".mp4"))
        # 两种后缀都要能被解析回同一集，转发路由才不用查表
        self.assertEqual(hgi.parse_media_path(mp4).episode, relay.episode)
        self.assertEqual(hgi.parse_media_path(hls).episode, relay.episode)

    def test_non_transcode_is_mp4(self):
        self.assertTrue(_media_path("1080p").endswith(".mp4"))

    def test_mp4_payload_declares_mp4(self):
        ep_guid = hgi.hg.episode_guid(SERIES, EP)
        guid = hgi.hg.media_guid(ep_guid)
        brief = {"guid": ep_guid, "title": "测试短剧", "series_id": SERIES,
                 "ancestor_name": "测试短剧"}
        with patch.object(hgi, "brief_of", lambda s: brief):
            data = hgi.stream_list(guid, quality="h264", delivery="mp4")
            vs = data["video_streams"][0]
            self.assertEqual(vs["wrapper"], "MP4")
            self.assertEqual(vs["codec_name"], "h264")
            self.assertEqual(data["files"][0]["path"], _media_path("h264", "mp4"))
            # HLS 交付时同一集必须换成清单载荷，别两套说辞混着发
            hls = hgi.stream_list(guid, quality="h264", delivery="hls")
            self.assertEqual(hls["video_streams"][0]["wrapper"], "HLS")
            self.assertTrue(hls["files"][0]["path"].endswith(".m3u8"))

    def test_file_of_path_only_when_ready(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.mp4"
            path.write_bytes(b"0" * 200000)
            relay = _relay()
            key = hgtrans._mp4_key(relay)
            sess = {"proc": object(), "dir": td, "secs": 132.0,
                    "last": 0, "sid": "x"}
            with patch.object(hgtrans, "_proc_returncode", lambda s: 0), \
                    patch.dict(hgtrans._mp4_sessions, {key: sess}):
                got = hgtrans.mp4_file_of_path(_media_path("h264", "mp4"))
                self.assertEqual(got, str(path))
                # 还在转（没有退出码）→ 不能交半成品
                with patch.object(hgtrans, "_proc_returncode", lambda s: None):
                    self.assertEqual(hgtrans.mp4_file_of_path(
                        _media_path("h264", "mp4")), "")


class GcTests(unittest.TestCase):
    def test_idle_mp4_sessions_are_reclaimed(self):
        import time as _t
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "out.mp4"
            f.write_bytes(b"0" * 65536)
            old = {"proc": object(), "dir": td, "last": _t.time() - 99999}
            saved_mp4 = dict(hgtrans._mp4_sessions)
            saved_hls = dict(hgtrans._sessions)
            try:
                hgtrans._mp4_sessions.clear()
                hgtrans._mp4_sessions["k1"] = old
                hgtrans._sessions.clear()
                hgtrans._gc()
                self.assertNotIn("k1", hgtrans._mp4_sessions)
            finally:
                hgtrans._mp4_sessions.clear()
                hgtrans._mp4_sessions.update(saved_mp4)
                hgtrans._sessions.clear()
                hgtrans._sessions.update(saved_hls)
            self.assertFalse(f.exists())


class InlineWaitTests(unittest.TestCase):
    """请求路径上不能死等整集：等不到就交回「还在转」，先用别的顶住。

    实机教训：等在请求里 100 秒，播放器早就自己判超时，用户看到的是
    「无法播放」——比原来的问题还严重。
    """

    def test_wait_zero_returns_immediately_and_keeps_job(self):
        import asyncio

        class _Proc:
            returncode = None

        relay = _relay()
        key = hgtrans._mp4_key(relay)
        saved = dict(hgtrans._mp4_sessions)
        try:
            hgtrans._mp4_sessions.clear()
            with patch.object(hgtrans, "probe", lambda: {
                    "ready": True, "ffmpeg": "/usr/bin/ffmpeg",
                    "encoder": "h264_vaapi"}), \
                    patch.object(hgtrans, "_accel_chain", lambda p: ["soft"]), \
                    patch.object(hgtrans.subprocess, "Popen",
                                 lambda *a, **k: _Proc()):
                path, why = asyncio.run(hgtrans.ensure_mp4(
                    relay, "http://src/a.m3u8", {}, wait=0.0))
            self.assertEqual(path, "")
            self.assertIn("还在转", why)
            # 会话必须留着继续转，别因为这次没等到就把它杀掉
            self.assertIn(key, hgtrans._mp4_sessions)
        finally:
            for s in hgtrans._mp4_sessions.values():
                hgtrans._clear_dir(Path(s.get("dir") or ""))
            hgtrans._mp4_sessions.clear()
            hgtrans._mp4_sessions.update(saved)


class VodPlaylistTests(unittest.TestCase):
    """整集时长已知时给 VOD 清单：一次声明整集，播放器不会读几片就收尾。"""

    def test_vod_lists_every_segment_and_ends(self):
        text = hgtrans.playlist_text_vod("abc", "http://h", 133.0)
        self.assertIn("#EXT-X-PLAYLIST-TYPE:VOD", text)
        self.assertTrue(text.rstrip().endswith("#EXT-X-ENDLIST"))
        # 向上取整：最后一片用余数时长，尾巴那半片不再被丢掉（少几秒就是它）
        self.assertEqual(text.count("#EXTINF"), 67)      # ceil(133/2)
        self.assertIn("http://h/v/api/v1/sys/hgtrans/abc/seg00066.ts", text)
        self.assertEqual(text.count(".ts"), 67)

    def test_unknown_duration_gives_empty(self):
        self.assertEqual(hgtrans.playlist_text_vod("abc", "", 0.0), "")

    def test_wait_segment_returns_existing(self):
        import asyncio
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "seg00000.ts").write_bytes(b"ts")
            with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                got = asyncio.run(hgtrans.wait_segment("x", "seg00000.ts"))
            self.assertEqual(got, Path(td) / "seg00000.ts")

    def test_wait_segment_gives_up_when_job_dead(self):
        """会话已经结束、片也没出来 → 立刻 404，别让播放器一直吊着。"""
        import asyncio
        import time as _t
        with tempfile.TemporaryDirectory() as td:
            saved = dict(hgtrans._sessions)
            try:
                hgtrans._sessions.clear()
                hgtrans._sessions["k"] = {"sid": "dead1", "proc": None,
                                          "dir": td, "last": _t.time()}
                t0 = _t.time()
                with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                    got = asyncio.run(hgtrans.wait_segment("dead1",
                                                           "seg00009.ts"))
                self.assertIsNone(got)
                self.assertLess(_t.time() - t0, 3.0)
            finally:
                hgtrans._sessions.clear()
                hgtrans._sessions.update(saved)


class CmdHygieneTests(unittest.TestCase):
    """转码命令的几个「一错就全废」的点。"""

    def test_no_hwaccel_with_hwupload(self):
        # 硬解出来的是 GPU 帧，后面又写 scale+hwupload（要 CPU 帧）→ ffmpeg
        # 当场报错退出，表现就是「转码触发了，一个切片都没有」。
        args = hgtrans._input_args("vaapi", "http://x/a.m3u8", {})
        self.assertNotIn("-hwaccel", args)
        self.assertNotIn("-hwaccel_device", args)

    def test_reconnect_enabled(self):
        args = hgtrans._input_args("soft", "http://x/a.m3u8", {})
        self.assertIn("-reconnect", args)
        self.assertIn("-reconnect_streamed", args)

    def test_reconnect_only_for_http(self):
        # 本地文件（离线预热/诊断样本）喂 -reconnect，ffmpeg 会直接
        # 「Option reconnect not found.」退出，转码一路都起不来。
        args = hgtrans._input_args("soft", "/tmp/src.mp4", {})
        self.assertNotIn("-reconnect", args)
        self.assertNotIn("-reconnect_streamed", args)
        self.assertIn("/tmp/src.mp4", args)
        self.assertNotIn("-reconnect", hgtrans._input_args("soft", "", {}))

    def test_vaapi_device_declared_for_upload(self):
        # hwupload 没有设备引用会直接报
        # "A hardware device reference is required to upload frames to"
        args = hgtrans._input_args("vaapi", "http://x/a.m3u8", {})
        self.assertIn("-vaapi_device", args)
        self.assertLess(args.index("-vaapi_device"), args.index("-i"))
        self.assertNotIn("-vaapi_device",
                         hgtrans._input_args("soft", "http://x/a.m3u8", {}))

    def test_headers_before_input(self):
        args = hgtrans._input_args("soft", "http://x/a.m3u8", {"Referer": "r"})
        self.assertLess(args.index("-headers"), args.index("-i"))

    def test_bad_accel_is_skipped(self):
        p = {"vaapi": True, "qsv": True}
        self.assertEqual(hgtrans._accel_chain(p)[0], "vaapi")
        saved = dict(hgtrans._accel_bad)
        try:
            hgtrans._accel_bad["vaapi"] = __import__("time").time()
            chain = hgtrans._accel_chain(p)
            self.assertNotIn("vaapi", chain)
            self.assertEqual(chain[0], "qsv")
        finally:
            hgtrans._accel_bad.clear()
            hgtrans._accel_bad.update(saved)


class SourceDurationTests(unittest.TestCase):
    def test_parses_duration_from_probe(self):
        import asyncio
        import subprocess as sp

        class _R:
            stderr = "  Duration: 00:01:53.00, start: 0.000000, bitrate: 1200 kb/s"
            stdout = ""

        hgtrans._src_dur.clear()
        with patch.object(hgtrans, "_find_ffmpeg", lambda: "/bin/ffmpeg"), \
                patch.object(sp, "run", lambda *a, **k: _R()):
            secs = asyncio.run(hgtrans.source_duration("http://src/x.m3u8"))
        self.assertAlmostEqual(secs, 113.0, places=1)

    def test_live_stream_gives_zero(self):
        import asyncio
        import subprocess as sp

        class _R:
            stderr = "  Duration: N/A, start: 0.000000, bitrate: N/A"
            stdout = ""

        hgtrans._src_dur.clear()
        with patch.object(hgtrans, "_find_ffmpeg", lambda: "/bin/ffmpeg"), \
                patch.object(sp, "run", lambda *a, **k: _R()):
            self.assertEqual(
                asyncio.run(hgtrans.source_duration("http://src/live")), 0.0)


    def test_missing_tail_reuses_last_segment(self):
        """片尾那几片不存在时用最后一片顶住：404 会让播放器「播放出错」。"""
        import asyncio
        import time as _t
        with tempfile.TemporaryDirectory() as td:
            for i in range(3):
                (Path(td) / f"seg{i:05d}.ts").write_bytes(b"ts")
            saved = dict(hgtrans._sessions)
            try:
                hgtrans._sessions.clear()
                hgtrans._sessions["k"] = {"sid": "s1", "proc": None,
                                          "dir": td, "last": _t.time()}
                with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                    got = asyncio.run(hgtrans.wait_segment("s1", "seg00009.ts"))
                self.assertEqual(got, Path(td) / "seg00002.ts")
            finally:
                hgtrans._sessions.clear()
                hgtrans._sessions.update(saved)


if __name__ == "__main__":
    unittest.main()
