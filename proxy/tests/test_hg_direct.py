"""直连（不转码）取流路径的测试。

手机这类端不勾「服务端转码」时，请求直接转发内核原始流。这条路上曾经有一个
致命细节：内核的 415/404/500（例如 BVC2_ONLY）被改写成 200，错误 JSON 当成
视频流发给播放器，APP 只能报「链接失效」。而且直连不产生分片，面板上什么都
看不到。这两点都在这里钉住。
"""
from __future__ import annotations

import asyncio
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
import hgtrans
import hginject as hgi
import hongguo as hg
import providers
import store as storemod
from conftest import SERIES_RAW, make_settings

SID = SERIES_RAW["series_id"]
EP1 = hg.episode_guid(SID, 1)
EP1_GUID = EP1
MP4_BYTES = (b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
             b"\x00\x00\x00\x08moov" + b"\x00" * 16 + b"\x00\x00\x00\x08mdat"
             + b"\x00" * 16)

PHONE = ("3.0.1 (com.trim.phone; build:3001; Android 14) okhttp/4.9.0")
TV_UA = "1.5.1 (com.trim.tv; build:15102; Android 22) okHttp/4.9.0"

PLAYLIST = ("#EXTM3U\n#EXT-X-VERSION:4\n#EXTINF:6,\nseg1.ts\n#EXT-X-ENDLIST\n")


class _Body(httpx.AsyncByteStream):
    """可被 aread()/aiter_raw() 读取一次的内存流。"""

    def __init__(self, data: bytes):
        self._data = data

    async def __aiter__(self):
        yield self._data


class _FakeReq:
    """只够 _hg_needs_faststart 用的 Request 替身（要 app.state.ext）。"""

    def __init__(self, ua: str = PHONE):
        self.headers = {"user-agent": ua}
        self.client = type("C", (), {"host": "192.168.1.50"})()
        self.app = appmod.app


