"""服务端转码的「谁该转」判定。

设计前提（用户反复强调）：转码不是必须的，是给**本来播不了**的端兜底。
判定只有一处表达——三个勾（电视/盒子、网页、手机）：勾了哪个端，哪个端才转；
一个都不勾＝全部直连原始流。以前那套「按 IP/UA 点名的强制转码/强制直连名单」
已经删除，因为它和勾选说的是同一件事，两套同时存在必然互相推翻。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config as configmod
import hgtrans

# 用户那台老盒子（Android 5.1 = API 22）
OLD_BOX = "1.5.1 (com.trim.tv; build:15102; Android 22) okHttp/4.9.0"
# 新电视：写 API Level
NEW_TV_API = "1.5.1 (com.trim.tv; build:16000; Android 30) okHttp/4.9.0"
# 新电视：写版本号
NEW_TV_VER = "1.5.1 (com.trim.tv; build:16000; Android 13) okHttp/4.9.0"
WEB = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "Chrome/120 Safari/537.36 trimemedia-web")
PHONE = "3.0.1 (com.trim.phone; build:3001; Android 14) okHttp/4.9.0"
UNKNOWN = "SomethingNative/1.0"


class _Req:
    def __init__(self, ua: str, ip: str = "192.168.1.50"):
        self.headers = {"user-agent": ua}
        self.client = type("C", (), {"host": ip})()


def _cfg(**kw):
    base = {"hongguo_transcode": True,
            "hongguo_transcode_clients": ["tv"]}
    base.update(kw)
    return lambda: base


class EnabledForTests(unittest.TestCase):
    def test_checked_group_transcodes(self):
        with patch.object(hgtrans, "_cfg", _cfg()):
            self.assertTrue(hgtrans.enabled_for(_Req(NEW_TV_API)))
            self.assertTrue(hgtrans.enabled_for(_Req(OLD_BOX)))

    def test_unchecked_group_streams_direct(self):
        # 手机/网页没勾 → 直连原始流，这是默认状态，不是「漏配」
        with patch.object(hgtrans, "_cfg", _cfg()):
            self.assertFalse(hgtrans.enabled_for(_Req(PHONE)))
            self.assertFalse(hgtrans.enabled_for(_Req(WEB)))
            self.assertFalse(hgtrans.enabled_for(_Req(UNKNOWN)))

    def test_nothing_checked_means_no_transcode(self):
        """一个都不勾是合法状态：全部直连，不能被兜成「至少转电视」。"""
        with patch.object(hgtrans, "_cfg",
                          _cfg(hongguo_transcode_clients=[])):
            for ua in (NEW_TV_API, OLD_BOX, PHONE, WEB, UNKNOWN):
                self.assertFalse(hgtrans.enabled_for(_Req(ua)), ua)

    def test_any_kind_can_be_checked(self):
        for group, ua in (("tv", OLD_BOX), ("web", WEB), ("mobile", PHONE)):
            with patch.object(hgtrans, "_cfg",
                              _cfg(hongguo_transcode_clients=[group])):
                self.assertTrue(hgtrans.enabled_for(_Req(ua)), group)

    def test_master_switch_still_wins(self):
        with patch.object(hgtrans, "_cfg",
                          _cfg(hongguo_transcode=False)):
            for ua in (NEW_TV_API, OLD_BOX, PHONE, WEB):
                self.assertFalse(hgtrans.enabled_for(_Req(ua)), ua)

    def test_no_per_device_lists_left(self):
        """按 IP/UA 点名的两套名单必须彻底消失，否则又会和勾选打架。"""
        self.assertFalse(hasattr(hgtrans, "device_verdict"))
        self.assertNotIn("hongguo_transcode_list", configmod.DEFAULTS)
        self.assertNotIn("hongguo_direct_list", configmod.DEFAULTS)
        self.assertIn("hongguo_transcode_list", configmod._DEPRECATED)
        self.assertIn("hongguo_direct_list", configmod._DEPRECATED)


class TvQualityTests(unittest.TestCase):
    """画质偏好对所有端一致生效；「TV/盒子画质」那一档已删除。

    它当年只是拿来试某台盒子换哪条源不卡，现在设备差异只由「服务端转码」的
    三个勾表达，画质偏好只有一个。
    """

    def test_same_quality_for_every_kind(self):
        import app as appmod
        import hginject as hgi
        with patch.object(hgi, "default_quality", lambda: "720p"):
            for req in (_Req(NEW_TV_API), _Req(OLD_BOX), _Req(PHONE),
                        _Req(WEB)):
                self.assertEqual(appmod._hg_device_quality(req), "720p")

    def test_default_quality_is_h264(self):
        import hginject as hgi
        fake = type("C", (), {"get": staticmethod(lambda: {})})()
        with patch("config.config", fake, create=True):
            self.assertEqual(hgi.default_quality(), hgi.PREFER_H264)

    def test_tv_quality_key_is_gone(self):
        self.assertNotIn("hongguo_tv_quality", configmod.DEFAULTS)
        self.assertIn("hongguo_tv_quality", configmod._DEPRECATED)


class DeliveryTests(unittest.TestCase):
    """转码之后怎么交给设备：电视给清单，网页给整集 MP4。"""

    def test_auto_gives_web_mp4_and_tv_hls(self):
        # 电视/盒子自带播放器能解 HLS 清单；浏览器里的 <video> 不能，Chrome
        # 只吃 MP4，给它清单就是「无法播放」。所以 auto 下网页单独给 MP4。
        import app as appmod
        cfg = type("C", (), {"get": staticmethod(lambda: {
            "hongguo_tv_delivery": "auto"})})()
        with patch.object(appmod, "config", cfg):
            self.assertEqual(appmod._hg_delivery(_Req(OLD_BOX)), "hls")
            self.assertEqual(appmod._hg_delivery(_Req(NEW_TV_API)), "hls")
            self.assertEqual(appmod._hg_delivery(_Req(WEB)), "mp4")

    def test_explicit_mode_wins(self):
        import app as appmod
        for mode in ("mp4", "hls"):
            cfg = type("C", (), {"get": staticmethod(
                lambda m=mode: {"hongguo_tv_delivery": m})})()
            with patch.object(appmod, "config", cfg):
                self.assertEqual(appmod._hg_delivery(_Req(OLD_BOX)), mode)
                self.assertEqual(appmod._hg_delivery(_Req(WEB)), mode)

    def test_garbage_mode_falls_back_to_hls(self):
        import app as appmod
        cfg = type("C", (), {"get": staticmethod(lambda: {
            "hongguo_tv_delivery": "whatever"})})()
        with patch.object(appmod, "config", cfg):
            self.assertEqual(appmod._hg_delivery(_Req(OLD_BOX)), "hls")


if __name__ == "__main__":
    unittest.main()
