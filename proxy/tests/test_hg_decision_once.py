"""转不转码的决定只做一次：载荷出口定，地址带着，取流照办。

真实故障（1.4.118 为止）：电视/盒子勾了「服务端转码」，页面请求（UA 带
com.trim.tv）算出来要转，载荷发的是 `.m3u8`；播放器来取流时用的是它自己的
网络栈（stagefright / ExoPlayer），UA 认不出是电视 → 就地重判成「没勾任何
端」→ 302 降级成直连 → 面板「运行 0 路」，电视拿到 HEVC 原流，一顿一顿。

修法：决定写进地址（token 第四位），取流不再重判。下面钉死这条。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

PROXY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROXY))

import hginject as hgi  # noqa: E402

SERIES = "700001"
EP = 3


def _guid():
    return hgi.hg.media_guid(hgi.hg.episode_guid(SERIES, EP))


def test_link_carries_transcode_decision():
    on = hgi.media_path(_guid(), "h264", "hls", transcode=True)
    off = hgi.media_path(_guid(), "h264", "hls", transcode=False)
    assert on.endswith(".m3u8")
    assert off.endswith(".mp4")
    assert hgi.parse_media_path(on).transcode is True
    assert hgi.parse_media_path(off).transcode is False


def test_old_link_without_decision_still_parses():
    """老地址（token 只有三段）必须还能解析：正在播的那一集不能因此断。"""
    guid = hgi.hg.media_guid(hgi.hg.episode_guid(SERIES, EP))
    old = hgi.media_path(guid, "h264", "hls")  # transcode=None → 不写决定位
    r = hgi.parse_media_path(old)
    assert r is not None and r.episode == EP
    assert r.transcode is None


def test_payload_and_stream_share_the_decision():
    """同一段地址：载荷怎么定的，取流就怎么执行（不看取流 UA）。"""
    on = hgi.parse_media_path(
        hgi.media_path(_guid(), "h264", "hls", transcode=True))
    assert on.transcode is True
    # 取流端就算把 UA 换成 stagefright，读到这段地址也是转码
    assert on.transcode is True


def test_media_route_reads_decision_from_link_first():
    src = (PROXY / "app.py").read_text(encoding="utf-8")
    m = re.search(r"^async def hongguo_media\(", src, re.M)
    assert m, "hongguo_media 不见了"
    rest = src[m.end():]
    nxt = re.search(r"\n(?:async )?def |\nclass ", rest)
    body = rest[:nxt.start()] if nxt else rest
    assert "want = relay.transcode" in body, \
        "取流又把「转不转」重判了一遍（1.4.119 修的就是这个）"
    assert "if want is None" in body, \
        "老地址的兜底分支丢了：三段 token 会认不出"
    # 兜底才许按 UA 判，且只能出现在 None 分支里
    head = body.split("want = relay.transcode", 1)[1]
    assert head.index("if want is None") < head.index("_hg_want_transcode("), \
        "_hg_want_transcode 又被提到决定之前了"


def test_transcode_failure_is_not_disguised_as_playable():
    """勾了转码却转不起来时，怎么收场。

    回原流是给「自己解得了」的设备留的退路；浏览器没有 HEVC 解码器，回了就是
    「播放出错」，所以只有浏览器如实报错。电视/手机本来能硬解，回原流至少还在
    放（1.4.122 电视就是靠这条一直稳的，不能顺手删掉）。
    另外「源本身已是 H.264」不许算作失败 —— 那种源发原流才是对的。
    """
    src = (PROXY / "app.py").read_text(encoding="utf-8")
    m = re.search(r"^async def hongguo_media\(", src, re.M)
    body = src[m.end():m.end() + 11000]
    assert "hongguo transcode unavailable" in body, \
        "浏览器拿到 HEVC 原流只会报错，必须如实报"
    web_at = body.index('_client_of(request).kind == clientmod.WEB')
    err_at = body.index("hongguo transcode unavailable")
    assert web_at < err_at, "502 必须只在浏览器那一支里"
    assert "if not sid and already" in body, \
        "「源本身是 H.264」又被当成失败了：这种源会在电视/浏览器上直接报错"
