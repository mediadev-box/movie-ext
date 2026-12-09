# -*- coding: utf-8 -*-
"""跨集分片指纹去重（adfilter 第 4 层）单元测试。

场景：同一部剧的多集由同一批采集产出，片头插播同一支广告（分片地址固定），
正片分片地址每集不同。前两集只登记，第 3 集起认定并剥除。
"""
from __future__ import annotations

import importlib

import pytest


def _mk(ep: int, ad_url: str | None = None, n: int = 20) -> str:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:6"]
    urls = []
    if ad_url:
        urls.append(ad_url)
    urls += [f"https://cdn.example.com/vod/drama/ep{ep:02d}/s{i:04d}.ts"
             for i in range(1, n)]
    for u in urls:
        lines.append("#EXTINF:5.0,")
        lines.append(u)
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def _url(ep: int) -> str:
    return f"https://cdn.example.com/vod/drama/ep{ep:02d}/index.m3u8"


@pytest.fixture()
def adf(tmp_path, monkeypatch):
    import adfilter
    importlib.reload(adfilter)
    monkeypatch.setattr(adfilter, "_STATE_DIR", tmp_path)
    monkeypatch.setattr(adfilter, "_CROSS_FILE", tmp_path / "ad_cross_fp.json")
    adfilter._cross = {}
    adfilter._cross_loaded = True
    return adfilter


def test_cross_learns_after_three_episodes(adf):
    ad = "https://media.example.com/v/clip-a1.ts"
    assert adf.filter_hls(_mk(1, ad), _url(1))[1] == 0   # 只登记
    assert adf.filter_hls(_mk(2, ad), _url(2))[1] == 0
    text3, n3 = adf.filter_hls(_mk(3, ad), _url(3))
    assert n3 == 1                                        # 第 3 集当场删
    assert ad not in text3
    assert adf.filter_hls(_mk(4, ad), _url(4))[1] == 1     # 之后直接命中


def test_normal_segments_never_dropped(adf):
    for ep in range(1, 6):
        assert adf.filter_hls(_mk(ep), _url(ep))[1] == 0


def test_relative_paths_ignored(adf):
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for i in range(20):
        lines += ["#EXTINF:5.0,", f"{i:04d}.ts"]
    text = "\n".join(lines) + "\n"
    for ep in range(1, 5):
        assert adf.filter_hls(text, _url(ep))[1] == 0


def test_shared_paths_disable_series(adf):
    """分片地址不含集区分（每集一样）→ 判据失效，停用该剧。"""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for i in range(20):
        lines += ["#EXTINF:5.0,", f"https://cdn.example.com/vod/drama/{i:04d}.ts"]
    text = "\n".join(lines) + "\n"
    for ep in range(1, 5):
        assert adf.filter_hls(text, _url(ep))[1] == 0
    assert adf._cross[adf._series_key(_url(1))].get("disabled") is True


def test_tail_position_also_learned(adf):
    """片尾广告同样能学会（tail 区）。"""
    ad = "https://ads.example.com/outro/clip.ts"

    def mk_tail(ep):
        lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
        for i in range(1, 20):
            lines += ["#EXTINF:5.0,",
                      f"https://cdn.example.com/vod/drama/ep{ep:02d}/s{i:04d}.ts"]
        lines += ["#EXTINF:5.0,", ad, "#EXT-X-ENDLIST"]
        return "\n".join(lines) + "\n"

    mk = mk_tail
    assert adf.filter_hls(mk(1), _url(1))[1] == 0
    assert adf.filter_hls(mk(2), _url(2))[1] == 0
    text3, n3 = adf.filter_hls(mk(3), _url(3))
    assert n3 == 1 and ad not in text3


def test_stats_and_reset(adf):
    ad = "https://media.example.com/v/clip-a1.ts"
    for ep in (1, 2, 3):
        adf.filter_hls(_mk(ep, ad), _url(ep))
    st = adf.cross_stats()
    assert st["series"] >= 1 and st["ads"] >= 1
    adf.reset_cross_library()
    st2 = adf.cross_stats()
    assert st2["series"] == 0 and st2["ads"] == 0
