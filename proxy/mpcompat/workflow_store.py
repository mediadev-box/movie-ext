"""工作流存储与最小执行引擎（P0）。

数据形状对齐 MoviePilot ``Workflow``：

* ``actions``：节点数组，每个节点至少含 ``id`` / ``name`` / ``type`` / ``params``
* ``flows``：连线数组，``{source, target}``
* ``state``：``S`` 待启动 / ``R`` 运行中 / ``F`` 失败 / ``P`` 暂停 / ``W`` 等待

P0 只实装不依赖下载器/媒体库的动作：``fetchMedias`` / ``fetchRss`` /
``filterMedias`` / ``filterTorrents`` / ``sendMessage`` / ``note``。
其余动作在运行到该节点时记为失败并给出明确原因，绝不静默跳过。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from . import actions as action_catalog
from . import paths

STATE_PENDING = "S"
STATE_RUNNING = "R"
STATE_FAILED = "F"
STATE_PAUSED = "P"
STATE_WAITING = "W"


# ---------------------------------------------------------------- 存取


def _load() -> Dict[str, Any]:
    data = paths.read_json(paths.WORKFLOW_STATE_FILE, {})
    if not isinstance(data, dict):
        return {"workflows": {}}
    if not isinstance(data.get("workflows"), dict):
        data["workflows"] = {}
    return data


def _save(data: Dict[str, Any]) -> bool:
    return paths.write_json(paths.WORKFLOW_STATE_FILE, data)


def list_workflows() -> List[Dict[str, Any]]:
    data = _load()
    rows = list(data["workflows"].values())
    rows.sort(key=lambda w: str(w.get("add_time") or ""), reverse=True)
    return rows


def get_workflow(wid: str) -> Optional[Dict[str, Any]]:
    return _load()["workflows"].get(str(wid or "").strip())


def _normalize_actions(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            raw = []
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for i, node in enumerate(raw):
        if not isinstance(node, dict):
            continue
        item = dict(node)
        item.setdefault("id", f"node_{i}")
        item.setdefault("name", item.get("type") or f"节点 {i}")
        out.append(item)
    return out


def save_workflow(payload: Dict[str, Any], wid: Optional[str] = None) -> Dict[str, Any]:
    """新增或更新工作流，返回落库后的完整对象。"""
    data = _load()
    wf_id = str(wid or payload.get("id") or "").strip() or uuid.uuid4().hex[:12]
    old = data["workflows"].get(wf_id) or {}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    rec = dict(old)
    rec.update({
        "id": wf_id,
        "name": payload.get("name") or old.get("name") or f"工作流 {wf_id}",
        "description": payload.get("description", old.get("description", "")),
        "timer": payload.get("timer", old.get("timer", "")),
        "trigger_type": payload.get("trigger_type", old.get("trigger_type", "manual")),
        "event_type": payload.get("event_type", old.get("event_type", "")),
        "actions": _normalize_actions(payload.get("actions", old.get("actions", []))),
        "flows": payload.get("flows", old.get("flows", [])),
        "execution_config": payload.get("execution_config",
                                        old.get("execution_config", {})),
        "add_time": old.get("add_time") or now,
        "state": old.get("state", STATE_PENDING),
        "current_action": old.get("current_action", ""),
        "result": old.get("result", ""),
        "run_count": int(old.get("run_count") or 0),
        "last_time": old.get("last_time", ""),
        "execution_state": old.get("execution_state", {"nodes": {}, "runtime": {}}),
    })
    data["workflows"][wf_id] = rec
    if not _save(data):
        raise RuntimeError("工作流状态写入失败")
    return rec


def delete_workflow(wid: str) -> bool:
    data = _load()
    if wid in data["workflows"]:
        data["workflows"].pop(wid, None)
        return _save(data)
    return False


def update_fields(wid: str, **fields: Any) -> Optional[Dict[str, Any]]:
    data = _load()
    rec = data["workflows"].get(wid)
    if rec is None:
        return None
    rec.update(fields)
    if _save(data):
        return rec
    return None


# ---------------------------------------------------------------- 执行


def _node_error(node: Dict[str, Any]) -> str:
    ntype = str(node.get("type") or node.get("action") or "")
    spec = action_catalog.get_action(ntype)
    if not spec:
        return f"未知动作类型：{ntype}"
    return f"动作「{spec.get('name', ntype)}」执行失败"


def _params(node: Dict[str, Any]) -> Dict[str, Any]:
    p = node.get("params")
    return dict(p) if isinstance(p, dict) else {}


def _items(ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = ctx.get("items")
    if not isinstance(items, list):
        items = []
        ctx["items"] = items
    return items


def _to_bytes(value: Any, default: int = 0) -> int:
    """``2`` / ``"2GB"`` / ``"2 GB"`` → 字节；空值返回 default。"""
    if value in (None, ""):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().upper().replace(" ", "")
    mul = 1
    for unit, factor in (("TB", 1024 ** 4), ("GB", 1024 ** 3),
                         ("MB", 1024 ** 2), ("KB", 1024)):
        if text.endswith(unit):
            mul = factor
            text = text[: -len(unit)]
            break
    try:
        return int(float(text) * mul)
    except (TypeError, ValueError):
        return default


async def _exec_fetch_medias(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """复用 movie-ext 既有在线资源检索（只读调用，不影响播放链路）。"""
    params = _params(node)
    keyword = str(params.get("keyword") or ctx.get("keyword") or "").strip()
    if not keyword:
        raise ValueError("缺少关键字")
    limit = int(params.get("limit") or 20)
    try:
        import providers as providers_mod  # 延迟导入：兼容层不参与启动期依赖
        titles = await providers_mod.search_all(keyword)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"调用在线资源检索失败：{exc}") from exc
    titles = list(titles or [])[:limit]
    items = []
    for t in titles:
        items.append({
            "title": getattr(t, "title", ""),
            "year": getattr(t, "year", ""),
            "type": getattr(t, "type", ""),
            "source": getattr(t, "source_id", ""),
            "guid": getattr(t, "guid", ""),
        })
    ctx["items"] = items
    ctx["keyword"] = keyword
    return {"keyword": keyword, "count": len(items), "items": items}


async def _exec_fetch_rss(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """真实拉取并解析 RSS/Atom（不依赖 MoviePilot 站点配置）。"""
    from . import net, rss as rss_mod

    params = _params(node)
    url = str(params.get("url") or params.get("rss")
              or ctx.get("rss_url") or "").strip()
    if not url:
        raise ValueError("缺少 RSS 地址（参数 url）")
    proxy = params.get("proxy")
    raw = await asyncio.to_thread(net.fetch_text, url,
                                 proxy=(str(proxy) if proxy else None))
    parsed = rss_mod.parse(raw)
    items = list(parsed.get("items") or [])
    keyword = str(params.get("keyword") or "").strip().lower()
    if keyword:
        items = [i for i in items if keyword in str(i.get("title", "")).lower()]
    limit = max(1, min(500, int(params.get("limit") or 100)))
    items = items[:limit]
    for it in items:
        it["rss"] = url
    ctx["items"] = items
    ctx["rss_url"] = url
    ctx["feed_title"] = parsed.get("feed_title", "")
    return {"url": url, "feed_title": parsed.get("feed_title", ""),
            "count": len(items), "items": items}


async def _exec_fetch_torrents(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """按站点 RSS + 关键字取种子（可复用上游 fetchRss 的条目集合）。"""
    params = _params(node)
    keyword = str(params.get("keyword") or ctx.get("keyword") or "").strip()
    if not keyword:
        raise ValueError("缺少关键字")
    url = str(params.get("site") or params.get("url") or ctx.get("rss_url") or "").strip()
    pool = _items(ctx)
    if url:
        upstream = await _exec_fetch_rss({"params": {"url": url, "limit": params.get("limit")}}, ctx)
        pool = upstream["items"]
    elif not pool:
        raise ValueError("缺少站点 RSS 地址（参数 site/url），且上游无候选")
    kw = keyword.lower()
    page = max(1, int(params.get("page") or 1))
    matched = [i for i in pool if kw in str(i.get("title", "")).lower()]
    per_page = max(1, min(200, int(params.get("limit") or 50)))
    start = (page - 1) * per_page
    items = matched[start:start + per_page]
    ctx["items"] = items
    return {"keyword": keyword, "page": page, "matched": len(matched),
            "count": len(items), "items": items}


async def _exec_fetch_downloads(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    from . import storage

    params = _params(node)
    states = params.get("states")
    if isinstance(states, str):
        states = [s.strip() for s in states.split(",") if s.strip()]
    tasks = storage.list_downloads(states)
    ctx["downloads"] = tasks
    ctx["items"] = [{"path": t.get("path", ""), "title": t.get("title", ""),
                     "state": t.get("state", ""), "size": t.get("size", 0)}
                    for t in tasks if t.get("exists")]
    return {"count": len(tasks), "items": tasks}


async def _exec_add_download(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """直链下载到目标目录并登记任务；磁力链接无内置 BT 下载器，明确失败。"""
    from . import net, storage

    params = _params(node)
    url = str(params.get("url") or "").strip()
    if not url:
        for it in _items(ctx):
            cand = str(it.get("magnet") or it.get("enclosure") or it.get("link") or "").strip()
            if cand.startswith(("http://", "https://")):
                url = cand
                break
    if not url:
        raise ValueError("缺少下载地址（参数 url），且上游无可下载链接")
    if url.startswith("magnet:"):
        raise ValueError("磁力链接需要 BT 下载器，movie-ext 未内置（请改用直链或外部下载器）")
    save_path = str(params.get("save_path") or params.get("dir") or "").strip()
    base = storage.download_dir()
    if save_path:
        from pathlib import Path

        base = storage.check_writable_target(save_path)
    filename = str(params.get("filename") or "").strip()
    if not filename:
        tail = urlsplit(url).path.rsplit("/", 1)[-1]
        filename = storage.safe_filename(tail or "download.bin")
    from pathlib import Path

    target = Path(base) / storage.safe_filename(filename)
    rec = storage.register_download(url, target, state="running")
    try:
        out = await asyncio.to_thread(net.download_to, url, target,
                                      proxy=(str(params.get("proxy")) if params.get("proxy") else None))
    except Exception as exc:  # noqa: BLE001
        storage.update_download(rec["id"], state="failed", error=str(exc)[:300],
                                finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        raise RuntimeError(f"下载失败：{exc}") from exc
    storage.update_download(rec["id"], state="success", size=out["bytes"],
                            finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    ctx.setdefault("items", []).append({"path": out["path"], "title": target.name,
                                        "size": out["bytes"], "state": "success"})
    return {"task_id": rec["id"], "path": out["path"], "bytes": out["bytes"]}


async def _exec_add_subscribe(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """把 RSS 源登记进 movie-ext 订阅表（复用既有无界面订阅模块）。"""
    try:
        import subscriptions as subs_mod  # 顶层模块，延迟导入
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"订阅模块不可用：{exc}") from exc

    params = _params(node)
    url = str(params.get("url") or params.get("rss") or ctx.get("rss_url") or "").strip()
    if not url:
        raise ValueError("缺少订阅地址（参数 url）")
    name = str(params.get("keyword") or params.get("name") or "").strip()
    days = params.get("refresh_days", 1)
    rec = subs_mod.register(url, name=name, refresh_days=days)
    if not rec:
        raise RuntimeError("订阅登记失败（地址为空或写入失败）")
    return {"url": rec.get("url", url), "name": rec.get("name", ""),
            "refresh_days": rec.get("refresh_days", 0)}


async def _exec_filter_torrents(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """真实过滤种子：免费、做种数、体积区间、包含/排除关键字。"""
    params = _params(node)
    pool = _items(ctx)
    free_only = bool(params.get("free_only"))
    min_seeders = int(params.get("min_seeders") or 0)
    min_size = _to_bytes(params.get("min_size"), 0)
    max_size = _to_bytes(params.get("max_size"), 0)
    must = str(params.get("keyword") or "").strip().lower()
    exclude = str(params.get("exclude") or "").strip().lower()
    passed: List[Dict[str, Any]] = []
    for it in pool:
        title = str(it.get("title", ""))
        low = title.lower()
        if free_only and not it.get("free"):
            continue
        if min_seeders and int(it.get("seeders") or 0) < min_seeders:
            continue
        size = int(it.get("size") or 0)
        if min_size and size and size < min_size:
            continue
        if max_size and size and size > max_size:
            continue
        if must and must not in low:
            continue
        if exclude and exclude in low:
            continue
        passed.append(it)
    ctx["items"] = passed
    return {"passed": len(passed), "dropped": len(pool) - len(passed)}


async def _exec_filter_medias(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """真实过滤媒体：年份区间、最低评分、关键字。"""
    params = _params(node)
    pool = _items(ctx)
    min_year = int(params.get("min_year") or 0)
    max_year = int(params.get("max_year") or 0)
    min_vote = float(params.get("min_vote") or 0)
    must = str(params.get("keyword") or "").strip().lower()

    def _year(it: Dict[str, Any]) -> int:
        try:
            return int(str(it.get("year") or 0)[:4])
        except (TypeError, ValueError):
            return 0

    passed = []
    for it in pool:
        y = _year(it)
        if min_year and (not y or y < min_year):
            continue
        if max_year and (not y or y > max_year):
            continue
        try:
            vote = float(it.get("vote") or 0)
        except (TypeError, ValueError):
            vote = 0.0
        if min_vote and vote < min_vote:
            continue
        if must and must not in str(it.get("title", "")).lower():
            continue
        passed.append(it)
    ctx["items"] = passed
    return {"passed": len(passed), "dropped": len(pool) - len(passed)}


async def _exec_scan_file(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    from . import storage

    params = _params(node)
    root = str(params.get("path") or params.get("storage") or "").strip()
    if not root:
        raise ValueError("缺少扫描目录（参数 path）")
    out = await asyncio.to_thread(storage.scan_media, root,
                                  recursive=bool(params.get("recursive", True)))
    ctx["items"] = [{"path": f["path"], "title": f["name"], "size": f["size"]}
                    for f in out["files"]]
    ctx["scan"] = out
    return {"root": out["root"], "count": out["count"]}


async def _exec_scrape_file(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """按文件名调用既有 TMDB 识别能力补充元数据（未配置 Key 时明确失败）。"""
    params = _params(node)
    pool = _items(ctx)
    titles = []
    explicit = str(params.get("title") or params.get("keyword") or "").strip()
    if explicit:
        titles = [{"title": explicit, "year": str(params.get("year") or "")}]
    else:
        for it in pool:
            name = str(it.get("title") or it.get("name") or "").strip()
            if name:
                titles.append({"title": name, "year": str(it.get("year") or "")})
    if not titles:
        raise ValueError("缺少待识别的标题或上游媒体条目")
    try:
        import tmdb as tmdb_mod  # 延迟导入：播放链路同款识别，只读调用
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"TMDB 模块不可用：{exc}") from exc
    if hasattr(tmdb_mod, "enabled") and not tmdb_mod.enabled():
        raise RuntimeError("未配置 TMDB API Key，scrapeFile 无法识别")
    enriched = []
    for row in titles[:20]:
        title = str(row.get("title") or "")
        is_tv = bool(params.get("is_tv")) or bool(
            __import__("re").search(r"S\d{1,2}E\d{1,2}", title, __import__("re").I))
        try:
            meta = tmdb_mod.lookup(title, str(row.get("year") or ""), is_tv)
        except Exception:  # noqa: BLE001
            meta = None
        enriched.append({"title": title, "meta": meta or {}})
    ctx["items"] = [{"title": e["title"], **(e["meta"] or {})} for e in enriched]
    return {"count": len(enriched), "items": ctx["items"]}


async def _exec_transfer_file(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    from . import storage

    params = _params(node)
    target = str(params.get("target_path") or params.get("target") or "").strip()
    if not target:
        raise ValueError("缺少目标目录（参数 target_path）")
    mode = str(params.get("mode") or "copy")
    files = []
    for it in _items(ctx):
        path = str(it.get("path") or "").strip()
        if path:
            files.append({"path": path})
    if not files and params.get("path"):
        files = [{"path": str(params.get("path"))}]
    if not files:
        raise ValueError("上游没有可搬运的文件")
    out = await asyncio.to_thread(storage.transfer, files, target, mode)
    if out["failed"] and not out["ok"]:
        raise RuntimeError(f"全部搬运失败：{out['errors'][:1]}")
    return out


async def _exec_send_event(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    from . import storage

    params = _params(node)
    event_type = str(params.get("event_type") or "manual")
    payload = params.get("payload")
    if not isinstance(payload, dict):
        payload = {"items": len(_items(ctx))}
        if params.get("text"):
            payload["text"] = params.get("text")
    return storage.append_event(event_type, payload, ctx.get("workflow_id", ""))


async def _exec_invoke_plugin(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    from . import plugins_runtime

    params = _params(node)
    plugin_id = str(params.get("plugin_id") or "").strip()
    action_id = str(params.get("action_id") or "").strip()
    if not plugin_id or not action_id:
        raise ValueError("缺少插件或动作标识（plugin_id / action_id）")
    action_params = params.get("action_params")
    if not isinstance(action_params, dict):
        action_params = {}
    return await asyncio.to_thread(
        plugins_runtime.run_action, plugin_id, action_id, action_params, ctx)


def _exec_note(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    return {"text": _params(node).get("text", "")}


def _exec_send_message(node: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    params = _params(node)
    title = str(params.get("title") or "")
    text = str(params.get("text") or "")
    ctx.setdefault("messages", []).append({"title": title, "text": text})
    return {"channel": params.get("channel", "local"), "title": title}


_EXECUTORS = {
    "nota": _exec_note,
    "note": _exec_note,
    "sendMessage": _exec_send_message,
    "sendEvent": _exec_send_event,
    "fetchMedias": _exec_fetch_medias,
    "fetchRss": _exec_fetch_rss,
    "fetchTorrents": _exec_fetch_torrents,
    "fetchDownloads": _exec_fetch_downloads,
    "addDownload": _exec_add_download,
    "addSubscribe": _exec_add_subscribe,
    "filterMedias": _exec_filter_medias,
    "filterTorrents": _exec_filter_torrents,
    "scanFile": _exec_scan_file,
    "scrapeFile": _exec_scrape_file,
    "transferFile": _exec_transfer_file,
    "invokePlugin": _exec_invoke_plugin,
}


async def run_workflow(wid: str, from_begin: bool = False) -> Dict[str, Any]:
    """顺序执行工作流（P0：按 actions 顺序，不处理分支连线）。"""
    rec = get_workflow(wid)
    if rec is None:
        raise KeyError(wid)
    nodes = rec.get("actions") or []
    ctx: Dict[str, Any] = {"workflow_id": wid, "items": [], "messages": []}
    node_states: Dict[str, Dict[str, Any]] = {}
    update_fields(wid, state=STATE_RUNNING)
    failed = ""
    for node in nodes:
        nid = str(node.get("id") or "")
        ntype = str(node.get("type") or node.get("action") or "")
        if ntype == "note":
            node_states[nid] = {"state": "success", "message": "注释节点"}
            continue
        update_fields(wid, current_action=str(node.get("name") or ntype))
        fn = _EXECUTORS.get(ntype)
        if fn is None:
            msg = _node_error(node)
            node_states[nid] = {"state": "failed", "message": msg}
            failed = f"{node.get('name') or ntype}：{msg}"
            break
        try:
            out = fn(node, ctx)
            if inspect.isawaitable(out):
                out = await out
            node_states[nid] = {"state": "success", "output": out}
        except Exception as exc:  # noqa: BLE001
            node_states[nid] = {"state": "failed", "message": str(exc)}
            failed = f"{node.get('name') or ntype}：{exc}"
            break

    run_count = int(rec.get("run_count") or 0) + 1
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    updated = update_fields(
        wid,
        state=STATE_FAILED if failed else STATE_PENDING,
        current_action="",
        result=failed or "执行完成",
        run_count=run_count,
        last_time=now,
        execution_state={
            "nodes": node_states,
            "runtime": {
                "finished_at": now,
                "messages": ctx.get("messages", []),
                "from_begin": bool(from_begin),
            },
        },
    )
    return updated or rec


def set_paused(wid: str, paused: bool) -> Optional[Dict[str, Any]]:
    return update_fields(wid, state=STATE_PAUSED if paused else STATE_PENDING)


def reset_runtime(wid: str) -> Optional[Dict[str, Any]]:
    return update_fields(wid, state=STATE_PENDING, current_action="",
                         result="", execution_state={"nodes": {}, "runtime": {}})
