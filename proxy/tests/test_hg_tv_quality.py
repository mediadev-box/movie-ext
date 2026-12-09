"""画质档位：一个「画质偏好」，所有端一致；「TV / 盒子画质」已删除。

那个单独档位当年只为试「某台盒子换哪条源不卡」，现在设备差异交给
「服务端转码」的勾选/名单，画质偏好对所有端生效（默认「优先H.264」）。

关键区分（这条线以前被搅在一起，手机播不了就是它引起的）：
  * 「优先H.264」= 向内核要 H.264 的**源**，不转码 → 交付 MP4；
  * 只有「这次真的转码」才交付 HLS 清单。
"""
from __future__ import annotations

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
import providers
import store as storemod

SID = "7301234567890123456"
TV_UA = "Dart/3.2 (dart:io) fnmedia/1.0.0 (android; 13; tv; com.trim.tv)"
PHONE_UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
            "Chrome/120 Mobile fnmedia/1.0.0 android")


def _brief() -> dict:
    return {"guid": hg.series_guid(SID), "series_id": SID, "title": "测试短剧",
            "episodes": 3, "total": 3, "year": "2026",
            "locator": {"kind": "hongguo", "series_id": SID}}


class StreamQualityUnitTests(unittest.TestCase):
    def test_default_quality_is_prefer_h264(self):
        with patch.object(hgi.hg, "_config_dict", lambda: {}):
            data = hgi.stream_list(_brief())
        # h264 是策略值，展示层要给播放器认识的分辨率枚举
        self.assertEqual(data["video_streams"][0]["resolution_type"], "1080p")
        self.assertEqual(
            hgi.parse_media_path(data["files"][0]["path"]).quality,
            hgi.PREFER_H264)

    def test_global_quality_reaches_token(self):
        with patch.object(hgi.hg, "_config_dict",
                          lambda: {"hongguo_quality": "540p"}):
            data = hgi.stream_list(_brief())
        self.assertEqual(
            hgi.parse_media_path(data["files"][0]["path"]).quality, "540p")
        self.assertEqual(data["video_streams"][0]["resolution_type"], "540p")

    def test_invalid_quality_falls_back_to_prefer_h264(self):
        with patch.object(hgi.hg, "_config_dict",
                          lambda: {"hongguo_quality": "8k"}):
            data = hgi.stream_list(_brief())
        self.assertEqual(
            hgi.parse_media_path(data["files"][0]["path"]).quality,
            hgi.PREFER_H264)

    def test_h264_without_transcode_is_plain_mp4(self):
        """「优先H.264」但没勾转码：交给播放器的是普通 MP4（内核给的 H.264 源）。"""
        with patch.object(hgi.hg, "_config_dict",
                          lambda: {"hongguo_quality": hgi.PREFER_H264}):
            data = hgi.stream_list(_brief(), None, "", "hls", False)
        f, v = data["files"][0], data["video_streams"][0]
        self.assertTrue(f["path"].endswith(".mp4"))
        self.assertTrue(f["file_name"].endswith(".mp4"))
        self.assertEqual(v["wrapper"], "MP4")
        self.assertEqual(v["codec_name"], "hevc")
        self.assertTrue(data["qualities"])

    def test_h264_with_transcode_is_hls(self):
        """真转码时才交付 HLS 清单，载荷必须如实声明（声明错了播放器解不了）。"""
        with patch.object(hgi.hg, "_config_dict",
                          lambda: {"hongguo_quality": hgi.PREFER_H264}):
            data = hgi.stream_list(_brief(), None, "", "hls", True)
        f, v = data["files"][0], data["video_streams"][0]
        self.assertTrue(f["path"].endswith(".m3u8"))
        self.assertTrue(f["file_name"].endswith(".m3u8"))
        self.assertEqual(v["wrapper"], "HLS")
        self.assertEqual(v["codec_name"], "h264")
        self.assertEqual(v["profile"], "high")
        self.assertEqual(data["qualities"], [])

    def test_prefer_h264_omits_quality_param(self):
        """h264 必须翻译成「不下发 quality」，内核才会走编码优先分支。

        原样透传 "h264" 内核解析不出像素数，会走分辨率升序、反而选最低档。
        """
        relay = hgi.Relay(hg.series_guid(SID), SID, 1, hgi.PREFER_H264)
        self.assertNotIn("quality", relay.params())
        self.assertEqual(
            hgi.Relay(hg.series_guid(SID), SID, 1, "540p").params()["quality"],
            "540p")


class QualityRouteTests(unittest.IsolatedAsyncioTestCase):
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
                          "hongguo_quality": "1080p"})
        self.store = storemod.Store()
        self.addCleanup(self.store.close)
        self.history = histmod.History()
        for module, name, value in [
            (appmod, "config", self.config), (appmod, "store", self.store),
            (appmod, "history", self.history), (storemod, "store", self.store),
            # hongguo._config_dict() 读模块级 config.config，必须一并替换，
            # 否则全局画质兜底会读到真实状态文件。
            (configmod, "config", self.config),
        ]:
            item = patch.object(module, name, value)
            item.start()
            self.addCleanup(item.stop)

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=appmod.app),
            base_url="http://fnmedia.test")
        self.addAsyncCleanup(self.client.aclose)

    async def _stream_list(self, ua: str) -> dict:
        resp = await self.client.get(
            f"/v/api/v1/stream/list/{hg.series_guid(SID)}",
            headers={"user-agent": ua})
        self.assertEqual(resp.status_code, 200)
        return resp.json()["data"]

    async def test_tv_and_phone_get_the_same_quality(self):
        """一个「画质偏好」管所有端；TV 不再有单独档位。"""
        self.config.save({"hongguo_quality": "540p"})
        for ua in (TV_UA, PHONE_UA):
            data = await self._stream_list(ua)
            self.assertEqual(
                hgi.parse_media_path(data["files"][0]["path"]).quality, "540p")

    async def test_removed_tv_quality_key_is_ignored(self):
        """老配置/老页面再提交 hongguo_tv_quality 也不再收（键已弃用）。"""
        self.assertNotIn("hongguo_tv_quality", configmod.DEFAULTS)
        self.assertIn("hongguo_tv_quality", configmod._DEPRECATED)
        resp = await self.client.post("/v/api/ext/config",
                                      json={"hongguo_tv_quality": "540p"})
        self.assertEqual(resp.json()["code"], 0)
        self.assertNotIn("hongguo_tv_quality", self.config.get())

    async def test_h264_quality_saved_through_config_api(self):
        resp = await self.client.post("/v/api/ext/config",
                                      json={"hongguo_quality": hgi.PREFER_H264})
        self.assertEqual(resp.json()["code"], 0)
        self.assertEqual(self.config.get()["hongguo_quality"], hgi.PREFER_H264)
        data = await self._stream_list(PHONE_UA)
        self.assertEqual(
            hgi.parse_media_path(data["files"][0]["path"]).quality,
            hgi.PREFER_H264)


if __name__ == "__main__":
    unittest.main()
