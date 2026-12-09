"""工作流定时调度器。

设计约束（见 AGENTS.md §1）：
- 全程 asyncio 单协程循环，**不使用** ``run_in_executor`` / 默认线程池，
  避免再出现 "guard 占满全局 executor" 类问题拖慢海报、搜索与播放；
- 同一工作流不可重入，运行超时强制释放；
- 全局并发上限默认 2，超出则本 tick 跳过并记录原因，不排队堆积；
- 调度器自身状态落 ``state/mp_scheduler.json``，异常只记日志，绝不向上抛；
- 与播放链路零耦合：只调用 ``workflow_store.run_workflow``。

工作流是否参与调度由 ``trigger_type == "timer"`` 且 ``timer`` 为合法 cron 决定；
``state == "P"``（已暂停）时不触发。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from . import cron as cron_mod
from . import paths
from . import workflow_store as wf

__all__ = [
    "TICK_SECONDS",
    "MAX_CONCURRENT",
    "ensure_started",
    "tick_now",
    "status",
    "shutdown",
    "describe_workflow",
]

_LOG = logging.getLogger("movie-ext.mp-scheduler")

TICK_SECONDS = 20
MAX_CONCURRENT = 2
RUN_TIMEOUT = 300  # 单次执行超时（秒）

STATE_FILE = paths.WORKFLOW_STATE_FILE.parent / "mp_scheduler.json"

_runtime: Dict[str, Any] = {
    "task": None,
    "loop": None,
    "started_at": None,
    "last_tick": None,
    "last_error": "",
    "active": set(),      # 正在运行的工作流 id
    "tasks": set(),       # 后台 fire 任务引用（防 GC）
    "sem": None,
    "meta": {},           # wid -> 最近一次触发信息（持久化）
}
_meta_loaded = False


# --------------------------------------------------------------- 状态持久化
def _load_meta() -> None:
    global _meta_loaded
    if _meta_loaded:
        return
    _meta_loaded = True
    raw = paths.read_json(STATE_FILE, {})
    if isinstance(raw, dict) and isinstance(raw.get("fired"), dict):
        _runtime["meta"] = dict(raw["fired"])


def _save_meta() -> None:
    try:
        paths.write_json(
            STATE_FILE,
            {"fired": _runtime.get("meta") or {}, "updated_at": _now_iso()},
        )
    except Exception:  # noqa: BLE001
        pass


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _meta_of(wid: str) -> Dict[str, Any]:
    meta = _runtime["meta"].setdefault(wid, {})
    return meta


# ------------------------------------------------------------------- 启动
def ensure_started() -> bool:
    """在当前事件循环里确保调度协程已启动；无运行中的 loop 时返回 False。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    task = _runtime.get("task")
    if task is not None and not task.done() and _runtime.get("loop") is loop:
        return True
    _load_meta()
    _runtime["loop"] = loop
    _runtime["sem"] = asyncio.Semaphore(MAX_CONCURRENT)
    _runtime["started_at"] = _now_iso()
    _runtime["task"] = loop.create_task(_loop(), name="mpcompat-scheduler")
    _LOG.info("工作流调度器已启动：tick=%ss 并发=%s", TICK_SECONDS, MAX_CONCURRENT)
    return True


async def shutdown() -> None:
    task = _runtime.get("task")
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    _runtime["task"] = None


async def _loop() -> None:
    while True:
        try:
            await _tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            _runtime["last_error"] = f"{type(exc).__name__}: {exc}"
            _LOG.warning("调度 tick 异常：%s", _runtime["last_error"])
        await asyncio.sleep(TICK_SECONDS)


# ------------------------------------------------------------------- 调度
def _cron_of(item: Dict[str, Any]) -> Optional[cron_mod.Cron]:
    if (item.get("trigger_type") or "").lower() != "timer":
        return None
    expr = (item.get("timer") or "").strip()
    if not expr:
        return None
    try:
        return cron_mod.parse(expr)
    except cron_mod.CronError:
        return None


async def _tick(now: Optional[datetime] = None) -> List[str]:
    """检查并触发到点的工作流，返回本次触发的工作流 id 列表。"""
    moment = (now or datetime.now()).replace(second=0, microsecond=0)
    _runtime["last_tick"] = moment.strftime("%Y-%m-%d %H:%M:%S")
    fired: List[str] = []
    try:
        items = wf.list_workflows()
    except Exception as exc:  # noqa: BLE001
        _runtime["last_error"] = f"读取工作流失败：{exc}"
        return fired

    minute_key = moment.strftime("%Y-%m-%d %H:%M")
    for item in items:
        wid = item.get("id")
        if not wid:
            continue
        meta = _meta_of(wid)
        meta["cron_error"] = ""
        cron = _cron_of(item)
        if cron is None:
            expr = (item.get("timer") or "").strip()
            if (item.get("trigger_type") or "").lower() == "timer" and expr:
                ok, msg = cron_mod.validate(expr)
                if not ok:
                    meta["cron_error"] = msg
            continue
        meta["next_fire"] = _next_fire_text(cron, moment)
        if item.get("state") == "P":
            meta["skipped"] = "工作流已暂停"
            continue
        if not cron.matches(moment):
            continue
        if meta.get("last_minute") == minute_key:
            continue
        if wid in _runtime["active"]:
            meta["skipped"] = "上一次执行尚未结束"
            continue
        if len(_runtime["active"]) >= MAX_CONCURRENT:
            meta["skipped"] = f"并发已达上限 {MAX_CONCURRENT}"
            _LOG.warning("调度跳过 %s：并发已达上限", wid)
            continue
        meta.pop("skipped", None)
        meta["last_minute"] = minute_key
        meta["last_fire"] = moment.strftime("%Y-%m-%d %H:%M:%S")
        _spawn(wid)
        fired.append(wid)

    if fired:
        _save_meta()
    return fired


