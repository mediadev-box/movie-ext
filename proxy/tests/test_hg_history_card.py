"""红果「继续观看」卡片身份测试。

回归三端「继续观看」点进去打不开：红果播放记录进 play/list 时必须带上自己的
`hg:` 身份（季 = hg:s<剧>:g1、media/video = hg:m:/hg:v:），不能沿用在线资源的
hash 季 guid —— 网页拿 hash 请求详情会整页「资源不存在」、手机报「连接失效」。
另外要保证老版本已经缓存/记录下来的 hash guid 仍能被反查回 hg 身份。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as appmod
import config as configmod
import history as histmod
import hginject as hgi
import hongguo as hg
import inject as inj
import providers
import store as storemod
from conftest import EPISODES_PAYLOAD, SERIES_RAW, FakeKernel, make_settings

SID = SERIES_RAW["series_id"]
EP1_GUID = hg.episode_guid(SID, 1)
EP1_MEDIA = hg.media_guid(EP1_GUID)
SEASON_GUID = hg.season_guid(SID)

WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "Chrome/120 Safari/537.36 trimemedia-web")
TV = "1.5.1 (com.trim.tv; build:15102; Android 22) okHttp/4.9.0"
PHONE = ("3.0.1 (com.trim.phone; build:3001; Android 14) okhttp/4.9.0")


class HgHistoryCardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for module, filename in [(configmod, "config"), (storemod, "titles"),
                                 (histmod, "history")]:
            p = patch.object(module, "_STATE", Path(temp.name) / (filename + ".json"))
            p.start()
            self.addCleanup(p.stop)
        self.config = configmod.Config()
        self.config.save({"sources": [],
                          "removed_ids": [s["id"] for s in providers.DEFAULT_SOURCES],
                          "hongguo_enabled": True})
        self.store = storemod.Store()
        self.addCleanup(self.store.close)
        self.history = histmod.History()
        self.kernel = FakeKernel({
            "/health": {"ok": True},
            "/api-key": {"key": "local-key"},
            "/search": {"code": 0, "data": {"list": [SERIES_RAW], "total": 1}},
            "/episodes": EPISODES_PAYLOAD,
            "/seasons": {"code": 0, "data": {"list": [{"season": 1,
                                                       "title": "第1季",
                                                       "episode_count": 3}]}},
            "/play": {"code": 0, "data": {"vid": "v1",
                                          "url": "http://127.0.0.1:8788/stream",
                                          "quality": "1080p"}},
        })
        self.hg_client = hg.HongguoClient(make_settings(), transport=self.kernel)
        for module, name, value in [
            (appmod, "config", self.config), (appmod, "store", self.store),
            (appmod, "history", self.history), (storemod, "store", self.store),
            (appmod, "_schedule_routes_refresh", lambda: None),
            (hg, "client", lambda settings=None: self.hg_client),
        ]:
            item = patch.object(module, name, value)
            item.start()
            self.addCleanup(item.stop)
        appmod._HG_LEGACY_CACHE["at"] = 0.0
        appmod._HG_LEGACY_CACHE["map"] = {}

        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path.startswith("/v/api/"):
                # 官方后端（play/list 等）：空历史，让插件只看自己的记录
                return httpx.Response(200, json={"code": 0, "msg": "", "data": []})
            if request.url.host in ("127.0.0.1", "cdn.test"):
                return httpx.Response(
                    200, text="#EXTM3U\n#EXTINF:6,\nseg1.ts\n#EXT-X-ENDLIST\n",
                    headers={"Content-Type": "application/vnd.apple.mpegurl"})
            return httpx.Response(404, text="no")

        self.network = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(self.network.aclose)
        appmod.app.state.ext = self.network
        appmod.app.state.up = self.network

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=appmod.app),
            base_url="http://127.0.0.1:5666")
        self.addAsyncCleanup(self.client.aclose)

    async def _get(self, url, ua=WEB):
        return await self.client.get(url, headers={"user-agent": ua})

    async def _play(self, episode_guid=EP1_GUID, ua=TV):
        media = hg.media_guid(episode_guid)
        await self.client.post("/v/api/v1/play/play",
                               json={"media_guid": media}, headers={"user-agent": ua})
        await self.client.post("/v/api/v1/play/record", headers={"user-agent": ua},
                               json={"item_guid": episode_guid, "media_guid": media,
                                     "ts": 34, "duration": 130, "play_type": 1})

    async def _cards(self, ua=WEB):
        r = await self._get("/v/api/v1/play/list", ua=ua)
        self.assertEqual(r.status_code, 200)
        return [c for c in json.loads(r.text)["data"]
                if hongguo_guid(c.get("guid"))]

    async def test_card_identity_is_hongguo_namespace(self):
        await self._play()
        cards = await self._cards()
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["guid"], EP1_GUID)
        self.assertEqual(card["parent_guid"], SEASON_GUID)
        self.assertEqual(card["media_guid"], hg.media_guid(EP1_GUID))
        self.assertEqual(card["video_guid"], hg.video_guid(EP1_GUID))
        self.assertEqual(card["type"], "Episode")
        self.assertEqual(int(card["season_number"]), 1)
        self.assertEqual(int(card["episode_number"]), 1)
        self.assertGreaterEqual(int(card["number_of_episodes"]), 1)

    async def test_every_endpoint_on_the_card_resolves_locally(self):
        """点卡片后网页/手机依次问的详情、季、集、取流，都必须留在本地链路。"""
        await self._play()
        card = (await self._cards())[0]
        for ua in (WEB, PHONE, TV):
            for url in (f"/v/api/v1/item/{card['guid']}",
                        f"/v/api/v1/season/list/{card['parent_guid']}",
                        f"/v/api/v1/episode/list/{card['guid']}",
                        f"/v/api/v1/item/{card['parent_guid']}",
                        f"/v/api/v1/stream/list/{card['guid']}"):
                r = await self._get(url, ua=ua)
                self.assertEqual(r.status_code, 200, url)
                body = json.loads(r.text)
                self.assertEqual(body["code"], 0, (url, r.text[:120]))
            info = await self.client.post(
                "/v/api/v1/play/info", json={"item_guid": card["guid"]},
                headers={"user-agent": ua})
            self.assertEqual(info.status_code, 200, info.text[:120])
            self.assertEqual(json.loads(info.text)["code"], 0)

    async def test_legacy_hashed_season_guid_still_opens(self):
        """老版本卡片里的 hash 季 guid 必须还能反查回真季（客户端缓存不会立刻失效）。"""
        await self._play()
        legacy = inj.season_guid(hg.series_guid(SID), 1)
        self.assertEqual(len(legacy), 32)
        for url in (f"/v/api/v1/item/{legacy}",
                    f"/v/api/v1/season/list/{legacy}",
                    f"/v/api/v1/episode/list/{legacy}"):
            r = await self._get(url)
            self.assertEqual(r.status_code, 200, url)
            body = json.loads(r.text)
            self.assertEqual(body["code"], 0, (url, r.text[:120]))
            self.assertEqual(hongguo_guid_first(body["data"]).split(":")[1],
                             hg.series_guid(SID).split(":")[1])
        legacy_video = inj.ep_video_guid(EP1_GUID)
        info = await self.client.post("/v/api/v1/play/info",
                                      json={"item_guid": legacy_video})
        self.assertEqual(info.status_code, 200, info.text[:120])
        self.assertEqual(json.loads(info.text)["code"], 0)

    async def test_unknown_hash_guid_is_not_hijacked(self):
        """不是红果卡片算出来的 hash 一律不接管（留给既有在线/官方链路）。"""
        await self._play()
        other = "0123456789abcdef0123456789abcdef"
        self.assertEqual(appmod._hg_rescue_guid(other), other)


def hongguo_guid(value) -> bool:
    return hg.is_hg_guid(value)


def hongguo_guid_first(data) -> str:
    if isinstance(data, list) and data:
        return str(data[0].get("guid") or "")
    if isinstance(data, dict):
        return str(data.get("guid") or "")
    return ""


if __name__ == "__main__":
    unittest.main()
