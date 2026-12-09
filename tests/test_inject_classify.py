"""is_tv / fnos_type 分类边界：单集动画电影必须按 Movie 处理。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import inject


def _brief(type_name: str, ep_count: int) -> dict:
    return {
        "guid": "g", "title": "样本", "type_name": type_name,
        "poster": "https://img.example.com/cover.jpg",
        "lines": {
            "src::m3u8": [
                {"title": f"第{i + 1}集" if ep_count > 1 else "正片",
                 "url": f"https://x/{i}.m3u8", "direct": True}
                for i in range(ep_count)
            ]
        },
    }


class IsTvClassificationTests(unittest.TestCase):
    def test_single_episode_anime_is_movie(self):
        # 单集动画电影/剧场版/番外不得判成 TV Episode，否则播放历史只能竖幅
        for tn in ("动画片", "日韩动漫", "国产动漫", "番剧", "日本动漫"):
            with self.subTest(type_name=tn):
                self.assertFalse(inject.is_tv(_brief(tn, 1)))
                self.assertEqual(inject.fnos_type(_brief(tn, 1)), "Movie")

    def test_multi_episode_anime_is_tv(self):
        for tn in ("动画片", "日韩动漫", "番剧", "动画剧"):
            with self.subTest(type_name=tn):
                self.assertTrue(inject.is_tv(_brief(tn, 12)))

    def test_single_episode_variety_is_movie_multi_is_tv(self):
        self.assertFalse(inject.is_tv(_brief("港台综艺", 1)))
        self.assertTrue(inject.is_tv(_brief("港台综艺", 5)))

    def test_explicit_movie_words_always_movie(self):
        for tn in ("剧情片", "动画电影", "纪录片", "科幻片"):
            with self.subTest(type_name=tn):
                self.assertFalse(inject.is_tv(_brief(tn, 1)))

    def test_history_movie_card_uses_backdrop_and_movie_type(self):
        import base64
        import json
        brief = _brief("动画片", 1)
        card = inject.history_item(brief, {"ts": 100, "duration": 1000,
                                           "updated_at": 1.0})
        self.assertEqual(card["type"], "Movie")
        self.assertTrue(card["backdrops"])
        # 横幅裁切标记写在 base64 token 载荷里（inject._backdrop 的 c=2），
        # 不是 ?crop=16x9 查询串——客户端按 URL 缓存，查询串会被丢掉。
        tok = card["backdrops"].split("?", 1)[0].rsplit("/online/", 1)[1].rsplit(".", 1)[0]
        payload = json.loads(base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)).decode())
        self.assertEqual(payload.get("c"), 2)
        self.assertEqual(payload.get("u"), brief["poster"])
        self.assertTrue(card["poster"])
        self.assertEqual(card["poster"], card["posters"])


class EpCountTests(unittest.TestCase):
    def test_ep_count_uses_max_per_line_not_sum(self):
        # 回归：单集电影有 6 条平行线路，旧实现把各线集数相加误算成 6 集，
        # 导致单集动画电影被判成连载 TV（Episode）、播放历史只能竖幅。
        single = _brief("动画片", 1)
        single["lines"] = {f"src{i}::m3u8": [
            {"title": "正片", "url": f"https://x/{i}.m3u8", "direct": True}
        ] for i in range(6)}
        self.assertEqual(inject._ep_count(single), 1)
        self.assertFalse(inject.is_tv(single))

        # 多集剧：各线路集数一致，取最大即真实集数
        multi = _brief("日韩动漫", 24)
        self.assertEqual(inject._ep_count(multi), 24)
        self.assertTrue(inject.is_tv(multi))

    def test_ep_count_empty_lines(self):
        self.assertEqual(inject._ep_count({"lines": {}}), 0)


class DetailOverviewTests(unittest.TestCase):
    """详情页简介清洗与「整季单条记录」说明。"""

    def test_cms_html_overview_becomes_plain_text(self):
        b = _brief("国产剧", 1)
        b["overview"] = ("<p>13岁的女孩在自家院子的树洞里发现一只小盒子，"
                         "里面装着一则奇怪恐怖的故事。<br/>故事从这里开始。</p>")
        ov = inject.detail_item(b)["overview"]
        self.assertNotIn("<p>", ov)
        self.assertNotIn("</p>", ov)
        self.assertNotIn("<br", ov)
        self.assertIn("13岁的女孩在自家院子的树洞里发现一只小盒子", ov)
        self.assertIn("故事从这里开始。", ov)

    def test_lone_season_entry_is_labelled(self):
        b = _brief("国产剧", 1)
        b["title"] = "诡异入侵，当值者异闻录 第三季"
        b["overview"] = "<p>普通打工女孩的故事。</p>"
        ov = inject.detail_item(b)["overview"]
        self.assertIn("第 3 季", ov)
        self.assertIn("不是整季合集", ov)
        self.assertNotIn("<p>", ov)

    def test_multi_episode_season_is_not_labelled(self):
        b = _brief("国产剧", 24)
        b["title"] = "某某剧 第二季"
        self.assertNotIn("单条记录", inject.detail_item(b)["overview"])

    def test_season_number_parser(self):
        cases = {"第三季": 3, "第 12 季": 12, "第十二季": 12, "第二十季": 20,
                 "第一季": 1, "第十季": 10, "剧名": 0}
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(inject._season_no_of(text), want)

    def test_entity_entity_leading_nbsp_is_removed(self):
        """现场：「全民诡异…」简介开头露出 nbsp;（源头把 & 吃掉，只剩残骸）。"""
        b = _brief("国产动漫", 12)
        b["overview"] = "nbsp;诡异末世降临，男主角陈木携万亿诡币重生，开局化身“天使投资人”。"
        ov = inject.detail_item(b)["overview"]
        self.assertFalse(ov.startswith("nbsp"), ov)
        self.assertIn("诡异末世降临", ov)

    def test_double_escaped_entity_is_removed(self):
        b = _brief("国产剧", 12)
        b["overview"] = "&amp;nbsp;&amp;nbsp;换行开头，正文在这里。"
        ov = inject.detail_item(b)["overview"]
        self.assertNotIn("nbsp", ov)
        self.assertNotIn("&amp;", ov)
        self.assertIn("换行开头", ov)

    def test_entity_residue_inside_text_is_removed(self):
        """残骸不只在开头：段落中间的 `amp;` `quot;` 也要清掉。"""
        b = _brief("国产剧", 12)
        b["overview"] = "第一段amp;第二段quot;第三段&#39;结束"
        ov = inject.detail_item(b)["overview"]
        for junk in ("amp;", "quot;", "&#39;", "#39;"):
            self.assertNotIn(junk, ov)
        self.assertIn("第一段", ov)
        self.assertIn("结束", ov)

    def test_clean_text_helper_keeps_paragraphs(self):
        import textclean
        self.assertEqual(textclean.clean("<p>一</p><p>二</p>"), "一\n二")
        self.assertEqual(textclean.clean("  <br/>  "), "")
        self.assertEqual(textclean.clean(None), "")
        self.assertEqual(textclean.clean("正常简介，无标签"), "正常简介，无标签")
        # 不能把正常英文里的 amp 误伤掉
        self.assertIn("amp", textclean.clean("low-amp setup"))

    def test_list_card_carries_lone_season_note(self):
        """手机详情页的简介用的是列表卡这一份，说明必须在这里就带上。"""
        b = _brief("国产剧", 1)
        b["title"] = "诡异入侵，当值者异闻录 第三季"
        b["overview"] = ""
        card = inject.search_item(b)
        self.assertIn("第 3 季", card["overview"])
        self.assertIn("不是整季合集", card["overview"])

    def test_list_card_overview_is_plain_text(self):
        b = _brief("电影", 1)
        b["overview"] = "<p>13岁的美丽小女孩米雅。</p>nbsp;尾巴"
        ov = inject.search_item(b)["overview"]
        self.assertNotIn("<p>", ov)
        self.assertNotIn("nbsp;", ov)
        self.assertIn("13岁的美丽小女孩米雅", ov)


if __name__ == "__main__":
    unittest.main()
