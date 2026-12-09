"""转码配置读链路：hgtrans 必须读到真实配置，而不是硬编码默认值。

历史 bug：hgtrans._cfg() 写成 config.get()（模块上没有 get），AttributeError
被 except 吞掉返回 {}，于是管理台勾的端、改的高度/码率/容量全都读不到，
表现就是「手机怎么点都勾不上、保存后又被打回 tv + 720/1800/1024」。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
import hgtrans


def _patch_cfg(monkeypatch, **kv):
    base = dict(config.config.get())
    base.update(kv)
    monkeypatch.setattr(config.config, "get", lambda: dict(base))


def test_cfg_reads_real_config(monkeypatch):
    _patch_cfg(monkeypatch, hongguo_transcode_clients=["tv", "web", "mobile"],
               hongguo_transcode_height=1080,
               hongguo_transcode_bitrate=2600,
               hongguo_transcode_cache_mb=2048)
    assert hgtrans._cfg().get("hongguo_transcode_height") == 1080
    assert hgtrans.target_groups() == {"tv", "web", "mobile"}
    assert hgtrans.out_height() == 1080
    assert hgtrans.out_bitrate() == 2600
    assert hgtrans.cache_limit_mb() == 2048


def test_stats_reflects_saved_groups(monkeypatch):
    _patch_cfg(monkeypatch, hongguo_transcode_clients=["mobile"])
    st = hgtrans.stats()
    assert st["groups"] == ["mobile"]


def test_clients_accept_comma_string(monkeypatch):
    _patch_cfg(monkeypatch, hongguo_transcode_clients="tv, web，mobile")
    assert hgtrans.target_groups() == {"tv", "web", "mobile"}


def test_unknown_clients_mean_nothing_checked(monkeypatch):
    """填了不认识的组名＝没有效勾选＝全部直连，不能偷偷兜成「至少转电视」。"""
    _patch_cfg(monkeypatch, hongguo_transcode_clients=["nonsense"])
    assert hgtrans.target_groups() == set()
