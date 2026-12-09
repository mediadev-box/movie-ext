"""简拼搜索：大小写、以及「拿真名补搜」。

现场问题：搜 GYRQ 结果不全——只出本地已见过的片子，短剧几乎不出。
原因有两层：
  1. 上游（源站、红果）都不认拼音，拿 gyrq 去问等于没问；
  2. 本地索引只覆盖「见过」的片名，没见过的这一部的其他线路就补不出来。
这里钉住：大小写等价、g yrq 能还原成真名、还原出的真名能交给补搜。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as appmod
import hginject as hgi
import pinyinit

TITLE_A = "诡异入侵，当值者异闻录"
TITLE_B = "诡异入侵，欢迎来到我的规则世界"


class PinyinQueryTests(unittest.TestCase):
    def test_uppercase_is_pinyin(self):
        self.assertTrue(appmod._is_pinyin_query("GYRQ"))
        self.assertTrue(appmod._is_pinyin_query("gyrq"))
        self.assertTrue(appmod._is_pinyin_query(" GyRq "))

    def test_chinese_is_not_pinyin(self):
        self.assertFalse(appmod._is_pinyin_query("诡异入侵"))

    def test_long_latin_word_is_not_pinyin(self):
        # 2~12 个字母都按简拼处理（拼音音节最长 6，多字母词也常被当简拼试一次）；
        # 超过 12 个字母才确定是英文词。
        self.assertFalse(appmod._is_pinyin_query("extraordinary"))


class LocalTitlesTests(unittest.TestCase):
    """本机索引（榜单/分类/store）里的简拼还原。"""

    def _brief(self, title):
        return {"guid": "x:" + title, "title": title,
                "locator": {"kind": "cms"}}

    def test_uppercase_and_lowercase_give_same_titles(self):
        key = pinyinit.initials(TITLE_A)
        entries = [(key, "g1")]
        briefs = {"g1": self._brief(TITLE_A)}
        with patch.object(appmod, "_pinyin_refresh", lambda: None), \
                patch.object(appmod, "_py_entries", entries), \
                patch.object(appmod, "_pinyin_brief",
                             lambda g: briefs.get(g)):
            up = appmod._pinyin_titles_local("GYRQ", 3)
            low = appmod._pinyin_titles_local("gyrq", 3)
        self.assertEqual(up, [TITLE_A])
        self.assertEqual(up, low)

    def test_two_shows_sharing_prefix_both_returned(self):
        """同一主标题、不同副标题的两部剧都要能还原出来，不能只留一条。"""
        entries = [(pinyinit.initials(TITLE_A), "g1"),
                   (pinyinit.initials(TITLE_B), "g2")]
        briefs = {"g1": self._brief(TITLE_A), "g2": self._brief(TITLE_B)}
        with patch.object(appmod, "_pinyin_refresh", lambda: None), \
                patch.object(appmod, "_py_entries", entries), \
                patch.object(appmod, "_pinyin_brief",
                             lambda g: briefs.get(g)):
            got = appmod._pinyin_titles_local("gyrq", 3)
        self.assertEqual(sorted(got), sorted([TITLE_A, TITLE_B]))

    def test_no_match_returns_empty(self):
        with patch.object(appmod, "_pinyin_refresh", lambda: None), \
                patch.object(appmod, "_py_entries", [("mztkn", "g1")]), \
                patch.object(appmod, "_pinyin_brief",
                             lambda g: self._brief("名侦探柯南")):
            self.assertEqual(appmod._pinyin_titles_local("gyrq", 3), [])


class HongguoTitlesTests(unittest.TestCase):
    """红果侧简拼索引的同款还原。"""

    def setUp(self):
        self._old_keys = dict(hgi._PY_KEYS)
        self._old_cards = dict(hgi._PY_CARDS)
        self._old_loaded = hgi._PY_STATE.get("loaded")
        hgi._PY_KEYS.clear()
        hgi._PY_CARDS.clear()
        hgi._PY_STATE["loaded"] = True
        for i, title in enumerate((TITLE_A, TITLE_B, "名侦探柯南")):
            gid = f"hg:s{i}"
            hgi._PY_KEYS[gid] = pinyinit.initials(title)
            hgi._PY_CARDS[gid] = {"guid": gid, "title": "【红果】" + title}

    def tearDown(self):
        hgi._PY_KEYS.clear()
        hgi._PY_KEYS.update(self._old_keys)
        hgi._PY_CARDS.clear()
        hgi._PY_CARDS.update(self._old_cards)
        hgi._PY_STATE["loaded"] = self._old_loaded

    def test_titles_strip_tag_and_match_case_insensitively(self):
        got = hgi.pinyin_titles("GYRQ", 3)
        self.assertEqual(sorted(got), sorted([TITLE_A, TITLE_B]))
        self.assertEqual(hgi.pinyin_titles("gyrq", 3), got)

    def test_limit_respected(self):
        self.assertEqual(len(hgi.pinyin_titles("gyrq", 1)), 1)

    def test_no_hit(self):
        self.assertEqual(hgi.pinyin_titles("zzzz", 3), [])


class LoneEpisodeTests(unittest.TestCase):
    """「整部剧只有一条流」的条目不能进搜索结果。

    现场：搜出来一条《诡异入侵，当值者异闻录第三季》，点进去只有 1 分 17 秒、
    没有选集——源站对短剧是一集一条记录，条目却顶着整部剧的名字。
    """

    def test_whole_season_as_one_stream_is_dropped(self):
        card = {"guid": "cm:1", "number_of_episodes": 1,
                "title": "【在线】诡异入侵，当值者异闻录第三季"}
        self.assertTrue(appmod._lone_episode_card(card))

    def test_update_to_n_episodes_with_single_stream_is_dropped(self):
        card = {"guid": "cm:2", "number_of_episodes": 1,
                "title": "【在线】某短剧 · 更新至第2集"}
        self.assertTrue(appmod._lone_episode_card(card))

    def test_full_n_episodes_with_single_stream_is_dropped(self):
        card = {"guid": "cm:3", "number_of_episodes": 1,
                "title": "【在线】某剧 · 全40集"}
        self.assertTrue(appmod._lone_episode_card(card))

    def test_movie_without_series_marker_is_kept(self):
        card = {"guid": "cm:4", "number_of_episodes": 1,
                "title": "【在线】流浪地球2 · HD国语"}
        self.assertFalse(appmod._lone_episode_card(card))

    def test_multi_episode_card_is_kept(self):
        card = {"guid": "cm:5", "number_of_episodes": 80,
                "title": "【在线】诡异入侵，当值者异闻录第三季 · 全80集"}
        self.assertFalse(appmod._lone_episode_card(card))

    def test_hongguo_card_is_kept(self):
        card = {"guid": "hg:s9", "number_of_episodes": 80,
                "title": "【红果】诡异入侵，当值者异闻录第三季"}
        self.assertFalse(appmod._lone_episode_card(card))


if __name__ == "__main__":
    unittest.main()
