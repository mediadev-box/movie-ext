"""补测：剧集级（没有具体集号）的红果记录，卡片也不能带 hash 身份。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as appmod
import hongguo as hg

SID = "7301234567890123456"


class CardIdentityUnit(unittest.TestCase):
    def test_series_level_record_keeps_hongguo_guid(self):
        series = hg.series_guid(SID)
        legacy = {
            "guid": series,
            "type": "Movie",
            "parent_guid": "deadbeef" * 4,
            "media_guid": "deadbeef" * 4,
            "video_guid": "deadbeef" * 4,
            "parent_title": "",
            "season_number": 0,
            "episode_number": 0,
        }
        card = appmod._hg_card_identity(dict(legacy), {"episodes": 24})
        self.assertEqual(card["guid"], series)
        self.assertEqual(card["parent_guid"], "")
        self.assertEqual(card["media_guid"], hg.media_guid(series))
        self.assertEqual(card["video_guid"], hg.video_guid(series))
        self.assertEqual(card["type"], "TV")

    def test_non_hongguo_card_untouched(self):
        legacy = {"guid": "deadbeef" * 4, "parent_guid": "cafe" * 8}
        card = appmod._hg_card_identity(dict(legacy), {})
        self.assertEqual(card["guid"], "deadbeef" * 4)
        self.assertEqual(card["parent_guid"], "cafe" * 8)


if __name__ == "__main__":
    unittest.main()
