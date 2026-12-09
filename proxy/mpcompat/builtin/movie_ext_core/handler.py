"""movie_ext_core 插件运行时：把 movie-ext 在线检索能力暴露给工作流。

契约（见 mpcompat/plugins_runtime.py）：

    handle(action_id, params, config, ctx) -> dict

实现原则：只调用宿主已有的 providers.search_all，不改变检索策略与并发行为；
失败一律抛普通异常，由运行时翻译成动作失败信息。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from dataclasses import asdict, is_dataclass
from typing import Any, Dict, List

ACTION_SEARCH = "search_online"


def _run_coroutine(coro):
    """当前线程已有事件循环时切到独立线程执行，避免重复 run。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    def _go():
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_go).result()


def _as_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if is_dataclass(obj):
        return asdict(obj)
    data: Dict[str, Any] = {}
    for key in ("source_name", "source", "title", "name", "type", "year",
                "note", "vod_id", "url", "pic", "remarks"):
        if hasattr(obj, key):
            data[key] = getattr(obj, key)
    return data


def _normalize(obj: Any) -> Dict[str, Any]:
    """把 OnlineTitle / dict 统一成插件结果行，补齐 source_name 与线路名。

    只保留展示与筛选需要的字段，剔除逐集明细，避免结果体过大。
    """
    data = dict(_as_dict(obj))
    lines = data.pop("sources", None) or {}
    if isinstance(lines, dict):
        data["lines"] = list(lines.keys())
    src = str(data.get("provider") or data.get("source_name")
              or data.get("source") or "")
    if src:
        data["source_name"] = src
        data["source"] = src
    if not data.get("name"):
        data["name"] = data.get("title", "")
    if not data.get("note"):
        data["note"] = data.get("remarks", "")
    return data


def _import_search_all():
    try:
        from providers import search_all  # type: ignore
        return search_all
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"宿主检索模块不可用：{type(exc).__name__}: {exc}") from exc


def _limit_of(params: Dict[str, Any], config: Dict[str, Any]) -> int:
    raw = params.get("limit", config.get("default_limit", 20))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 20
    return max(1, min(value, 100))


def handle(action_id: str, params: Dict[str, Any], config: Dict[str, Any],
           ctx: Dict[str, Any]) -> Dict[str, Any]:
    if action_id != ACTION_SEARCH:
        raise ValueError(f"movie_ext_core 未实现的动作：{action_id}")
    keyword = str(params.get("keyword") or "").strip()
    if not keyword:
        raise ValueError("缺少必填参数：keyword")
    search_all = _import_search_all()
    titles = _run_coroutine(search_all(keyword))
    rows: List[Dict[str, Any]] = [_normalize(t) for t in (titles or [])]
    limit = _limit_of(params, config)
    return {
        "keyword": keyword,
        "total": len(rows),
        "returned": len(rows[:limit]),
        "items": rows[:limit],
    }
