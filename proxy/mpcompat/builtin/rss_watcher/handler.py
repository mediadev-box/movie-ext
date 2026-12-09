"""rss_watcher 插件运行时：批量拉取 RSS 并归一化成种子条目。

契约（见 mpcompat/plugins_runtime.py）：

    handle(action_id, params, config, ctx) -> dict

复用宿主 mpcompat.net 的抓取能力与 mpcompat.rss 的解析能力，
不引入第三方 RSS 依赖。config.feeds 为每行一个地址的字符串。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
from typing import Any, Dict, List

ACTION_FETCH = "fetch_feeds"
DEFAULT_LIMIT = 30


def _run_awaitable(value):
    if not inspect.isawaitable(value):
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, value).result()


def _feed_list(params: Dict[str, Any], config: Dict[str, Any]) -> List[str]:
    raw = params.get("feed")
    feeds: List[str] = []
    if isinstance(raw, str) and raw.strip():
        feeds = [line.strip() for line in raw.splitlines() if line.strip()]
    elif isinstance(raw, (list, tuple)):
        feeds = [str(x).strip() for x in raw if str(x).strip()]
    if not feeds:
        blob = config.get("feeds") or ""
        if isinstance(blob, (list, tuple)):
            feeds = [str(x).strip() for x in blob if str(x).strip()]
        else:
            feeds = [line.strip() for line in str(blob).splitlines() if line.strip()]
    return feeds


def _limit_of(params: Dict[str, Any], config: Dict[str, Any]) -> int:
    raw = params.get("limit", config.get("limit", DEFAULT_LIMIT))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(1, min(value, 200))


def _modules():
    """handler 以文件路径独立加载，无包上下文，只能走绝对导入。"""
    from mpcompat import net, rss  # type: ignore
    return net, rss


def handle(action_id: str, params: Dict[str, Any], config: Dict[str, Any],
           ctx: Dict[str, Any]) -> Dict[str, Any]:
    if action_id != ACTION_FETCH:
        raise ValueError(f"rss_watcher 未实现的动作：{action_id}")
    feeds = _feed_list(params, config)
    if not feeds:
        raise ValueError("未配置任何 RSS 地址：请先在插件配置中填写 feeds")
    net, rss = _modules()
    limit = _limit_of(params, config)
    items: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for feed in feeds:
        try:
            text = _run_awaitable(net.fetch_text(feed))
            parsed = rss.parse(text) or {}
            if isinstance(parsed, dict):
                batch = parsed.get("items") or []
            else:
                batch = parsed
            items.extend(list(batch))
        except Exception as exc:  # noqa: BLE001
            errors.append({"feed": feed, "error": f"{type(exc).__name__}: {exc}"})
    return {
        "feeds": len(feeds),
        "total": len(items),
        "returned": len(items[:limit]),
        "items": items[:limit],
        "errors": errors,
    }
