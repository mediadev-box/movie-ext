"""内嵌 Node 运行时与内核落盘布局的回归用例。

hongguo-web 发行包把运行时放在 ``<kernel>/node/bin/node``（Linux）或
``<kernel>/node/node.exe``（Windows），早期约定放在插件根 ``kernel/node/``。
这里锁定解析优先级：用户显式配置 > 内嵌包 > 旧布局 > 系统 PATH 裸名。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import hongguo as hg


def _settings(kernel_dir: Path, node_bin: str = "") -> hg.HgSettings:
    raw = {"hongguo_kernel_dir": str(kernel_dir)}
    if node_bin:
        raw["hongguo_node_bin"] = node_bin
    return hg.load_settings(raw)


def _fake_node(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"#!fake")
    return path


@pytest.fixture(autouse=True)
def _isolate_node_probe(monkeypatch):
    """隔离外部运行时，专测「显式/内嵌/PATH 兜底」这段解析逻辑。

    线上 _resolve_node_bin 会先探测应用中心 nodejs 与 PATH，并实测候选能否
    执行（node -v）；测试机若自带 node 会把结果顶掉，这里统一屏蔽，
    只用 tmp_path 里的假文件验证优先级。
    """
    monkeypatch.setattr(hg, "_external_node_candidates", lambda: [])
    monkeypatch.setattr(hg, "_node_runnable", lambda _p: True)
    monkeypatch.setattr(hg.shutil, "which", lambda _name: None)


def test_external_node_wins_over_legacy_embedded(tmp_path, monkeypatch):
    """当前优先级：外部运行时（应用中心/私有）优先于旧内嵌目录。"""
    kernel_dir = tmp_path / "kernel" / "hongguo"
    _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    external = _fake_node(tmp_path / "appcenter" / "nodejs" / hg._NODE_EXE)
    monkeypatch.setattr(hg, "_external_node_candidates", lambda: [external])
    assert hg.kernel_paths(_settings(kernel_dir))["node_bin"] == str(external)


def test_embedded_node_used_when_pack_dir_present(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    embedded = _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    assert hg.kernel_paths(_settings(kernel_dir))["node_bin"] == str(embedded)


def test_explicit_node_bin_wins_over_embedded(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    custom = _fake_node(tmp_path / "custom" / hg._NODE_EXE)
    paths = hg.kernel_paths(_settings(kernel_dir, str(custom)))
    assert paths["node_bin"] == str(custom)


def test_missing_explicit_node_bin_falls_back_to_embedded(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    embedded = _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    gone = str(tmp_path / "gone" / hg._NODE_EXE)
    assert hg.kernel_paths(_settings(kernel_dir, gone))["node_bin"] == str(embedded)


def test_missing_explicit_node_bin_kept_when_nothing_else(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    missing = str(tmp_path / "gone" / hg._NODE_EXE)
    # 没有任何可用解释器时保留用户配置，让 supervise 日志能直接指出错配路径
    assert hg.kernel_paths(_settings(kernel_dir, missing))["node_bin"] == missing


def test_bare_node_name_when_no_runtime_available(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    assert hg.kernel_paths(_settings(kernel_dir))["node_bin"] == hg._NODE_EXE


def test_settings_node_bin_defaults_to_empty():
    # 未显式配置时不应伪造插件根下的运行时路径，解析交给 kernel_paths
    assert hg.load_settings({"hongguo_node_bin": ""}).node_bin == ""


def test_kernel_main_js_and_config_live_under_pack_dir(tmp_path):
    kernel_dir = tmp_path / "kernel" / "hongguo"
    _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    paths = hg.kernel_paths(_settings(kernel_dir))
    assert Path(paths["main_js"]) == kernel_dir / "server" / "src" / "main.js"
    assert Path(paths["config_json"]) == (
        kernel_dir / "server" / "config" / "config.json")
    assert Path(paths["stream_cache"]).name == "stream-cache"


def test_kernel_env_keeps_caller_path_untouched(tmp_path):
    # 内核以绝对路径拉起、自身不 spawn 裸名 node，故不得改写调用方 PATH
    kernel_dir = tmp_path / "kernel" / "hongguo"
    _fake_node(kernel_dir / "node" / "bin" / hg._NODE_EXE)
    env = hg.kernel_env({"PATH": "/usr/bin:/bin"}, _settings(kernel_dir))
    assert env["PATH"] == "/usr/bin:/bin"
