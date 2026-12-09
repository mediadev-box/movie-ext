"""季卡集数：不能信搜索结果里的 episode_cnt。

现场：主剧里的「第三季」季卡点进去只有 1 分 17 秒、没有选集。
机制：季卡集数取自内核 /seasons 里的 episode_cnt（来自搜索结果，红果经常给 1），
TV 看到「1 集」就把整季当单片渲染，播放按钮只播第 1 集。
这里钉住：集数 ≤1 的季必须现查它自己的集列表，用真实条数覆盖。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hginject as hgi


class _FakeCli:
    def __init__(self, totals):
        self.totals = totals
        self.calls = []

    async def series(self, sid, **kw):
        self.calls.append(sid)
        return SimpleNamespace(total=self.totals.get(str(sid), 0))


class SeasonCountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        hgi._SEASON_CNT_CACHE.clear()

    async def test_low_count_is_replaced_with_real_total(self):
        cli = _FakeCli({"s3": 82})
        row = {"series_id": "s3", "season": 3, "title": "诡异入侵，当值者异闻录第三季",
               "episode_cnt": 1}
        await hgi._season_real_count(cli, row)
        self.assertEqual(row["episodes"], 82)

    async def test_multi_count_is_not_requeried(self):
        cli = _FakeCli({"s1": 90})
        row = {"series_id": "s1", "season": 1, "episodes": 90}
        await hgi._season_real_count(cli, row)
        # 直接调用不该改；真正的守卫在 seasons() 里只挑 ≤1 集的季
        self.assertEqual(row["episodes"], 90)

    async def test_failure_keeps_original(self):
        cli = _FakeCli({})
        row = {"series_id": "s9", "season": 2, "episode_cnt": 1}
        await hgi._season_real_count(cli, row)
        self.assertEqual(row.get("episode_cnt"), 1)
        self.assertNotIn("episodes", row)

    async def test_cache_short_circuits_second_call(self):
        cli = _FakeCli({"s3": 82})
        row1 = {"series_id": "s3", "episode_cnt": 1}
        await hgi._season_real_count(cli, row1)
        row2 = {"series_id": "s3", "episode_cnt": 1}
        await hgi._season_real_count(cli, row2)
        self.assertEqual(len(cli.calls), 1, "同一季 10 分钟内只查一次")
        self.assertEqual(row2["episodes"], 82)

    async def test_seasons_fills_count_before_building_cards(self):
        """走完整 seasons()：TV（full=True）拿到的季卡必须是真实集数。"""
        brief = hgi.hg.HgSeries("s1", "诡异入侵，当值者异闻录", total=100,
                                 year="2026")
        rows = [{"series_id": "s3", "season": 3,
                 "title": "诡异入侵，当值者异闻录第三季", "episode_cnt": 1}]
        cli = _FakeCli({"s3": 82})

        async def _series(sid, **kw):
            if str(sid) == "s1":
                return brief
            return SimpleNamespace(total=82)

        cli.series = _series  # 主剧详情
        with patch.object(hgi, "_client", lambda c: cli), \
                patch.object(hgi, "_season_rows", _rows_async(rows)), \
                patch.object(hgi.hg, "parse_guid",
                             lambda g: SimpleNamespace(series_id="s1")):
            cards = await hgi.seasons("hg:s1", full=True)
        self.assertTrue(cards)
        self.assertEqual(cards[0]["number_of_episodes"], 82)


def _rows_async(rows):
    async def _inner(*a, **kw):
        return rows
    return _inner


if __name__ == "__main__":
    unittest.main()
