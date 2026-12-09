"""整集拷贝不许和正在播的那一路抢盘。

真实故障：108 是「拷完再播」（起播慢几秒、播起来顺）。109 起改成「边发边在
后台拷」，110 又把当前集也交给后台拷。拷贝要读一整集、写一整集，和正在转发
的那一路抢同一块盘 —— 起播那几秒最容易顿，电视看得出，手机看不出。

规则只有一条，三端一样：播着就不整理，空闲了再整理。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as appmod  # noqa: E402

PROXY = Path(__file__).resolve().parents[1]


def _clean(text: str) -> str:
    return re.sub(r"#[^\n]*", "", text)


def test_direct_busy_window():
    old = appmod._HG_DIRECT_LAST
    try:
        appmod._HG_DIRECT_LAST = time.monotonic()
        assert appmod._hg_direct_busy() is True
        appmod._HG_DIRECT_LAST = time.monotonic() - 600
        assert appmod._hg_direct_busy() is False
    finally:
        appmod._HG_DIRECT_LAST = old


def test_tidy_waits_for_playback_to_stop():
    src = (PROXY / "app.py").read_text(encoding="utf-8")
    m = re.search(r"^def _hg_bg_tidy\(", src, re.M)
    body = _clean(src[m.end():m.end() + 2000])
    assert "while _hg_direct_busy()" in body, \
        "整集拷贝又和播放并行跑了（108 顺、109 顿的根因）"
    assert body.index("while _hg_direct_busy()") < body.index("ensure_faststart"), \
        "等待必须放在拉起拷贝之前"


def test_direct_play_marks_busy():
    src = (PROXY / "app.py").read_text(encoding="utf-8")
    i = src.index("async def hongguo_media(")
    j = src.index("async def ", i + 10)
    body = _clean(src[i:j])
    assert "_hg_mark_direct_play()" in body, \
        "直连这条路没登记「在播」，后台拷贝就不知道要等"


def test_play_page_prepares_the_file_before_play():
    """播放页那几秒空档就要开始备文件：等点播放时命中文件，才是 108 的顺。"""
    src = (PROXY / "app.py").read_text(encoding="utf-8")
    i = src.index("async def _hg_play_info(")
    j = src.index("async def ", i + 10)
    body = _clean(src[i:j])
    assert "_hg_bg_tidy" in body, \
        "直连又变成「点播放才开始拉」，起播那几秒必然顿"
    # 直连这一支必须真的判过「不转码」，别把转码的端也塞进整理
    assert "_hg_want_transcode(request, _relay)" in body