def _spawn(wid: str) -> None:
    loop = _runtime.get("loop")
    if loop is None or loop.is_closed():
        return
    _runtime["active"].add(wid)
    task = loop.create_task(_run_one(wid), name=f"mpcompat-wf-{wid}")
    _runtime["tasks"].add(task)
    task.add_done_callback(_runtime["tasks"].discard)


async def _run_one(wid: str) -> None:
    meta = _meta_of(wid)
    started = _now_iso()
    try:
        result = await asyncio.wait_for(wf.run_workflow(wid), timeout=RUN_TIMEOUT)
        state = (result or {}).get("state") or ""
        meta["last_state"] = state
        meta["last_result"] = (result or {}).get("result") or ""
        meta["last_error"] = ""
        meta["last_finish"] = _now_iso()
        _LOG.info("定时执行 %s 完成：state=%s", wid, state)
    except asyncio.TimeoutError:
        meta["last_error"] = f"执行超时（>{RUN_TIMEOUT}s）"
        meta["last_finish"] = _now_iso()
        _LOG.warning("定时执行 %s 超时", wid)
    except Exception as exc:  # noqa: BLE001
        meta["last_error"] = f"{type(exc).__name__}: {exc}"
        meta["last_finish"] = _now_iso()
        _LOG.warning("定时执行 %s 失败：%s", wid, meta["last_error"])
    finally:
        meta["started_at"] = started
        _runtime["active"].discard(wid)
        _save_meta()


async def tick_now() -> List[str]:
    """立即执行一次调度检查（幂等：同一分钟不会重复触发）。"""
    ensure_started()
    return await _tick()


# ------------------------------------------------------------------- 查询
def _next_fire_text(cron: cron_mod.Cron, moment: datetime) -> str:
    nxt = cron.next_after(moment)
    return nxt.strftime("%Y-%m-%d %H:%M:%S") if nxt else ""


def describe_workflow(item: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """给单个工作流补上调度相关展示字段。"""
    _load_meta()
    wid = item.get("id") or ""
    meta = dict(_runtime["meta"].get(wid) or {})
    moment = (now or datetime.now()).replace(second=0, microsecond=0)
    cron = _cron_of(item)
    out = {
        "scheduled": cron is not None,
        "cron_valid": True,
        "cron_error": "",
        "next_fire": "",
        "last_fire": meta.get("last_fire", ""),
        "last_finish": meta.get("last_finish", ""),
        "last_state": meta.get("last_state", ""),
        "last_error": meta.get("last_error", ""),
        "running": wid in _runtime["active"],
        "skipped": meta.get("skipped", ""),
    }
    if (item.get("trigger_type") or "").lower() == "timer":
        expr = (item.get("timer") or "").strip()
        if not expr:
            out["cron_valid"] = False
            out["cron_error"] = "未填写 cron 表达式"
        elif cron is None:
            ok, msg = cron_mod.validate(expr)
            out["cron_valid"] = False
            out["cron_error"] = msg or "cron 表达式非法"
        else:
            out["next_fire"] = _next_fire_text(cron, moment)
    return out


def status() -> Dict[str, Any]:
    _load_meta()
    task = _runtime.get("task")
    running = bool(task is not None and not task.done())
    moment = datetime.now().replace(second=0, microsecond=0)
    items: List[Dict[str, Any]] = []
    try:
        for item in wf.list_workflows():
            info = describe_workflow(item, moment)
            items.append(
                {
                    "id": item.get("id", ""),
                    "name": item.get("name", ""),
                    "timer": item.get("timer", ""),
                    "trigger_type": item.get("trigger_type", ""),
                    "state": item.get("state", ""),
                    **info,
                }
            )
    except Exception as exc:  # noqa: BLE001
        _runtime["last_error"] = f"读取工作流失败：{exc}"
    return {
        "enabled": running,
        "started_at": _runtime.get("started_at") or "",
        "last_tick": _runtime.get("last_tick") or "",
        "tick_seconds": TICK_SECONDS,
        "max_concurrent": MAX_CONCURRENT,
        "run_timeout": RUN_TIMEOUT,
        "active": sorted(_runtime["active"]),
        "last_error": _runtime.get("last_error") or "",
        "now": moment.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
        "note": "" if running else "调度器尚未启动（首次访问本接口或任一工作流接口后自动启动）",
    }
