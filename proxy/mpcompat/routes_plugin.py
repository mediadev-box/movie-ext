"""插件管理兼容路由（对齐 MoviePilot ``api/v1/plugin/*``）。

P1 已实装：列表 / 表单 / 启停 / 配置保存 / 统计 / **页面宿主** /
**插件安装（url 或本地 zip）** / **用户插件卸载** / **插件动作直调**。
页面宿主取插件自带 ``page/index.html`` 或 ``handler.py:get_page()``，
不做 Module Federation 远程模块加载（方案 B 不需要）。
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse

from . import contract, plugins_install, plugins_runtime, registry

router = APIRouter(prefix="/plugin", tags=["mpcompat-plugin"])


def _not_impl(stage: str, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=501,
        content={"code": 501, "msg": f"尚未实装（{stage}）：{detail}", "data": None},
    )


@router.get("")
@router.get("/")
async def list_plugins(refresh: bool = False) -> Any:
    """插件列表。``refresh=true`` 时强制重扫目录（P0 无缓存，参数仅为接口兼容）。"""
    return [rec.to_public() for rec in registry.load_plugins()]


@router.get("/statistic")
async def plugin_statistic() -> Dict[str, int]:
    return registry.statistics()


@router.get("/actions")
async def plugin_actions() -> Any:
    """插件注册到工作流的动作汇总。"""
    return registry.plugin_actions()


@router.get("/sidebar_nav")
async def sidebar_nav() -> Any:
    return []


@router.get("/runtime/capabilities")
async def runtime_capabilities() -> Dict[str, Any]:
    """运行时能力声明，供前端判断哪些插件能力可用。"""
    return {
        "contract": registry.CONTRACT_VERSION,
        "hooks": list(contract.HOOKS),
        "implemented_hooks": list(contract.IMPLEMENTED_HOOKS),
        "module_federation": False,
        "page_host": True,
        "install_from_remote": True,
        "uninstall_user_plugin": True,
        "invoke_plugin_action": True,
    }


@router.get("/form/{plugin_id}")
async def plugin_form(plugin_id: str) -> Any:
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    return registry.get_form(plugin_id)


@router.get("/readme/{plugin_id}")
async def plugin_readme(plugin_id: str) -> Any:
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    readme = rec.manifest.get("readme")
    return {"readme": readme if isinstance(readme, str) else ""}


@router.get("/history/{plugin_id}")
async def plugin_history(plugin_id: str) -> Any:
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    hist = rec.manifest.get("history")
    return hist if isinstance(hist, dict) else {}


@router.get("/page/{plugin_id}")
async def plugin_page(plugin_id: str) -> Any:
    """插件页面宿主：返回插件自带的静态页面或 handler 渲染结果。"""
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    if not rec.manifest.get("has_page"):
        return _not_impl("P2", "该插件没有独立页面")
    try:
        html = plugins_runtime.get_page(plugin_id)
    except plugins_runtime.PluginError as exc:
        return JSONResponse(status_code=500,
                            content={"code": 500, "msg": str(exc), "data": None})
    if not html:
        return _not_impl("P2", "插件声明了页面但未提供 page/index.html 或 get_page()")
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})


@router.post("/execute/{plugin_id}/{action_id}")
async def plugin_execute(plugin_id: str, action_id: str,
                         payload: Dict[str, Any] = Body(default=None)) -> Any:
    """直接调用插件动作（调试 / 前端按钮入口），与工作流 invokePlugin 同一通道。"""
    try:
        return plugins_runtime.run_action(plugin_id, action_id, payload or {}, {})
    except plugins_runtime.PluginError as exc:
        return JSONResponse(status_code=400,
                            content={"code": 400, "msg": str(exc), "data": None})


@router.post("/install/{plugin_id}")
async def plugin_install(plugin_id: str, payload: Dict[str, Any] = Body(default=None)) -> Any:
    """安装插件。

    * body 带 ``url`` 或 ``path``：从插件 zip（http 直链 / NAS 本地）安装；
    * body 为空且插件已存在：仅启用（兼容 MoviePilot 的 install 语义）。
    """
    payload = payload or {}
    source = str(payload.get("url") or payload.get("path") or "").strip()
    if source:
        try:
            out = plugins_install.install_from_source(source, plugin_id=plugin_id)
        except plugins_install.InstallError as exc:
            return JSONResponse(status_code=400,
                                content={"code": 400, "msg": str(exc), "data": None})
        registry.set_state(out["id"], enabled=True)
        rec = registry.get_plugin(out["id"])
        return rec.to_public() if rec else out
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        return _not_impl("P1", f"缺少安装来源（body 需带 url 或 path）：{plugin_id}")
    registry.set_state(plugin_id, enabled=True)
    rec = registry.get_plugin(plugin_id)
    return rec.to_public() if rec else None


@router.post("/reset/{plugin_id}")
async def plugin_reset(plugin_id: str) -> Any:
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    registry.reset_config(plugin_id)
    return {"code": 0, "msg": "配置已重置"}


@router.post("/{plugin_id}")
async def plugin_save(plugin_id: str, payload: Dict[str, Any] = Body(default=None)) -> Any:
    """保存插件配置与启用状态。

    body 形状兼容 MoviePilot：``{"enabled": true, "config": {...}}``；
    也接受把配置字段直接平铺在 body 里（前端表单直传）。
    """
    payload = payload or {}
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    enabled = payload.get("enabled")
    cfg = payload.get("config")
    if cfg is None:
        cfg = {k: v for k, v in payload.items() if k not in ("enabled", "id")}
    merged = dict(rec.config)
    if isinstance(cfg, dict):
        merged.update(cfg)
    registry.set_state(
        plugin_id,
        enabled=bool(enabled) if enabled is not None else rec.enabled,
        config=merged,
    )
    rec = registry.get_plugin(plugin_id)
    return rec.to_public() if rec else None


@router.delete("/{plugin_id}")
async def plugin_uninstall(plugin_id: str) -> Any:
    """卸载：用户插件删除目录，内置插件只停用。"""
    rec = registry.get_plugin(plugin_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"插件不存在：{plugin_id}")
    if rec.builtin:
        registry.set_state(plugin_id, enabled=False)
        return {"code": 0, "msg": "内置插件不可删除，已停用"}
    try:
        out = plugins_install.uninstall(plugin_id)
    except plugins_install.InstallError as exc:
        return JSONResponse(status_code=400,
                            content={"code": 400, "msg": str(exc), "data": None})
    return {"code": 0, "msg": "已卸载", "data": out}
