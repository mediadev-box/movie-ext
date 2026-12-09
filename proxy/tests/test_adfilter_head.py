"""片头贴片广告：无 DISCONTINUITY 时的切片节奏检测。

采集站把「本片由 xxx 赞助发布」直接拼在正片前，整份清单没有 DISCONTINUITY、
没有 SCTE35、CDN 也不切，前几层全部失效；只能靠"正片等长切片、广告短切片"
这个节奏差识别。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import adfilter


def _playlist(head_dur: float, head_n: int, body_dur: float, body_n: int,
              discontinuity: bool = False) -> str:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:10"]
    for i in range(head_n):
        lines += [f"#EXTINF:{head_dur},", f"https://cdn.test/head/{i}.ts"]
    if discontinuity:
        lines.append("#EXT-X-DISCONTINUITY")
    for i in range(body_n):
        lines += [f"#EXTINF:{body_dur},", f"https://cdn.test/vod/{i}.ts"]
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines)


def test_head_ads_dropped_without_discontinuity():
    text = _playlist(2.0, 5, 6.0, 40)
    out, removed = adfilter._detect_head_ads(text)
    assert removed == 5
    assert "head/0.ts" not in out and "head/4.ts" not in out
    assert "vod/0.ts" in out and "vod/39.ts" in out


def test_uniform_playlist_untouched():
    text = _playlist(6.0, 45, 6.0, 1)
    out, removed = adfilter._detect_head_ads(text)
    assert removed == 0 and out == text


def test_short_head_below_threshold_untouched():
    # 2 段 × 3s = 6s，低于 8 秒下限（可能只是正片开头的短镜头）
    text = _playlist(3.0, 2, 6.0, 40)
    out, removed = adfilter._detect_head_ads(text)
    assert removed == 0 and out == text


def test_discontinuity_playlist_left_to_block_detector():
    text = _playlist(2.0, 5, 6.0, 40, discontinuity=True)
    out, removed = adfilter._detect_head_ads(text)
    assert removed == 0 and out == text


def test_ratio_guard_keeps_long_head():
    # 片头 6 段 × 2s = 12s，但总段数只有 30，占比 20% > 15%：不动
    text = _playlist(2.0, 6, 6.0, 24)
    out, removed = adfilter._detect_head_ads(text)
    assert removed == 0 and out == text


def test_head_skip_seconds_drops_prefix(monkeypatch):
    # 手动闸门：全等长切片（自动层看不出广告）也能按用户量的秒数跳掉
    text = _playlist(6.0, 20, 6.0, 0)
    monkeypatch.setattr(adfilter, "enabled", lambda: True)
    monkeypatch.setattr(adfilter, "head_skip_seconds", lambda: 10.0)
    out, removed = adfilter.filter_hls(text)
    assert removed == 2
    assert "head/0.ts" not in out and "head/1.ts" not in out
    assert "head/2.ts" in out


def test_head_skip_zero_keeps_everything(monkeypatch):
    text = _playlist(6.0, 20, 6.0, 0)
    monkeypatch.setattr(adfilter, "enabled", lambda: True)
    monkeypatch.setattr(adfilter, "head_skip_seconds", lambda: 0.0)
    out, removed = adfilter.filter_hls(text)
    assert removed == 0 and out == text


def test_head_skip_clamped_to_range(monkeypatch):
    class _Cfg:
        class config:
            @staticmethod
            def get():
                return {"ad_filter_head_skip": 9999}

    monkeypatch.setattr(adfilter, "_cfg", _Cfg)
    assert adfilter.head_skip_seconds() == 300.0

    class _Bad:
        class config:
            @staticmethod
            def get():
                return {"ad_filter_head_skip": "abc"}

    monkeypatch.setattr(adfilter, "_cfg", _Bad)
    assert adfilter.head_skip_seconds() == 0.0
