"""插件注册表。

P0 范围：只做「发现 + 状态 + 清单输出」，不动态 import 插件 Python 代码。
插件形态是自带 ``plugin.json`` 的目录：

    builtin/<plugin_id>/plugin.json      内置插件（随包升级）
    state/mp_plugins/<plugin_id>/plugin.json   用户自建/安装插件（持久）

``plugin.json`` 字段（与 MP Plugin 结构对齐，缺省自动补全）::

    {
      "id": "movie_ext_core",
      "name": "影视扩展核心能力桥",
      "desc": "...",
      "version": "0.1.0",
      "author": "movie-ext",
      "icon": "mdi-puzzle",
      "label": "内置",
      "config_prefix": "movie_ext_core",
      "has_page": false,
      "form": [ {表单字段，形状同 contract.FormField} ]
    }

运行时状态（启用开关、配置值）落在 ``state/mp_plugins.json``，与插件本体分离，
升级插件不丢用户配置。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import paths

MANIFEST_NAME = "plugin.json"

#: 方案 B 的契约版本，出现在每个插件清单里，便于将来做兼容判断
CONTRACT_VERSION = "mpcompat/1"


@dataclass
class PluginRecord:
    plugin_id: str
    manifest: Dict[str, Any]
    directory: Path
    builtin: bool
    enabled: bool = False
    config: Dict[str, Any] = field(default_factory=dict)
    installed_at: float = 0.0

    # -- 对外结构（对齐 MP Plugin 接口）--------------------------------
    def to_public(self) -> Dict[str, Any]:
        m = self.manifest
        return {
            "id": self.plugin_id,
            "plugin_name": m.get("name") or self.plugin_id,
            "plugin_desc": m.get("desc", ""),
            "plugin_icon": m.get("icon", ""),
            "plugin_label": m.get("label", ""),
            "plugin_version": str(m.get("version", "0.0.0")),
            "plugin_author": m.get("author", ""),
            "plugin_config_prefix": m.get("config_prefix") or self.plugin_id,
            "installed": True,
            "state": bool(self.enabled),
            "has_page": bool(m.get("has_page", False)),
            "has_update": False,
            "is_local": True,
            "repo_url": m.get("repo_url", ""),
            "add_time": self.installed_at,
            # movie-ext 扩展字段（前端可选择性展示，不影响 MP 兼容字段）
            "builtin": self.builtin,
            "tier": m.get("tier", "p0"),
            "contract": m.get("contract", CONTRACT_VERSION),
            "runtime_status": "active" if self.enabled else "ready",
        }


# ---------------------------------------------------------------- 状态文件


def _load_state() -> Dict[str, Any]:
    data = paths.read_json(paths.PLUGIN_STATE_FILE, {})
    if not isinstance(data, dict):
        return {}
    plugins = data.get("plugins")
    if not isinstance(plugins, dict):
        data["plugins"] = {}
    return data


def _save_state(state: Dict[str, Any]) -> bool:
    return paths.write_json(paths.PLUGIN_STATE_FILE, state)


# ---------------------------------------------------------------- 发现


def _read_manifest(pdir: Path) -> Optional[Dict[str, Any]]:
    mf = pdir / MANIFEST_NAME
    if not mf.is_file():
        return None
    data = paths.read_json(mf, None)
    return data if isinstance(data, dict) else None


def _scan(root: Path, builtin: bool) -> List[PluginRecord]:
    out: List[PluginRecord] = []
    if not root.is_dir():
        return out
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return out
    for pdir in children:
        if not pdir.is_dir() or pdir.name.startswith((".", "_")):
            continue
        manifest = _read_manifest(pdir)
        if not manifest:
            continue
        pid = str(manifest.get("id") or pdir.name)
        out.append(PluginRecord(
            plugin_id=pid,
            manifest=manifest,
            directory=pdir,
            builtin=builtin,
        ))
    return out


def load_plugins() -> List[PluginRecord]:
    """内置优先；同名时用户目录覆盖内置（便于本地调试内置插件）。"""
    records: Dict[str, PluginRecord] = {}
    for rec in _scan(paths.BUILTIN_PLUGIN_DIR, builtin=True):
        records[rec.plugin_id] = rec
    for rec in _scan(paths.USER_PLUGIN_DIR, builtin=False):
        records[rec.plugin_id] = rec

    state = _load_state()
    saved = state.get("plugins") or {}
    for pid, rec in records.items():
        st = saved.get(pid) or {}
        if not isinstance(st, dict):
            st = {}
        rec.enabled = bool(st.get("enabled", rec.manifest.get("default_enabled", False)))
        cfg = st.get("config")
        rec.config = cfg if isinstance(cfg, dict) else {}
        try:
            rec.installed_at = float(st.get("installed_at") or 0)
        except (TypeError, ValueError):
            rec.installed_at = 0.0
        if not rec.installed_at:
            try:
                rec.installed_at = rec.directory.stat().st_mtime
            except OSError:
                rec.installed_at = time.time()
    return sorted(records.values(), key=lambda r: (not r.builtin, r.plugin_id))


def get_plugin(plugin_id: str) -> Optional[PluginRecord]:
    pid = (plugin_id or "").strip()
    if not pid:
        return None
    for rec in load_plugins():
        if rec.plugin_id == pid:
            return rec
    return None


# ---------------------------------------------------------------- 变更


def set_state(plugin_id: str, enabled: Optional[bool] = None,
              config: Optional[Dict[str, Any]] = None) -> bool:
    state = _load_state()
    plugins = state.setdefault("plugins", {})
    st = plugins.get(plugin_id)
    if not isinstance(st, dict):
        st = {}
    if enabled is not None:
        st["enabled"] = bool(enabled)
    if config is not None:
        st["config"] = dict(config)
    st.setdefault("installed_at", time.time())
    plugins[plugin_id] = st
    return _save_state(state)


def reset_config(plugin_id: str) -> bool:
    """清空插件配置（保留插件本体与启用状态）。"""
    state = _load_state()
    plugins = state.setdefault("plugins", {})
    st = plugins.get(plugin_id)
    if isinstance(st, dict):
        st["config"] = {}
        plugins[plugin_id] = st
        return _save_state(state)
    return True


def forget(plugin_id: str) -> bool:
    state = _load_state()
    plugins = state.setdefault("plugins", {})
    if plugin_id in plugins:
        plugins.pop(plugin_id, None)
        return _save_state(state)
    return True


# ---------------------------------------------------------------- 表单与动作


def get_form(plugin_id: str) -> List[Dict[str, Any]]:
    """配置表单：取 manifest 的 ``form``，缺省为空表单。"""
    rec = get_plugin(plugin_id)
    if not rec:
        return []
    form = rec.manifest.get("form")
    if not isinstance(form, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in form:
        if isinstance(item, dict) and item.get("id"):
            out.append(dict(item))
    return out


def plugin_actions() -> List[Dict[str, Any]]:
    """汇总所有启用插件注册的工作流动作（供画布 invokePlugin 节点选择）。"""
    out: List[Dict[str, Any]] = []
    for rec in load_plugins():
        if not rec.enabled:
            continue
        acts = rec.manifest.get("actions")
        if not isinstance(acts, list):
            continue
        for a in acts:
            if not isinstance(a, dict) or not a.get("action_id"):
                continue
            item = dict(a)
            item["plugin_id"] = rec.plugin_id
            item["plugin_name"] = rec.manifest.get("name", rec.plugin_id)
            out.append(item)
    return out


def statistics() -> Dict[str, int]:
    recs = load_plugins()
    enabled = sum(1 for r in recs if r.enabled)
    return {
        "total": len(recs),
        "enabled": enabled,
        "disabled": len(recs) - enabled,
        "builtin": sum(1 for r in recs if r.builtin),
    }