class DirectPathTests(unittest.IsolatedAsyncioTestCase):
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
                          "hongguo_enabled": True,
                          "hongguo_transcode": False,
                          "hongguo_transcode_clients": ["tv"]})
        self.store = storemod.Store()
        self.addCleanup(self.store.close)
        self.history = histmod.History()
        for module, name, value in [(appmod, "config", self.config),
                                    (appmod, "store", self.store),
                                    (appmod, "history", self.history)]:
            p = patch.object(module, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in [("_cfg", lambda: {"hongguo_transcode": False,
                                              "hongguo_transcode_clients": ["tv"]})]:
            p = patch.object(hgtrans, name, value)
            p.start()
            self.addCleanup(p.stop)
        hgtrans._direct.update({"ts": 0.0, "n": 0, "status": 0, "ctype": "",
                                "size": 0, "note": "", "ua": "", "kind": ""})
        appmod._HG_FASTSTART_CACHE.clear()
        self.kernel_reply = httpx.Response(200, content=MP4_BYTES,
                                           headers={"Content-Type": "video/mp4"})

        def handle(request: httpx.Request):
            base = self.kernel_reply
            # 每次都要给一份新的、可流式读的 Response：同一个实例读过一次就
            # StreamConsumed，字节响应也不支持 aiter_raw。
            return httpx.Response(base.status_code, headers=base.headers,
                                  stream=_Body(base.content))

        self.network = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(self.network.aclose)
        appmod.app.state.ext = self.network
        appmod.app.state.up = self.network
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=appmod.app),
            base_url="http://127.0.0.1:5666")
        self.addAsyncCleanup(self.client.aclose)

    @property
    def media_url(self) -> str:
        return hgi.media_path(EP1)

    async def test_ok_stream_is_passed_through(self):
        r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, MP4_BYTES)
        self.assertIn("video/mp4", r.headers.get("content-type", ""))

    async def test_kernel_error_is_not_disguised_as_video(self):
        self.kernel_reply = httpx.Response(
            415, json={"code": "BVC2_ONLY", "msg": "仅 BVC2 片源，浏览器无法解码"})
        r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 415)
        self.assertIn("BVC2_ONLY", r.text)
        self.assertNotIn("video/mp4", r.headers.get("content-type", ""))

    async def test_kernel_500_keeps_status(self):
        self.kernel_reply = httpx.Response(500, text="boom")
        r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 500)
        self.assertIn("boom", r.text)

    async def test_error_is_recorded_for_the_panel(self):
        self.kernel_reply = httpx.Response(415, json={"code": "BVC2_ONLY"})
        await self.client.get(self.media_url, headers={"user-agent": PHONE})
        d = hgtrans.direct_stats()
        self.assertGreaterEqual(d["n"], 1)
        self.assertEqual(d["status"], 415)
        self.assertIn("取流失败", d["note"])
        self.assertEqual(d["kind"], "android")

    async def test_200_with_json_body_is_reported_as_error(self):
        self.kernel_reply = httpx.Response(200, json={"code": -1, "msg": "无直链"})
        r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 502)
        self.assertIn("无直链", r.text)

    async def test_direct_error_does_not_auto_transcode(self):
        """内核报 415 → 原样回给播放器，服务端不替它按转码键。

        「只有点了按钮才转码」是用户的硬规则；直连失败也属于「没点就不转」。
        """
        self.kernel_reply = httpx.Response(415, json={"code": "BVC2_ONLY"})
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        with patch.object(hgtrans, "_cfg",
                          lambda: {"hongguo_transcode": True,
                                   "hongguo_transcode_clients": ["tv"]}), \
                patch.object(appmod, "_hg_convert", fake_convert), \
                patch.object(appmod, "_hg_bg_tidy", lambda relay, root: None), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(calls, [])
        self.assertEqual(r.status_code, 415)

    async def test_master_switch_off_never_transcodes(self):
        """总开关关着 = 一律不转。"""
        self.kernel_reply = httpx.Response(415, json={"code": "BVC2_ONLY"})
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        with patch.object(appmod, "_hg_convert", fake_convert), \
                patch.object(appmod, "_hg_bg_tidy", lambda relay, root: None), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(calls, [])
        self.assertEqual(r.status_code, 415)

    async def test_direct_never_waits_in_request(self):
        """直连＝拿到就发：请求里不探测、不重封装、不碰转码，整理全丢后台。"""
        tidied = []
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        with patch.object(hgtrans, "remux_ready", lambda relay: None), \
                patch.object(appmod, "_hg_bg_tidy",
                             lambda relay, root: tidied.append(relay.guid)), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None), \
                patch.object(hgtrans, "_cfg",
                             lambda: {"hongguo_transcode": True,
                                      "hongguo_transcode_clients": []}), \
                patch.object(appmod, "_hg_convert", fake_convert):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(calls, [])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, MP4_BYTES)
        # 整理交给后台，请求本身不承担任何等待
        self.assertEqual(len(tidied), 1)

    async def test_tidied_container_is_served_when_ready(self):
        """后台整理好了就发整理好的那份：零等待，且一定播得动。"""
        ready = Path(self.enterContext(tempfile.TemporaryDirectory())) / "e1.mp4"
        ready.write_bytes(MP4_BYTES * 4)
        with patch.object(hgtrans, "remux_ready", lambda relay: ready), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, ready.read_bytes())

    async def test_probe_tells_how_to_serve_the_source(self):
        probe = appmod._hg_probe_direct
        relay = hgi.parse_media_path(hgi.media_path(EP1))
        req = _FakeReq()
        # 头里 moov 在 mdat 之前 → 可以原样直连，不用重封装
        self.assertEqual(await probe(relay, "http://kernel/x", {}, req), (200, ""))
        appmod._HG_FASTSTART_CACHE.clear()
        self.kernel_reply = httpx.Response(415, json={"code": "BVC2_ONLY"})
        status, mode = await probe(relay, "http://kernel/x", {}, req)
        self.assertEqual((status, mode), (415, ""))
        appmod._HG_FASTSTART_CACHE.clear()
        # 内核给的是清单（不是视频流）→ 直连不成立，得转码
        self.kernel_reply = httpx.Response(
            200, text=PLAYLIST, headers={"Content-Type": "application/vnd.apple.mpegurl"})
        self.assertEqual(await probe(relay, "http://kernel/x", {}, req), (200, "other"))

    async def test_playlist_source_is_passed_through_without_transcoding(self):
        """内核给的是清单而不是 MP4：直连就照原样给，不再自动改走转码。

        「是不是视频流」原本要在请求里探一遍才知道；现在直连不探测、不判断，
        内容对不对交给播放器和用户（解不动就勾那个端）。
        """
        self.kernel_reply = httpx.Response(
            200, text=PLAYLIST,
            headers={"Content-Type": "application/vnd.apple.mpegurl"})
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        tc_on = {"hongguo_transcode": True,
                 "hongguo_transcode_clients": ["tv"]}
        with patch.object(hgtrans, "_cfg", lambda: tc_on), \
                patch.object(appmod, "_hg_convert", fake_convert), \
                patch.object(appmod, "_hg_bg_tidy", lambda relay, root: None), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(calls, [])
        self.assertEqual(r.status_code, 200)


    async def test_phone_quality_h264_is_not_a_transcode_signal(self):
        """手机选了「优先H.264」只是「要 H.264 源」，不等于要 NAS 转码。

        这条兜底原本只服务电视（播放器网络栈的 UA 不带 com.trim.tv），但它只看
        token 档位；手机带上 h264 档就会被误判成电视、明明没勾也进转码。
        """
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        tc_on = {"hongguo_transcode": True,
                 "hongguo_transcode_clients": ["tv"],}
        with patch.object(hgtrans, "_cfg", lambda: tc_on), \
                patch.object(appmod, "_hg_convert", fake_convert):
            r = await self.client.get(hgi.media_path(EP1_GUID, "h264"),
                                      headers={"user-agent": PHONE})
        self.assertEqual(calls, [])
        # 老链接是 .m3u8（按 h264 档生成过），但这次不转码 → 302 到 .mp4，
        # 让后缀和实际给的字节对上，否则播放器按清单解析就报「链接失效」。
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["location"].endswith(".mp4"))

    async def test_unknown_ua_is_no_longer_treated_as_tv(self):
        """认不出类型的 UA 不再因为带 h264 档就被当成电视拉去转码。

        以前有一条「电视兜底」：只要 token 档是 h264 且电视勾着，就判成电视。
        它会把 UA 认不出来的端起（包括手机）一律拖进转码。现在转码只认三个勾，
        认不出类型就是不转。
        """
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "不该被调用", False

        tc_on = {"hongguo_transcode": True,
                 "hongguo_transcode_clients": ["tv"]}
        with patch.object(hgtrans, "_cfg", lambda: tc_on), \
                patch.object(appmod, "_hg_convert", fake_convert):
            await self.client.get(hgi.media_path(EP1_GUID, "h264"),
                                  headers={"user-agent": "SomethingNative/1.0"})
        self.assertEqual(calls, [])

    async def test_checked_tv_still_transcodes(self):
        """勾了「电视/盒子」＋ 真电视 UA → 转码照旧（这是唯一入口）。"""
        calls = []

        async def fake_convert(relay, url, headers, request):
            calls.append(url)
            return "", "转码器不可用", False

        tc_on = {"hongguo_transcode": True,
                 "hongguo_transcode_clients": ["tv"]}
        with patch.object(hgtrans, "_cfg", lambda: tc_on), \
                patch.object(appmod, "_hg_convert", fake_convert):
            await self.client.get(hgi.media_path(EP1_GUID, "h264"),
                                  headers={"user-agent": TV_UA})
        self.assertEqual(len(calls), 1)


