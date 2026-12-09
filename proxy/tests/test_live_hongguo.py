"""实时播放诊断对红果接管层的覆盖测试。

背景：TV 报「无法播放」时，管理台「实时播放诊断」此前一片空白 —— 因为
`/v/api/v1/sys/hgmedia/...` 和 `/v/api/ext/hgtrans/...` 这两条真实取流路径
没进 `_live_stage` 的分类表。分不清「播放器压根没发请求」和「发了被我们
回退了」，只能靠猜。这里把分类和一句话说明固定下来。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as appmod
import hginject as hgi
from conftest import SERIES_RAW


def _token(ep: int = 3, quality: str = "h264", ext: str = "m3u8") -> str:
    import hongguo as hg
    guid = hg.episode_guid(SERIES_RAW["series_id"], ep)
    return hgi.media_path(guid, quality).replace(".m3u8", "." + ext)


class LiveStageTests(unittest.TestCase):
    def test_hgmedia_classified_by_suffix(self):
        base = _token(ext="m3u8")
        self.assertEqual(appmod._live_stage(base)[0], "hls")
        self.assertEqual(appmod._live_stage(base[:-5] + ".mp4")[0], "media")
        self.assertEqual(appmod._live_stage(base[:-5] + ".ts")[0], "seg")

    def test_hgtrans_segment_classified(self):
        stage, origin = appmod._live_stage("/v/api/ext/hgtrans/abcdef123456/seg3.ts")
        self.assertEqual(stage, "seg")
        self.assertEqual(origin, "local")

    def test_non_hongguo_paths_unchanged(self):
        self.assertIsNone(appmod._live_stage("/v/api/v1/admin/whatever")[0])
        self.assertEqual(appmod._live_stage("/v/api/v1/play/play")[0], "play")

    def test_title_marks_episode(self):
        path = _token(ep=7)
        self.assertEqual(appmod._live_title_for(path, None), "红果 第7集")


class LiveNoteTests(unittest.TestCase):
    """一句话说明：清单几条分片 / 直通原始流 / 302 去哪 / token 档位。"""

    class _Resp:
        def __init__(self, media_type="", body=b"", location=""):
            self.media_type = media_type
            self.body = body
            self.headers = {"location": location} if location else {}

    def test_playlist_counts_segments(self):
        path = _token()
        body = (b"#EXTM3U\n#EXTINF:6,\na.ts\n#EXTINF:6,\nb.ts\n"
                b"#EXT-X-ENDLIST\n")
        note = appmod._hg_live_note(
            None, 200, path,
            self._Resp("application/vnd.apple.mpegurl", body))
        self.assertIn("清单 2 分片", note)

    def test_raw_mp4_means_no_transcode(self):
        path = _token(quality="", ext="mp4")
        note = appmod._hg_live_note(None, 200, path, self._Resp("video/mp4"))
        self.assertIn("直通原始流", note)

    def test_redirect_reports_m3u8(self):
        path = _token(quality="", ext="mp4")
        note = appmod._hg_live_note(
            None, 302, path,
            self._Resp(location="/v/api/v1/sys/hgmedia/abc.m3u8"))
        self.assertIn("302", note)
        self.assertIn("m3u8", note)

    def test_token_quality_prefixed(self):
        path = _token()
        note = appmod._hg_live_note(
            None, 200, path,
            self._Resp("application/vnd.apple.mpegurl", b"#EXTM3U\n#EXTINF:6,\n"))
        self.assertTrue(note.startswith("token档 h264"))


if __name__ == "__main__":
    unittest.main()
