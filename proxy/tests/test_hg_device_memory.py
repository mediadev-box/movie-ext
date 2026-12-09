"""端身份记忆：同一台电视，页面请求带 com.trim.tv，播放器取流却不带。

真实故障（反复出现三次：1.4.84、1.4.119、现在）：勾了「电视/盒子」，
播放时面板却显示「运行中 0 路」。原因不是总开关，也不是 ffmpeg——是那一次
请求的 UA 认不出是电视（播放器用自己的网络栈：okhttp / ExoPlayer），
于是按「没勾任何端」处理，直接发了原始流。

修法：记住「哪台设备以什么身份来过」。同一 IP 曾经明确是 TV / 网页 / iOS，
后面它认不出的请求也按那个身份算。回环地址不记（反代后面所有请求同 IP）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import client as clientmod  # noqa: E402

PROXY = Path(__file__).resolve().parents[1]

TV_UA = ("com.trim.tv/1.0 (Linux; Android 12; TV) okhttp/4.9.0")
PHONE_UA = ("com.trim.media.android/1.0 (Linux; Android 13) okhttp/4.9.0")
PLAYER_UA = "stagefright/1.2 (Linux;Android 9)"


class _Peer:
    def __init__(self, host):
        self.host = host


class _Req:
    def __init__(self, ua, host, xff=""):
        self.headers = {"user-agent": ua}
        if xff:
            self.headers["x-forwarded-for"] = xff
        self.client = _Peer(host)


def _reset():
    clientmod._DEV_KIND.clear()


def test_tv_identity_carries_over_to_player_requests():
    _reset()
    r1 = _Req(TV_UA, "192.168.10.106")
    assert clientmod.resolve(r1).kind == clientmod.TV
    # 播放器自己来取流：UA 认不出，但同一台设备，仍必须是 TV
    assert clientmod.resolve(_Req(PLAYER_UA, "192.168.10.106")).kind == clientmod.TV


def test_phone_stays_phone():
    _reset()
    clientmod.resolve(_Req(TV_UA, "192.168.10.106"))
    assert clientmod.resolve(_Req(PHONE_UA, "192.168.10.50")).kind == clientmod.ANDROID


def test_loopback_is_never_remembered():
    """反代后面所有请求同一个 IP：记了就全串了，宁可退回按 UA 判。"""
    _reset()
    clientmod.resolve(_Req(TV_UA, "127.0.0.1"))
    # 回环不记：这条 UA 只会被按字面判成安卓，不会被上一条带成 TV
    assert clientmod.resolve(_Req(PLAYER_UA, "127.0.0.1")).kind == clientmod.ANDROID


def test_transcode_gate_uses_the_resolved_identity():
    src = (PROXY / "hgtrans.py").read_text(encoding="utf-8")
    m = re.search(r"^def enabled_for\(", src, re.M)
    body = src[m.end():m.end() + 900]
    assert "clientmod.resolve(request)" in body, \
        "转码闸又回去直读 UA 了：勾了电视也会被判成手机"


def test_gateway_forwarded_ip_is_used():
    """挂在飞牛网关后面时 client.host 是 127.0.0.1，真设备只在 XFF 里。"""
    _reset()
    cli = clientmod.resolve(_Req(TV_UA, "127.0.0.1", "192.168.10.106"))
    assert cli.kind == clientmod.TV
    # 同一台设备，播放器网络栈的 UA 认不出，但仍按 XFF 记住的 TV 算
    assert clientmod.resolve(
        _Req(PLAYER_UA, "127.0.0.1", "192.168.10.106")).kind == clientmod.TV
    # 另一个 IP 不受影响
    assert clientmod.resolve(
        _Req(PLAYER_UA, "127.0.0.1", "192.168.10.50")).kind == clientmod.ANDROID
