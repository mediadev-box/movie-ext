"""红果短剧接入 fnmedia-ext 主体的接线测试。

覆盖：config 默认项、vlibs 虚拟库映射、mediadb/list 库卡片注入、搜索合并与降级、
详情/季/集/播放/流 各路由的 hg: 分流、/hgmedia/ 清单改写与分片转发、扩展接口分派，
以及对既有非红果链路（forward_upstream 透传）不被劫持的回归校验。
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from starlette.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as appmod
import config as configmod
import history as histmod
import hginject as hgi
import hgtrans
import hongguo as hg
import providers
import store as storemod
import vlibs
from conftest import EPISODES_PAYLOAD, SERIES_RAW, FakeKernel, make_settings

SID = SERIES_RAW["series_id"]
SERIES_GUID = hg.series_guid(SID)
SEASON_GUID = hg.season_guid(SID)
EP1_GUID = hg.episode_guid(SID, 1)
EP1_MEDIA = hg.media_guid(EP1_GUID)

PLAYLIST = (
    "#EXTM3U\n"
    "#EXT-X-VERSION:4\n"
    "#EXT-X-TARGETDURATION:6\n"
    '#EXT-X-KEY:METHOD=AES-128,URI="https://cdn.test/k.key"\n'
    "#EXTINF:6,\nseg1.ts\n"
    "#EXTINF:6,\n/https://cdn.test/abs2.ts\n"
    "#EXT-X-ENDLIST\n"
)


class _Body(httpx.AsyncByteStream):
    def __init__(self, data: bytes):
        self._data = data

    async def __aiter__(self):
        yield self._data


class WireTests(unittest.IsolatedAsyncioTestCase):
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
                          "removed_ids": [s["id"] for s in providers.DEFAULT_SOURCES],
                          "hongguo_enabled": True})
        self.store = storemod.Store()
        self.addCleanup(self.store.close)
        self.history = histmod.History()

        self.kernel = FakeKernel({
            "/health": {"ok": True},
            "/api-key": {"key": "local-key"},
            "/search": {"code": 0, "data": {"list": [SERIES_RAW], "total": 1}},
            "/rank": {"code": 0, "data": {"list": [SERIES_RAW]}},
            "/latest": {"code": 0, "data": {"list": [SERIES_RAW]}},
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

        appmod._search_cache.clear()
        appmod._search_inflight.clear()

        self.media_calls = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.media_calls.append(request)
            host = request.url.host
            if host == "127.0.0.1":
                return httpx.Response(
                    200, text=PLAYLIST,
                    headers={"Content-Type": "application/vnd.apple.mpegurl"})
            if host == "cdn.test":
                return httpx.Response(200, stream=_Body(b"SEG"),
                                      headers={"Content-Type": "video/mp2t"})
            raise AssertionError(f"unexpected host: {host}")

        self.network = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(self.network.aclose)
        appmod.app.state.ext = self.network
        appmod.app.state.up = self.network

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=appmod.app),
            base_url="http://fnmedia.test")
        self.addAsyncCleanup(self.client.aclose)

    # ------------------------------------------------------------ 配置与库映射

    async def test_config_defaults_carry_every_hongguo_key(self):
        cfg = configmod.DEFAULTS if hasattr(configmod, "DEFAULTS") else {}
        for key in ("hongguo_enabled", "hongguo_port", "hongguo_base_url",
                    "hongguo_api_key_header", "hongguo_quality",
                    "hongguo_search_limit", "hongguo_cache_ttl"):
            self.assertIn(key, cfg)
        st = hg.load_settings(self.config.get())
        self.assertTrue(st.enabled)
        self.assertEqual(st.port, 8788)
        self.assertTrue(st.root.startswith("http://127.0.0.1:8788"))

    async def test_vlibs_maps_hongguo_lib_guid_without_touching_t4(self):
        self.assertEqual(vlibs.key_of_guid(hgi.LIB_GUID), hgi.LIB_KEY)
        self.assertEqual(vlibs.key_of_guid(appmod.T4_LIB_GUID), vlibs.K_T4)
        self.assertNotEqual(vlibs.key_of_guid("someone-else"), vlibs.K_HONGGUO)

    async def test_play_list_drops_official_hongguo_ghost(self):
        """「继续观看」里同一次播放的官方残影必须折叠。

        App 上报记录时带上了我们的虚拟 guid，官方按本地文件存了一条；点它
        → 找不到字节 → 「视频文件不存在，可能是被删除或移动」。红果条目以
        本插件注入的为准，官方残影按库归属/同名剧丢弃，真本地文件保留。
        """
        brief = hgi.brief_of(SERIES_RAW)
        # 红果快照由 app._hg_history_snapshot 产出：剧级元信息 + 当前集序号
        snap = {"guid": hg.series_guid(SID), "title": brief["title"],
                "poster": brief.get("poster") or "", "type": "TV", "lines": {},
                "_ep_index": 0, "_ep_guid": EP1_GUID, "_ep_title": "第1集"}
        self.history.record({"item_guid": EP1_GUID, "media_guid": EP1_MEDIA,
                             "ts": 30, "duration": 95,
                             "updated_at": 1700000000}, snapshot=snap)

        rec_ts = self.history.all()[0].get("updated_at") or 1700000000
        official = JSONResponse({"code": 0, "msg": "", "data": [
            {"guid": "fnmedia-hongguo:ghost", "title": brief["title"],
             "ancestor_name": hgi.lib_title(), "path": "/vol1/ghost.mp4"},
            # 海量动漫/动漫新番这类在线库：官方残影带自己的 32 位 guid，
            # 只能按片名折叠
            {"guid": "b" * 32, "title": brief["title"], "path": "",
             "updated_at": self.history.all()[0]["updated_at"]},
            {"guid": "a" * 32, "title": "本地电影", "path": "/vol1/movie.mkv"},
        ]})
        with patch.object(appmod, "forward_upstream",
                          AsyncMock(return_value=official)):
            resp = await self.client.get("/v/api/v1/play/list")
        data = resp.json()["data"]
        guids = [d.get("guid") for d in data]
        self.assertIn(EP1_GUID, guids)
        self.assertIn("a" * 32, guids)
        self.assertNotIn("fnmedia-hongguo:ghost", guids)
        self.assertNotIn("b" * 32, guids,
                         msg=str([(d.get("title"), d.get("tv_title")) for d in data]))
        self.assertEqual(len(data), 2)
        self.assertNotIn("_hongguo", data[0])

    async def test_play_list_folds_ghost_when_title_spacing_differs(self):
        """官方残影片名只差一个空格也必须折叠（回归：1.4.78 会留下残影）。

        资源站 / 官方记录的片名可能带空格、本插件注入的是无空格（或反之），
        「高危禁药 我却越喝越强」vs「高危禁药我却越喝越强」这类只差空白的
        标题，旧版子串比对会双双不命中，残影就叠在「继续观看」里。
        """
        brief = hgi.brief_of(SERIES_RAW)
        snap = {"guid": hg.series_guid(SID), "title": brief["title"],
                "poster": brief.get("poster") or "", "type": "TV", "lines": {},
                "_ep_index": 0, "_ep_guid": EP1_GUID, "_ep_title": "第1集"}
        self.history.record({"item_guid": EP1_GUID, "media_guid": EP1_MEDIA,
                             "ts": 30, "duration": 95,
                             "updated_at": 1700000000}, snapshot=snap)

        rec_ts = self.history.all()[0].get("updated_at") or 1700000000
        spaced = brief["title"][:2] + " " + brief["title"][2:]
        official = JSONResponse({"code": 0, "msg": "", "data": [
            {"guid": "c" * 32, "title": spaced, "path": "",
             "updated_at": rec_ts},
            {"guid": "a" * 32, "title": "本地电影", "path": "/vol1/movie.mkv"},
        ]})
        with patch.object(appmod, "forward_upstream",
                          AsyncMock(return_value=official)):
            resp = await self.client.get("/v/api/v1/play/list")
        data = resp.json()["data"]
        guids = [d.get("guid") for d in data]
        titles = [d.get("title") or d.get("tv_title") for d in data]
        self.assertIn(EP1_GUID, guids)
        self.assertIn("a" * 32, guids)
        self.assertNotIn(spaced, titles, msg=str(titles))
        self.assertEqual(len(data), 2)

    async def test_mediadb_list_injects_hongguo_card_only_when_enabled(self):
        upstream = JSONResponse({"code": 0, "msg": "", "data": [
            {"guid": "official-1", "title": "官方库", "poster": "", "posters": []}]})
        with patch.object(appmod, "forward_upstream", AsyncMock(return_value=upstream)):
            enabled = await self.client.get("/v/api/v1/mediadb/list")
        guids = [d["guid"] for d in enabled.json()["data"]]
        self.assertIn(hgi.LIB_GUID, guids)
        self.assertIn("official-1", guids)

        self.config.save({"hongguo_enabled": False})
        appmod._search_cache.clear()
        with patch.object(appmod, "forward_upstream", AsyncMock(return_value=upstream)):
            disabled = await self.client.get("/v/api/v1/mediadb/list")
        guids = [d["guid"] for d in disabled.json()["data"]]
        self.assertNotIn(hgi.LIB_GUID, guids)
        self.assertIn("official-1", guids)

    # ---------------------------------------------------------------- 搜索合并

    async def test_search_results_merge_hongguo_with_online_untouched(self):
        upstream = JSONResponse({"code": 0, "msg": "", "data": [
            {"guid": "local-1", "title": "本地片", "type": "Media"}]})
        with patch.object(appmod, "forward_upstream", AsyncMock(return_value=upstream)), \
                patch.object(appmod, "online_search", AsyncMock(return_value=[])):
            resp = await self.client.get("/v/api/v1/search/list", params={"q": "闪婚"})
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()["data"]
        self.assertIn("local-1", [r["guid"] for r in rows])
        hg_rows = [r for r in rows if str(r.get("guid", "")).startswith("hg:")]
        self.assertTrue(hg_rows, "红果搜索结果缺失")
        self.assertIn("/search", self.kernel.paths())

    async def test_search_keeps_online_results_when_kernel_is_down(self):
        self.kernel.fail_times = 99
        upstream = JSONResponse({"code": 0, "msg": "", "data": [
            {"guid": "local-1", "title": "本地片", "type": "Media"}]})
        with patch.object(appmod, "forward_upstream", AsyncMock(return_value=upstream)), \
                patch.object(appmod, "online_search", AsyncMock(return_value=[])):
            resp = await self.client.get("/v/api/v1/search/list", params={"q": "闪婚"})
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()["data"]
        self.assertEqual([r["guid"] for r in rows], ["local-1"])

    # -------------------------------------------------------------- 详情分流

    async def test_item_detail_dispatches_hongguo_guids(self):
        resp = await self.client.get(f"/v/api/v1/item/{EP1_GUID}")
        body = resp.json()
        self.assertEqual(body["code"], 0)
        self.assertTrue(str(body["data"]["guid"]).startswith("hg:"))

        lib = await self.client.get(f"/v/api/v1/item/{hgi.LIB_GUID}")
        lib_body = lib.json()
        self.assertEqual(lib_body["code"], 0)
        self.assertEqual(lib_body["data"]["title"], hgi.LIB_TITLE)

        season = await self.client.get(f"/v/api/v1/season/list/{SERIES_GUID}")
        self.assertEqual(season.json()["code"], 0)

        episodes = await self.client.get(f"/v/api/v1/episode/list/{SEASON_GUID}")
        ep_rows = episodes.json()["data"]
        self.assertTrue(ep_rows)
        self.assertTrue(all(str(r["guid"]).startswith("hg:") for r in ep_rows))

    async def test_play_info_and_stream_lists_forward_to_kernel(self):
        info = await self.client.post("/v/api/v1/play/info",
                                      json={"item_guid": EP1_GUID})
        self.assertEqual(info.json()["code"], 0)

        stream = await self.client.get(f"/v/api/v1/stream/list/{EP1_GUID}")
        data = stream.json()["data"]
        self.assertTrue(data["files"])
        self.assertIn("qualities", data)

        posted = await self.client.post("/v/api/v1/stream/list",
                                        json={"guid": EP1_GUID})
        self.assertEqual(posted.json()["code"], 0)

    async def test_play_play_returns_media_link_on_takeover_host(self):
        """手机（没勾转码）拿到的必须是 MP4 直链，不是清单。

        这一条同时钉住「后缀、wrapper、实际字节三者一致」：手机没有 HLS 转码
        能力时给它一个 `.m3u8` 地址，播放器按清单解析 MP4 字节 → 直接「链接失效」。
        """
        phone = "3.0.1 (com.trim.phone; build:3001; Android 14) okhttp/4.9.0"
        resp = await self.client.post("/v/api/v1/play/play",
                                      json={"media_guid": EP1_MEDIA},
                                      headers={"user-agent": phone})
        body = resp.json()
        self.assertEqual(body["code"], 0)
        self.assertEqual(body["data"]["wrapper"], "MP4")
        # play_link 必须是绝对地址：App 直接把它交给播放器，相对路径会当场报错、
        # 一个请求都不发。
        self.assertTrue(body["data"]["play_link"].startswith("http://"))
        self.assertIn(hgi.MEDIA_PREFIX, body["data"]["play_link"])
        self.assertTrue(body["data"]["play_link"].endswith(".mp4"))
        self.assertEqual(body["data"]["media_guid"], EP1_MEDIA)

    async def test_stream_post_carries_single_file_and_video_stream(self):
        """Web 播放器只读 file_stream / video_stream 单数对象，缺一个就判“播放出错”。"""
        resp = await self.client.post("/v/api/v1/stream",
                                      json={"media_guid": EP1_MEDIA})
        data = resp.json()["data"]
        self.assertIsInstance(data["file_stream"], dict)
        self.assertIsInstance(data["video_stream"], dict)
        self.assertEqual(data["file_stream"]["guid"], EP1_MEDIA)
        self.assertTrue(data["video_stream"]["codec_name"])
        self.assertTrue(data["video_stream"]["wrapper"])
        self.assertTrue(data["play_link"].startswith("http://"))
        self.assertIn(hgi.MEDIA_PREFIX, data["play_link"])

    async def test_tv_play_payload_declares_hls_h264(self):
        """老盒子（Android 5.1）要的是 H.264 的 HLS 清单。

        清单由接管层生成 VOD 形态（开头就声明整集片数），播放器才会一路取到
        片尾；载荷里 wrapper/codec/后缀必须一起说 HLS，说错了播放器就按错的
        方式解析（拿清单当 MP4 解 → 「无法播放」）。
        """
        tv_ua = "1.5.1 (com.trim.tv; build:15102; Android 22) okHttp/4.9.0"

        def cfg():
            return {"hongguo_transcode": True,
                    "hongguo_transcode_clients": ["tv"]}

        with patch.object(hgtrans, "_cfg", cfg):
            resp = await self.client.post(
                "/v/api/v1/play/play", json={"media_guid": EP1_MEDIA},
                headers={"user-agent": tv_ua})
        data = resp.json()["data"]
        self.assertTrue(data["play_link"].endswith(".m3u8"))
        self.assertEqual(data["wrapper"], "HLS")
        self.assertEqual(data["video_stream"]["wrapper"], "HLS")
        self.assertEqual(data["video_stream"]["codec_name"], "h264")
        self.assertTrue(data["file_stream"]["path"].endswith(".m3u8"))

    async def test_unchecked_tv_payload_is_original_stream(self):
        """没勾「电视/盒子」的电视：直连原始流，不转码不降质。

        转不转只看那三个勾，不再有按 IP/UA 点名的第二套名单。
        """
        ua = "1.5.1 (com.trim.tv; build:15102; Android 30) okHttp/4.9.0"

        def cfg():
            return {"hongguo_transcode": True,
                    "hongguo_transcode_clients": []}

        with patch.object(hgtrans, "_cfg", cfg):
            resp = await self.client.post(
                "/v/api/v1/play/play", json={"media_guid": EP1_MEDIA},
                headers={"user-agent": ua})
        data = resp.json()["data"]
        self.assertTrue(data["play_link"].endswith(".mp4"))
        self.assertEqual(data["video_stream"]["codec_name"], "hevc")

    async def test_payload_then_fetch_is_traceable(self):
        """管理台要能回答「载荷下发后有没有回来取流」——这是区分
        客户端拒载荷 / 服务端取流失败的唯一直接证据。"""
        tv_ua = "1.5.1 (com.trim.tv; build:15102; Android 22) okHttp/4.9.0"
        resp = await self.client.post(
            "/v/api/v1/play/play", json={"media_guid": EP1_MEDIA},
            headers={"user-agent": tv_ua})
        link = resp.json()["data"]["play_link"]
        lm = hgtrans.last_media()
        self.assertEqual(lm["stage"], "payload")
        self.assertIn("已下发", lm["why"])
        self.assertEqual(lm["quality"], "h264")

        got = await self.client.get(link, headers={"user-agent": tv_ua})
        # 测试机没有 ffmpeg：整集 MP4 起不来 → 逐级回退（可能 302 到 HLS 或
        # 直接回原始流），但绝不能 404/500 —— 能播的不能因为转码变不能播。
        self.assertIn(got.status_code, (200, 302))
        lm = hgtrans.last_media()
        self.assertEqual(lm["stage"], "media")
        self.assertNotIn("已下发", lm["why"])

    # ------------------------------------------------------ /hgmedia/ 播放转发

    async def test_playlist_is_rewritten_to_takeover_paths(self):
        resp = await self.client.get(EP1_MEDIA.replace("hg:m:", "hgmedia/", 1)
                                     if False else
                                     hgi.media_path(EP1_GUID))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("application/vnd.apple.mpegurl", resp.headers["content-type"])
        self.assertEqual(resp.headers["cache-control"], "no-store")
        text = resp.text
        self.assertNotIn("cdn.test/k.key", text)
        expected_key = appmod._hg_b64("https://cdn.test/k.key")
        self.assertIn(expected_key, text)
        targets = {appmod._hg_unb64(t) for t in
                   re.findall(r"/hgmedia/seg/([A-Za-z0-9_\-=]+)", text)}
        self.assertEqual(len(targets), 3)
        self.assertIn("https://cdn.test/k.key", targets)
        self.assertEqual({t.rsplit("/", 1)[-1] for t in targets
                          if t.endswith(".ts")}, {"seg1.ts", "abs2.ts"})

    async def test_seg_relay_scopes_api_key_to_kernel_only(self):
        kernel_seg = hgi.MEDIA_PREFIX + "seg/" + appmod._hg_b64(
            "http://127.0.0.1:8788/stream?series_id=1")
        cdn_seg = hgi.MEDIA_PREFIX + "seg/" + appmod._hg_b64("https://cdn.test/seg1.ts")
        self.media_calls.clear()

        first = await self.client.get(kernel_seg)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.media_calls[-1].headers.get("x-api-key"), "local-key")

        second = await self.client.get(cdn_seg)
        self.assertEqual(second.status_code, 200)
        self.assertIsNone(self.media_calls[-1].headers.get("x-api-key"))

    async def test_hgmedia_returns_404_when_disabled(self):
        self.config.save({"hongguo_enabled": False})
        resp = await self.client.get(hgi.media_path(EP1_GUID))
        self.assertEqual(resp.status_code, 404)

    # ---------------------------------------------------------- 扩展接口分派

    async def test_ext_action_dispatch_handles_status_search_and_unknown(self):
        status = await self.client.get("/v/api/ext/hongguo/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["code"], 0)

        found = await self.client.post("/v/api/ext/hongguo/search",
                                       json={"keyword": "闪婚"})
        self.assertEqual(found.status_code, 200)
        self.assertEqual(found.json()["code"], 0)

        unknown = await self.client.get("/v/api/ext/hongguo/nope")
        self.assertEqual(unknown.json()["code"], 1)
        self.assertIn("未知", unknown.json()["msg"])

    # -------------------------------------------------------- 既有链路回归校验

    async def test_non_hongguo_requests_still_go_upstream(self):
        upstream = JSONResponse({"code": 0, "msg": "", "data": {
            "guid": "plain-guid", "title": "透传详情"}})
        forward = AsyncMock(return_value=upstream)
        with patch.object(appmod, "forward_upstream", forward):
            resp = await self.client.get("/v/api/v1/item/plain-guid")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["title"], "透传详情")
        self.assertTrue(forward.await_count >= 1)

        health = await self.client.get("/_ext/healthz")
        self.assertTrue(health.json()["ok"])


    async def test_library_browse_lists_hongguo_cards(self):
        body = {"ancestor_guid": hgi.LIB_GUID, "parent_guid": hgi.LIB_GUID,
                "page": 1}
        resp = await self.client.post("/v/api/v1/item/list", json=body)
        payload = resp.json()
        self.assertEqual(payload["code"], 0)
        rows = payload["data"]["list"]
        self.assertTrue(rows)
        self.assertTrue(all(str(r.get("guid", "")).startswith("hg:")
                           for r in rows))
        self.assertEqual(payload["data"]["mdb_category"], "Mix")
        self.assertIn("/rank", self.kernel.paths())

        old = await self.client.post("/v/api/v1/item/list",
                                    json={"ancestor_guid": hgi.LIB_GUID,
                                          "parent_guid": hgi.LIB_GUID,
                                          "board": "new"})
        self.assertEqual(old.json()["code"], 0)
        self.assertIn("/latest", self.kernel.paths())

    async def test_library_card_disable_returns_empty_list(self):
        self.config.save({"hongguo_enabled": False})
        resp = await self.client.post("/v/api/v1/item/list",
                                      json={"ancestor_guid": hgi.LIB_GUID,
                                            "parent_guid": hgi.LIB_GUID})
        payload = resp.json()
        self.assertEqual(payload["code"], 0)
        self.assertEqual(payload["data"]["list"], [])
        self.assertEqual(payload["data"]["mdb_name"], hgi.LIB_TITLE)


if __name__ == "__main__":
    unittest.main()
