"""搜索结果相关性排序 + 海量库冷页重试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import app as appmod
import catalog as catalogmod


class SearchRelevanceOrderTests(unittest.TestCase):
    def _cards(self, *titles):
        return [{"guid": f"g{i}", "title": t} for i, t in enumerate(titles)]

    def test_unrelated_fuzzy_hits_go_last(self):
        cards = self._cards("【在线】血族第一季", "诡异入侵，当值者异闻录",
                            "【在线】鬼入侵", "诡异入侵：怎么都说我是大佬")
        out = [c["title"] for c in appmod._order_by_relevance(cards, "诡异入侵")]
        self.assertEqual(out[:2], ["诡异入侵，当值者异闻录", "诡异入侵：怎么都说我是大佬"])
        self.assertEqual(set(out[2:]), {"【在线】鬼入侵", "【在线】血族第一季"})

    def test_nothing_is_dropped_and_order_is_stable(self):
        cards = self._cards("A", "B", "C")
        out = appmod._order_by_relevance(cards, "毫不相关的词")
        self.assertEqual([c["guid"] for c in out], ["g0", "g1", "g2"])

    def test_online_prefix_does_not_break_matching(self):
        cards = self._cards("【在线】入侵", "【在线】入侵者们的晚餐")
        out = [c["title"] for c in appmod._order_by_relevance(cards, "入侵")]
        self.assertEqual(out, ["【在线】入侵", "【在线】入侵者们的晚餐"])

    def test_empty_keyword_keeps_order(self):
        cards = self._cards("甲", "乙")
        self.assertEqual(appmod._order_by_relevance(cards, ""), cards)

    def test_multi_token_keyword(self):
        cards = self._cards("【在线】血族第一季", "张震讲故事之合租屋")
        out = [c["title"] for c in appmod._order_by_relevance(
            cards, "张震讲故事 合租屋")]
        self.assertEqual(out[0], "张震讲故事之合租屋")


class CatalogColdPageRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_page_is_retried_once(self):
        c = catalogmod.Catalog()
        per_page = {}

        async def fake_get_page(cat, page, scope="agg"):
            per_page[page] = per_page.get(page, 0) + 1
            # 第 1 页第一次被慢源打空，重试这一次拿到数据；其余页没有数据
            if page == 1 and per_page[page] >= 2:
                return [{"guid": "g1", "title": "片1"}]
            return []

        with patch.object(c, "get_page", side_effect=fake_get_page), \
                patch.object(c, "pagecount", return_value=10), \
                patch.object(catalogmod.Catalog, "_scope_key",
                             lambda self, scope, cat: "agg:movie"):
            out = await c.get_window("movie", 0, 10)

        self.assertEqual(per_page.get(1), 2)          # 第 1 页确实重试了一次
        self.assertEqual([b["guid"] for b in out], ["g1"])

    async def test_retries_are_capped_so_dead_source_does_not_loop(self):
        c = catalogmod.Catalog()
        calls = {"n": 0}

        async def fake_get_page(cat, page, scope="agg"):
            calls["n"] += 1
            return []

        with patch.object(c, "get_page", side_effect=fake_get_page), \
                patch.object(c, "pagecount", return_value=100), \
                patch.object(catalogmod.Catalog, "_scope_key",
                             lambda self, scope, cat: "agg:movie"):
            out = await c.get_window("movie", 0, 20)

        self.assertEqual(out, [])
        # 3 页空 + 2 次重试 = 最多 5 次取页，绝不会把整个库扫一遍
        self.assertLessEqual(calls["n"], 5)


if __name__ == "__main__":
    unittest.main()
