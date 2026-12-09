"""「这一集多长」只能有一个口径。

「播 2 秒自动跳下一集」和「播 1 秒一直转圈」两个 BUG 会来回轮着出现，机制是
同一个：时长有两个来源（转码清单按一个算片数、播放器载荷按另一个显示进度），
两边都不可靠、还各算各的。这里把三个入口都钉死：

* 上游 duration 单位不明（2 = 2 秒还是 2 分钟？）→ 一律当「不知道」；
* 实测到真值之后，播放器载荷必须用真值，不能被上游的 0/2 覆盖；
* 清单声明的片数已经少于已产出的片数 → 拒绝生成，宁可退回 EVENT。
"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hginject as hgi
import hgtrans
import hongguo as hg


class SaneSecondsTests(unittest.TestCase):
    def test_seconds_pass_through(self):
        self.assertAlmostEqual(hg.sane_seconds(133), 133.0)
        self.assertAlmostEqual(hg.sane_seconds("95"), 95.0)

    def test_milliseconds_normalized(self):
        self.assertAlmostEqual(hg.sane_seconds(133000), 133.0)

    def test_minutes_style_value_is_unknown(self):
        # 上游写「2」既可能是 2 秒也可能是 2 分钟，无从判断 —— 当不知道，
        # 绝不能当成 2 秒（那样清单只有 1 片、播放器 2 秒就收尾）。
        self.assertEqual(hg.sane_seconds(2), 0.0)
        self.assertEqual(hg.sane_seconds(3), 0.0)

    def test_zero_and_garbage(self):
        self.assertEqual(hg.sane_seconds(0), 0.0)
        self.assertEqual(hg.sane_seconds(None), 0.0)
        self.assertEqual(hg.sane_seconds(""), 0.0)
        self.assertEqual(hg.sane_seconds("abc"), 0.0)
        self.assertEqual(hg.sane_seconds(-5), 0.0)

    def test_absurdly_long_is_unknown(self):
        # 8000 秒既超过 2 小时上限，÷1000 只有 8 秒（也落不进区间）→ 不知道
        self.assertEqual(hg.sane_seconds(8000), 0.0)


class EpisodeIngestDurationTests(unittest.TestCase):
    def test_bogus_duration_dropped_at_ingest(self):
        ep = hg.episode_from_raw({"vid": "v1", "duration": 2}, "9", 0)
        self.assertEqual(ep.duration, 0)

    def test_ms_duration_normalized_at_ingest(self):
        ep = hg.episode_from_raw({"vid": "v1", "duration": 133000}, "9", 0)
        self.assertEqual(ep.duration, 133)

    def test_seconds_kept(self):
        ep = hg.episode_from_raw({"vid": "v1", "duration": 133}, "9", 0)
        self.assertEqual(ep.duration, 133)


class TrustedDurationTests(unittest.TestCase):
    def setUp(self):
        self._saved = dict(hgi._TRUSTED_DUR)
        hgi._TRUSTED_DUR.clear()

    def tearDown(self):
        hgi._TRUSTED_DUR.clear()
        hgi._TRUSTED_DUR.update(self._saved)

    def test_note_rejects_bogus(self):
        self.assertEqual(hgi.note_duration("hg:s9:e1", 2), 0.0)
        self.assertEqual(hgi.known_duration("hg:s9:e1"), 0.0)

    def test_note_and_read(self):
        self.assertEqual(hgi.note_duration("hg:s9:e2", 133), 133.0)
        self.assertEqual(hgi.known_duration("hg:s9:e2"), 133.0)

    def test_item_duration_prefers_measured(self):
        hgi.note_duration("hg:s9:e3", 133)
        ep = hg.HgEpisode("9", 3, "第3集", vid="v3", duration=0)
        self.assertEqual(hgi.item_duration("hg:s9:e3", ep), 133)

    def test_item_duration_falls_back_to_meta(self):
        ep = hg.HgEpisode("9", 4, "第4集", vid="v4", duration=95)
        self.assertEqual(hgi.item_duration("hg:s9:e4", ep), 95)

    def test_item_duration_never_small_when_unknown(self):
        # 上游说 2（分钟/秒不明）→ 载荷给 0（未知），而不是 2
        ep = hg.HgEpisode("9", 5, "第5集", vid="v5", duration=2)
        self.assertEqual(hgi.item_duration("hg:s9:e5", ep), 0)

    def test_episode_item_carries_measured_duration(self):
        brief = {"guid": "hg:s9", "series_id": "9", "episode_count": 10}
        ep = hg.HgEpisode("9", 1, "第1集", vid="v1", duration=0)
        hgi.note_duration(ep.guid, 133)
        with patch.object(hgi, "brief_of", lambda s: brief):
            row = hgi.episode_item(brief, ep)
        self.assertEqual(row["duration"], 133)


class VodProducedGuardTests(unittest.TestCase):
    def test_over_produced_declares_nothing(self):
        """已产出 70 片，却按 133 秒声明的 66 片 → 时长被低估，不许发。"""
        with tempfile.TemporaryDirectory() as td:
            for i in range(70):
                (Path(td) / f"seg{i:05d}.ts").write_bytes(b"ts")
            with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                self.assertEqual(
                    hgtrans.playlist_text_vod("x", "http://h", 133.0), "")

    def test_produced_within_declaration_ok(self):
        with tempfile.TemporaryDirectory() as td:
            for i in range(5):
                (Path(td) / f"seg{i:05d}.ts").write_bytes(b"ts")
            with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                text = hgtrans.playlist_text_vod("x", "http://h", 133.0)
            # 133 秒 / 2 秒 = 66.5 → 67 片，最后一片是余数 1 秒。
            # 向下取整会把尾巴整片丢掉，观感就是「这一集少了几秒」。
            self.assertEqual(text.count("#EXTINF"), 67)
            self.assertTrue(text.rstrip().endswith("#EXT-X-ENDLIST"))

    def test_declared_durations_sum_to_real_length(self):
        """清单声明的总时长必须等于真实时长，不能少报一截。"""
        with tempfile.TemporaryDirectory() as td:
            with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                text = hgtrans.playlist_text_vod("x", "http://h", 133.0)
        total = sum(float(line.split(":", 1)[1].rstrip(","))
                    for line in text.splitlines() if line.startswith("#EXTINF:"))
        self.assertAlmostEqual(total, 133.0, places=3)

    def test_seg_count_matches_dir(self):
        with tempfile.TemporaryDirectory() as td:
            for i in range(7):
                (Path(td) / f"seg{i:05d}.ts").write_bytes(b"ts")
            with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                self.assertEqual(hgtrans.seg_count("x"), 7)

    def test_bogus_total_gives_empty(self):
        self.assertEqual(hgtrans.playlist_text_vod("x", "http://h", 2.0), "")
        self.assertEqual(hgtrans.playlist_text_vod("x", "http://h", 0.0), "")


class CompletenessTests(unittest.TestCase):
    """「整集转完了」不能只看退出码：中途断流也会 0 退出，提前补 ENDLIST 就是秒切。"""

    def test_short_run_not_complete_when_expect_known(self):
        text = "#EXTM3U\n" + "#EXTINF:2.000,\nx.ts\n" * 15   # 30 秒
        self.assertTrue(hgtrans.is_complete(0, text))          # 只有 20 秒下限时算完成
        self.assertFalse(hgtrans.is_complete(0, text, 133.0))  # 知道该有 133 秒 → 不算

    def test_full_run_complete(self):
        text = "#EXTM3U\n" + "#EXTINF:2.000,\nx.ts\n" * 66
        self.assertTrue(hgtrans.is_complete(0, text, 133.0))

    def test_note_expected_blocks_premature_endlist(self):
        import time as _t
        with tempfile.TemporaryDirectory() as td:
            raw = "#EXTM3U\n" + "#EXTINF:2.000,\nseg00000.ts\n" * 15
            (Path(td) / "index.m3u8").write_text(raw, encoding="utf-8")

            class _P:
                def poll(self):
                    return 0

            saved = dict(hgtrans._sessions)
            try:
                hgtrans._sessions.clear()
                hgtrans._sessions["k"] = {"sid": "s_exp", "proc": _P(),
                                          "dir": td, "last": _t.time(),
                                          "ready": True}
                hgtrans.note_expected("s_exp", 133)
                with patch.object(hgtrans, "_sid_dir", lambda sid: Path(td)):
                    text = hgtrans.playlist_text("s_exp", "http://h")
                self.assertNotIn("#EXT-X-ENDLIST", text)
            finally:
                hgtrans._sessions.clear()
                hgtrans._sessions.update(saved)


class SourceDurationGuardTests(unittest.TestCase):
    def test_implausible_probe_result_rejected(self):
        import subprocess as sp

        class _R:
            stderr = "  Duration: 00:00:02.00, start: 0.000000, bitrate: 800 kb/s"
            stdout = ""

        hgtrans._src_dur.clear()
        with patch.object(hgtrans, "_find_ffmpeg", lambda: "/bin/ffmpeg"), \
                patch.object(sp, "run", lambda *a, **k: _R()):
            secs = asyncio.run(hgtrans.source_duration("http://src/tiny"))
        self.assertEqual(secs, 0.0)


if __name__ == "__main__":
    unittest.main()