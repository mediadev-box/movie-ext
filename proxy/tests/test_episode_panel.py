"""播放器内「选集」面板拉起集列表的回归。

现象（用户实测）：TV 端进剧集详情点上面的「播放第 1 集」→ 播放器里有「选集」
按钮，点开却一集都没有；而详情页点下面的集号格子正常。
根因：播放器面板用 query 形式 `GET /v/api/v1/item/episode/list?guid=`，此前该
路由只对红果做了本地处理，普通线路剧集一律透传官方后端；播放器传的是本地
虚拟 guid，官方不认识 → 空列表。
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
import providers
import store as storemod

TV_UA = ("Dart/3.2 (dart:io) fnmedia/1.0.0 (android; 13; tv; com.trim.tv)")


def _title() -> providers.OnlineTitle:
    eps = [providers.Episode(title=f"第{i}集", url=f"https://cdn.test/{i}.m3u8",
                             direct=True)
           for i in range(1, 6)]
    return providers.OnlineTitle(
        provider="test", vod_id="9001", title="猫和老鼠", type_name="动漫",
        year="2024", area="美国", updated="", remarks="更新至5集", score="9.0",
        poster="", overview="", actor="", director="",
        sources={"默认线路": eps}, locator={"kind": "cms"})


class EpisodePanelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for module, filename in [(configmod, "config"), (storemod, "titles"),
                                 (histmod, "history")]:
            item = patch.object(module, "_STATE", Path(temp.name) / (filename + ".json"))
            item.start()
            self.addCleanup(item.stop)

        self.config = configmod.Config()
        self.config.save({"sources": [],
                          "removed_ids": [s["id"] for s in providers.DEFAULT_SOURCES]})
        self.store = storemod.Store()
        self.addCleanup(self.store.close)
        self.history = histmod.History()

        for module, name, value in [
            (appmod, "config", self.config), (appmod, "store", self.store),
            (appmod, "history", self.history), (storemod, "store", self.store),
        ]:
            item = patch.object(module, name, value)
            item.start()
            self.addCleanup(item.stop)

        briefs = self.store.remember_titles([_title()])
        self.og = briefs[0]["guid"]

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=appmod.app),
            base_url="http://fnmedia.test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_query_form_returns_episodes_for_local_title(self):
        resp = await self.client.get(
            "/v/api/v1/item/episode/list",
            params={"guid": self.og}, headers={"user-agent": TV_UA})
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()["data"]
        self.assertGreaterEqual(len(rows), 5)

    async def test_rest_form_returns_episodes_for_local_title(self):
        resp = await self.client.get(
            f"/v/api/v1/item/{self.og}/episodes", headers={"user-agent": TV_UA})
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()["data"]
        self.assertGreaterEqual(len(rows), 5)

    async def test_query_form_accepts_season_guid(self):
        sg = storemod.season_guid(self.og)
        resp = await self.client.get(
            "/v/api/v1/item/episode/list",
            params={"guid": sg}, headers={"user-agent": TV_UA})
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.json()["data"]), 5)
