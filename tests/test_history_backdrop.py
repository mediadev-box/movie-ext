"""播放历史卡片按横幅（backdrop）模型展示的契约。"""
from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import inject

POSTER_URL = "https://img.example.com/cover.jpg"


def crop_payload(url: str) -> dict:
    """把 /online/<b64>.jpg 反解成裁切载荷 {"u": 原图, "c": 裁切版本}。

    裁切标记写在 base64 token 内部，不再拼 ?crop=16x9：客户端按 URL 缓存图片，
    查询串常被丢掉，结果继续观看里仍是竖图塞进 16:9 框（见 inject._backdrop
    的注释）。所以这里断言 token 载荷，而不是查询参数。
    """
    base = url.split("?", 1)[0]
    tok = base.rsplit("/online/", 1)[1].rsplit(".", 1)[0]
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)).decode()
    return json.loads(raw)


class HistoryBackdropTests(unittest.TestCase):
    def _brief(self, **over):
        b = {
            "guid": "g1", "title": "测试剧", "year": "2025",
            "poster": POSTER_URL,
            "type_name": "国产剧", "score": "8.0", "lines": {},
        }
        b.update(over)
        return b

    def test_movie_history_backdrop_uses_crop_token(self):
        brief = self._brief(type_name="剧情片")
        card = inject.history_item(brief, {"ts": 100, "duration": 1000,
                                           "updated_at": 1.0})
        self.assertEqual(card["type"], "Movie")
        # 三个图片字段统一指向 16:9 裁切横图（不同端取图字段不一致）
        for key in ("poster", "posters", "backdrops"):
            self.assertTrue(card[key].startswith("/online/"), key)
            payload = crop_payload(card[key])
            self.assertEqual(payload.get("c"), 2, key)
            self.assertEqual(payload.get("u"), POSTER_URL, key)
        self.assertEqual(card["poster"], card["backdrops"])
        # 基础路径仍是 base64 token，不把 JSON 明文摆进 URL
        self.assertNotIn("{", card["backdrops"].split("?", 1)[0])

    def test_episode_history_backdrop_uses_crop_token(self):
        brief = self._brief()
        ep = {"ep_guid": "ep1", "online_guid": "g1", "index": 2,
              "season": 1, "episode_number": 3, "ep_title": "第3集"}
        card = inject.history_item(brief, {"ts": 0, "duration": 0,
                                           "updated_at": 1.0}, ep)
        self.assertEqual(card["type"], "Episode")
        for key in ("poster", "posters", "backdrops"):
            payload = crop_payload(card[key])
            self.assertEqual(payload.get("c"), 2, key)
            self.assertEqual(payload.get("u"), POSTER_URL, key)
        self.assertTrue(card["backdrops"].startswith("/online/"))


if __name__ == "__main__":
    unittest.main()
