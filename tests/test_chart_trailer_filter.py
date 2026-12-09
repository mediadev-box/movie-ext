"""热门榜不把「预告片/花絮」当正片：不绑定、踢掉旧绑定、列表里收起没有正片的条目。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import app as appmod


def _brief(title, remarks="", lines=1):
    return {
        "guid": "og", "title": title, "year": "2025", "remarks": remarks,
        "lines": {"wujin::wjm3u8": [
            {"title": f"第{i + 1:02d}集", "url": f"https://w.test/{i}.m3u8",
             "direct": True} for i in range(lines)]},
    }


CHART_ITEM = {"guid": "cg", "cat": "movie", "title": "顾炎武", "year": "2025"}


class TrailerBriefDetectTests(unittest.TestCase):
    def test_trailer_remarks_and_title(self):
        self.assertTrue(appmod._is_trailer_brief(_brief("顾炎武", "预告片")))
        self.assertTrue(appmod._is_trailer_brief(_brief("顾炎武预告片")))
        self.assertTrue(appmod._is_trailer_brief(_brief("顾炎武 预告")))
        self.assertTrue(appmod._is_trailer_brief(_brief("顾炎武", "花絮")))
        self.assertTrue(appmod._is_trailer_brief(_brief("顾炎武", "HD 抢先版")))

    def test_normal_film_is_not_trailer(self):
        self.assertFalse(appmod._is_trailer_brief(_brief("顾炎武")))
        self.assertFalse(appmod._is_trailer_brief(_brief("顾炎武", "正片")))
        self.assertFalse(appmod._is_trailer_brief(_brief("顾炎武", "HD 中字")))
        # 别把片名里的「预告」两个字当预告片：《预告犯》是正片
        self.assertFalse(appmod._is_trailer_brief(_brief("预告犯")))
        self.assertFalse(appmod._is_trailer_brief(None))


class ChartBindTrailerTests(unittest.TestCase):
    def test_best_chart_brief_skips_trailer(self):
        trailer = _brief("顾炎武预告片", "预告片")
        real = _brief("顾炎武", "正片", lines=3)
        got = appmod._best_chart_brief(CHART_ITEM, [trailer, real])
        self.assertIsNotNone(got)
        self.assertEqual(got["title"], "顾炎武")

    def test_only_trailer_means_no_bind(self):
        got = appmod._best_chart_brief(CHART_ITEM, [_brief("顾炎武预告片", "预告片")])
        self.assertIsNone(got)

    def test_legacy_trailer_binding_is_rejected(self):
        with patch.object(appmod.chart_cache, "get_guid", return_value=CHART_ITEM):
            self.assertFalse(
                appmod._chart_binding_matches("cg", _brief("顾炎武预告片", "预告片")))

    def test_normal_binding_still_matches(self):
        with patch.object(appmod.chart_cache, "get_guid", return_value=CHART_ITEM):
            self.assertTrue(
                appmod._chart_binding_matches("cg", _brief("顾炎武", "正片")))


class ChartListHideTests(unittest.TestCase):
    def setUp(self):
        appmod._CHART_NO_SOURCE.clear()
        appmod._CHART_FAIL_LEVEL.clear()
        appmod._CHART_FAILED_TS.clear()

    def tearDown(self):
        appmod._CHART_NO_SOURCE.clear()
        appmod._CHART_FAIL_LEVEL.clear()
        appmod._CHART_FAILED_TS.clear()

    def _items(self):
        return [{"guid": f"g{i}", "cat": "movie", "title": f"片{i}", "year": "2026",
                 "rating": 8.0, "cover": "", "tags": [], "desc": ""}
                for i in range(12)]

    def test_trailer_bound_row_is_hidden(self):
        items = self._items()
        trailer = _brief("片0预告片", "预告片")
        with patch.object(appmod.chart_cache, "items", return_value=items), \
                patch.object(appmod.store, "get_title_by_guid",
                             side_effect=lambda g: trailer if g == "g0" else None):
            rows = appmod._chart_rows_all({}, "movie")
        self.assertEqual(len(rows), 11)
        self.assertNotIn("片0", [r["title"] for r in rows])

    def test_confirmed_no_source_row_is_hidden(self):
        items = self._items()
        appmod._CHART_NO_SOURCE["g1"] = time.time()
        with patch.object(appmod.chart_cache, "items", return_value=items), \
                patch.object(appmod.store, "get_title_by_guid", return_value=None):
            rows = appmod._chart_rows_all({}, "movie")
        self.assertEqual(len(rows), 11)
        self.assertNotIn("片1", [r["title"] for r in rows])

    def test_no_source_record_expires(self):
        items = self._items()
        appmod._CHART_NO_SOURCE["g2"] = time.time() - appmod._CHART_NO_SOURCE_TTL - 5
        with patch.object(appmod.chart_cache, "items", return_value=items), \
                patch.object(appmod.store, "get_title_by_guid", return_value=None):
            rows = appmod._chart_rows_all({}, "movie")
        self.assertEqual(len(rows), 12)

    def test_does_not_wipe_whole_library(self):
        items = self._items()[:5]
        for it in items:
            appmod._CHART_NO_SOURCE[it["guid"]] = time.time()
        with patch.object(appmod.chart_cache, "items", return_value=items), \
                patch.object(appmod.store, "get_title_by_guid", return_value=None):
            rows = appmod._chart_rows_all({}, "movie")
        self.assertEqual(len(rows), 5)

    def test_row_guid_can_be_unwrapped_back_to_chart_guid(self):
        """列表下发的「线路文件夹」guid 必须能剥回榜单 guid。

        热门库首页的预绑定是靠 rows[:6] 的 guid 判断 is_chart_guid 的；如果剥不回来，
        预绑定会整段静默失效（1.4.144 就是这样：热门片点进去要等到现场搜源）。"""
        items = self._items()[:3]
        with patch.object(appmod.chart_cache, "items", return_value=items), \
                patch.object(appmod.store, "get_title_by_guid", return_value=None):
            rows = appmod._chart_rows_all({}, "movie")
        for row, item in zip(rows, items):
            self.assertEqual(appmod._parse_line_folder_guid(row["guid"]),
                             item["guid"])


if __name__ == "__main__":
    unittest.main()

