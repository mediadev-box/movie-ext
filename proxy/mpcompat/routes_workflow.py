"""工作流兼容路由（对齐 MoviePilot ``api/v1/workflow/*``）。

P0 实装：列表 / 增删改 / 启停 / 手动执行 / 动作目录 / 事件类型。
P1 实装：定时调度器（``scheduler.py``），由本模块的请求顺带激活，不自建后台线程。

路由顺序注意：``/timer/*`` 必须定义在 ``/{wid}`` 之前，否则会被当成工作流 id 吃掉。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse

from . import actions as catalog
from . import cron as cron_mod
from . import scheduler
from . import workflow_store as wf

router = APIRouter(prefix="/workflow", tags=["mpcompat-workflow"])


def _check_timer(payload: Dict[str, Any], wid: Optional[str] = None) -> None:
    """保存前校验定时配置，非法时直接 400，避免脏表达式进入调度循环。

    局部更新时（只提交 ``timer``）按库内已有 ``trigger_type`` 判定，避免漏校验。
    显式清空 ``timer`` 允许通过：前端标记为“未配置”，调度循环也不会触发。
    """
    rec = wf.get_workflow(wid) if wid else None
    raw_trigger = payload.get("trigger_type")
    trigger = str(
        raw_trigger if raw_trigger is not None else (rec or {}).get("trigger_type") or ""
    ).strip().lower()
    raw_timer = payload.get("timer")
    expr = str(
        raw_timer if raw_timer is not None else (rec or {}).get("timer") or ""
    ).strip()
    if trigger != "timer" or not expr:
        return
    ok, msg = cron_mod.validate(expr)
    if not ok:
        raise HTTPException(status_code=400, detail=f"cron 表达式非法：{msg}")


# ---------------------------------------------------------------- 定时器
# 注意：必须排在动态路由 /{wid} 之前

@router.get("/timer/status")
async def timer_status() -> Any:
    """调度器状态 + 每个定时工作流的下次/上次触发时间。"""
    scheduler.ensure_started()
    return scheduler.status()


@router.post("/timer/run")
async def timer_run(payload: Optional[Dict[str, Any]] = Body(default=None)) -> Any:
    """立即执行一次调度检查；带 ``workflow_id`` 时直接执行该工作流。"""
    payload = payload or {}
    scheduler.ensure_started()
    wid = (payload.get("workflow_id") or "").strip()
    if wid:
        rec = wf.get_workflow(wid)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
        try:
            result = await wf.run_workflow(wid)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}") from None
        return {"code": 0, "msg": "已手动执行", "data": result}
    fired: List[str] = await scheduler.tick_now()
    return {
        "code": 0,
        "msg": f"调度检查完成，触发 {len(fired)} 条",
        "data": {"fired": fired, "status": scheduler.status()},
    }


@router.get("")
@router.get("/")
async def list_workflows() -> Any:
    """列表，附带调度信息（下次触发、上次执行结果）。"""
    scheduler.ensure_started()
    items = wf.list_workflows()
    try:
        for item in items:
            item.update(scheduler.describe_workflow(item))
    except Exception:  # noqa: BLE001 - 调度展示失败不影响列表
        pass
    return items


@router.post("")
@router.post("/")
async def add_workflow(payload: Dict[str, Any] = Body(default=None)) -> Any:
    payload = payload or {}
    _check_timer(payload)
    try:
        return wf.save_workflow(payload)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/actions")
async def workflow_actions() -> Any:
    """动作目录（画布侧栏用）。"""
    return catalog.list_actions()


@router.get("/event_types")
async def workflow_event_types() -> Any:
    return catalog.event_types()


@router.get("/plugin/actions")
async def workflow_plugin_actions() -> Any:
    """插件注册的动作（``invokePlugin`` 节点选择用）。"""
    from . import registry
    return registry.plugin_actions()


@router.get("/share")
async def workflow_share() -> Any:
    return []


@router.get("/{wid}")
async def get_workflow(wid: str) -> Any:
    rec = wf.get_workflow(wid)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    try:
        rec.update(scheduler.describe_workflow(rec))
    except Exception:  # noqa: BLE001
        pass
    return rec


@router.put("/{wid}")
async def update_workflow(wid: str, payload: Dict[str, Any] = Body(default=None)) -> Any:
    payload = payload or {}
    if wf.get_workflow(wid) is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    _check_timer(payload, wid)
    try:
        return wf.save_workflow(payload, wid=wid)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.delete("/{wid}")
async def delete_workflow(wid: str) -> Any:
    if not wf.delete_workflow(wid):
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    return {"code": 0, "msg": "已删除"}


@router.post("/{wid}/start")
async def start_workflow(wid: str) -> Any:
    if wf.get_workflow(wid) is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    return wf.set_paused(wid, False)


@router.post("/{wid}/pause")
async def pause_workflow(wid: str) -> Any:
    if wf.get_workflow(wid) is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    return wf.set_paused(wid, True)


@router.post("/{wid}/reset")
async def reset_workflow(wid: str) -> Any:
    if wf.get_workflow(wid) is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    return wf.reset_runtime(wid)


@router.post("/{wid}/run")
async def run_workflow(wid: str, from_begin: bool = False) -> Any:
    """手动执行一次（顺序执行已实装动作，未实装动作会明确失败）。"""
    if wf.get_workflow(wid) is None:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}")
    scheduler.ensure_started()
    try:
        return await wf.run_workflow(wid, from_begin=from_begin)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"工作流不存在：{wid}") from None


def _not_impl(stage: str, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=501,
        content={"code": 501, "msg": f"尚未实装（{stage}）：{detail}", "data": None},
    )