FASTSTART_MP4 = MP4_BYTES
MOOV_AT_END_MP4 = (b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
                   b"\x00\x00\x00\x08mdat" + b"\x00" * 32 + b"\x00\x00\x00\x08moov")


async def _no_headers(client=None):
    """测试里不真去要内核鉴权头（离线环境那条路会一直等）。"""
    return {}


class FaststartTests(DirectPathTests):
    """直连端遇到 moov 在末尾的源文件：无损重封装，不重编码。"""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        appmod._HG_FASTSTART_CACHE.clear()
        # 「在播就不整理」那条闸：用例之间要归零，否则上一条的直连请求
        # 会把这一条的后台整理挡住（那不是故障，是闸在工作）。
        appmod._HG_DIRECT_LAST = 0.0
        self.remux_file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "r.mp4"
        self.remux_file.write_bytes(FASTSTART_MP4 * 4)
        self.remux_calls = []

        def fake_ensure(relay, url, headers, wait=0.0):
            self.remux_calls.append(url)
            async def _inner():
                return str(self.remux_file), "无损重封装完成"
            return _inner()

        self._patch("ensure_faststart", fake_ensure)
        self._patch("remux_ready", lambda relay: None)

    def _patch(self, name, value):
        p = patch.object(hgtrans, name, value)
        p.start()
        self.addCleanup(p.stop)

    async def test_moov_at_end_is_served_raw_then_tidied(self):
        """索引在末尾也不在请求里等：先原样发，整理交给后台。"""
        tidied = []
        self.kernel_reply = httpx.Response(200, content=MOOV_AT_END_MP4,
                                           headers={"Content-Type": "video/mp4"})
        with patch.object(appmod, "_hg_bg_tidy",
                          lambda relay, root: tidied.append(relay.guid)), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, MOOV_AT_END_MP4)
        self.assertEqual(len(tidied), 1)
        self.assertEqual(self.remux_calls, [])

    async def test_background_tidy_remuxes_when_moov_at_end(self):
        """后台整理：探到 moov 在末尾就拉起重封装（不等它跑完）。"""
        relay = hgi.parse_media_path(hgi.media_path(EP1))
        self.kernel_reply = httpx.Response(200, content=MOOV_AT_END_MP4,
                                           headers={"Content-Type": "video/mp4"})
        with patch.object(hgi, "relay_headers", _no_headers):
            appmod._hg_bg_tidy(relay, "http://kernel")
            for _ in range(40):
                await asyncio.sleep(0.02)
                if self.remux_calls:
                    break
        self.assertEqual(len(self.remux_calls), 1)

    async def test_background_tidy_skips_faststart_source(self):
        """本来就是 faststart 的源不白拷一遍。"""
        relay = hgi.parse_media_path(hgi.media_path(EP1))
        self.kernel_reply = httpx.Response(200, content=FASTSTART_MP4,
                                           headers={"Content-Type": "video/mp4"})
        with patch.object(hgi, "relay_headers", _no_headers):
            appmod._hg_bg_tidy(relay, "http://kernel")
            await asyncio.sleep(0.3)
        self.assertEqual(self.remux_calls, [])

    async def test_already_faststart_streams_raw(self):
        self.kernel_reply = httpx.Response(200, content=FASTSTART_MP4,
                                           headers={"Content-Type": "video/mp4"})
        with patch.object(appmod, "_hg_bg_tidy", lambda relay, root: None), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.remux_calls, [])
        self.assertEqual(r.content, FASTSTART_MP4)

    async def test_remux_failure_falls_back_to_raw(self):
        def failing(relay, url, headers, wait=0.0):
            self.remux_calls.append(url)
            async def _inner():
                return "", "无损重封装失败"
            return _inner()

        self._patch("ensure_faststart", failing)
        self.kernel_reply = httpx.Response(200, content=MOOV_AT_END_MP4,
                                           headers={"Content-Type": "video/mp4"})
        with patch.object(appmod, "_hg_bg_tidy", lambda relay, root: None), \
                patch.object(appmod, "_hg_prefetch_next_direct",
                             lambda relay, root: None):
            r = await self.client.get(self.media_url, headers={"user-agent": PHONE})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, MOOV_AT_END_MP4)

    def test_remux_command_is_copy_only(self):
        cmd = hgtrans._build_remux_cmd("/x/ffmpeg", "http://k/stream",
                                       {"X-Key": "1"}, Path("/tmp/o.mp4"))
        joined = " ".join(cmd)
        self.assertIn("-c copy", joined)
        self.assertIn("+faststart", joined)
        for banned in ("-c:v", "libx264", "scale", "hwupload", "-b:v"):
            self.assertNotIn(banned, joined)


if __name__ == "__main__":
    unittest.main()
