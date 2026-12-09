"""插件 Python 运行时（P1）：动作执行与页面宿主。

方案 B 的插件是 movie-ext 自建插件，契约刻意做小、做稳：

    state/mp_plugins/<id>/   或   proxy/mpcompat/builtin/<id>/
        plugin.json          清单（id / name / form / actions / has_page）
        handler.py           可选：Python 侧能力
            def handle(action_id, params, config, ctx) -> dict     动作
            def get_page(config) -> str                           插件页面 HTML

红线：

* 只有 ``handler.py`` 会被加载，且仅在启用的插件上加载；
* 插件 import 失败 / 抛异常 / 超时都不允许影响宿主：一律翻译成动作失败信息；
* 不在插件里注入任何主程序全局状态，只传 ``config``（用户保存的插件配置）与
  只读 ``ctx``（工作流上下文快照）。
"""

from __future__ import annotations

import importlib.util
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import registry

HANDLER_NAME = "handler.py"
_LOAD_TTL = 5.0
_CACHE: Dict[str, Tuple[float, Any]] = {}
_LOCK = threading.RLock()


class PluginError(RuntimeError):
    """插件加载或执行失败。"""


def _module_path(plugin_id: str) -> Optional[Path]:
    rec = registry.get_plugin(plugin_id)
    if not rec:
        return None
    hp = rec.directory / HANDLER_NAME
    return hp if hp.is_file() else None


def load_handler(plugin_id: str):
    """加载插件 handler 模块（带 5 秒缓存，文件改动后自动失效）。"""
    rec = registry.get_plugin(plugin_id)
    if not rec:
        raise PluginError(f"插件不存在：{plugin_id}")
    if not rec.enabled:
        raise PluginError(f"插件未启用：{plugin_id}")
    hp = _module_path(plugin_id)
    if hp is None:
        raise PluginError(f"插件 {plugin_id} 未提供 {HANDLER_NAME}")
    try:
        mtime = hp.stat().st_mtime
    except OSError as exc:
        raise PluginError(f"插件文件不可读：{exc}") from exc
    with _LOCK:
        cached = _CACHE.get(plugin_id)
        if cached and abs(cached[0] - mtime) < 1e-6 and (time.time() - mtime) < _LOAD_TTL:
            return cached[1]
        mod_name = f"mpcompat_plugin_{plugin_id}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, hp)
            if spec is None or spec.loader is None:
                raise PluginError("无法构造插件模块")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except PluginError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PluginError(f"插件加载失败：{type(exc).__name__}: {exc}") from exc
        _CACHE[plugin_id] = (mtime, mod)
        return mod


def run_action(plugin_id: str, action_id: str, params: Dict[str, Any],
               ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """执行插件动作，返回插件输出（dict）。"""
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise PluginError(f"插件不存在：{plugin_id}")
    mod = load_handler(plugin_id)
    fn = getattr(mod, "handle", None)
    if not callable(fn):
        raise PluginError(f"插件 {plugin_id} 的 {HANDLER_NAME} 未实现 handle()")
    cfg = dict(rec.config or {})
    safe_ctx = {k: v for k, v in (ctx or {}).items()
                if isinstance(k, str) and k not in ("lock",)}
    started = time.time()
    try:
        out = fn(str(action_id or ""), dict(params or {}), cfg, safe_ctx)
    except Exception as exc:  # noqa: BLE001
        raise PluginError(f"插件动作执行失败：{type(exc).__name__}: {exc}") from exc
    if not isinstance(out, dict):
        out = {"value": out}
    out.setdefault("plugin_id", plugin_id)
    out.setdefault("action_id", action_id)
    out.setdefault("elapsed_ms", int((time.time() - started) * 1000))
    return out


def get_page(plugin_id: str) -> Optional[str]:
    """插件页面 HTML；插件没有页面或未实现返回 None。"""
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise PluginError(f"插件不存在：{plugin_id}")
    if not rec.manifest.get("has_page"):
        return None
    static_index = rec.directory / "page" / "index.html"
    if static_index.is_file():
        try:
            return static_index.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise PluginError(f"页面读取失败：{exc}") from exc
    mod = load_handler(plugin_id)
    fn = getattr(mod, "get_page", None)
    if not callable(fn):
        return None
    try:
        html = fn(dict(rec.config or {}))
    except Exception as exc:  # noqa: BLE001
        raise PluginError(f"插件页面渲染失败：{type(exc).__name__}: {exc}") from exc
    return html if isinstance(html, str) else None


def invalidate(plugin_id: str = "") -> None:
    with _LOCK:
        if plugin_id:
            _CACHE.pop(plugin_id, None)
        else:
            _CACHE.clear()
