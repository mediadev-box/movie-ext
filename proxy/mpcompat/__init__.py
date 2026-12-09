"""MoviePilot 风格「插件管理 + 工作流」兼容层（方案 B）。

定位
----
把 MoviePilot v3 的*插件管理界面*与*工作流画布/引擎*搬到 movie-ext，
插件只面向 movie-ext / fpk 自建，同时保留向官方插件生态演进的契约扩展点。

红线
----
1. 不得 import 或修改播放链路行为，只允许只读调用既有能力（见 ``workflow_store``
   里的 ``fetchMedias`` 实现按需延迟导入）。
2. 状态一律落 ``state/mp_*.json``，不写主 ``state/config.json``。
3. 未实装的能力返回 501 并写明分期，不静默降级。

挂载
----
* ``/mp/api/v1/plugin/*``    插件管理
* ``/mp/api/v1/workflow/*``  工作流
* ``/mp``                    前端（``ui_dist``）

``register(app)`` 必须在主应用尾部 catch_all 兜底透传**之前**调用，
否则请求会被转发到上游视频源。
"""

from __future__ import annotations

from fastapi import FastAPI

from . import paths, routes_plugin, routes_ui, routes_workflow, scheduler

API_PREFIX = "/mp/api/v1"
UI_PREFIX = "/mp"


def register(app: FastAPI) -> None:
    """把兼容层挂到主应用。可重复调用（幂等由调用方保证）。"""
    paths.ensure_dirs()

    # 先注册 API 路由，最后再挂 UI 静态目录：Starlette 按注册顺序匹配，
    # 这样 /mp/api/v1/* 不会被 UI 静态站点抢占。
    app.include_router(routes_plugin.router, prefix=API_PREFIX)
    app.include_router(routes_workflow.router, prefix=API_PREFIX)

    # 定时调度器随应用生命周期启停；任何异常都不允许影响主程序启动。
    # 注意：主应用 proxy/app.py 用的是 FastAPI(lifespan=...)，Starlette 在传入
    # lifespan 时会忽略 on_event 钩子，因此宿主 lifespan 里也显式调用了一次
    # ensure_started()/shutdown()；这里的钩子只覆盖裸 FastAPI（无自定义 lifespan）场景。
    try:
        @app.on_event("startup")
        async def _mpcompat_startup() -> None:  # noqa: D401
            try:
                scheduler.ensure_started()
            except Exception:  # noqa: BLE001
                pass

        @app.on_event("shutdown")
        async def _mpcompat_shutdown() -> None:  # noqa: D401
            try:
                await scheduler.shutdown()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    dist = paths.UI_DIST_DIR
    if dist.is_dir():
        try:
            from fastapi.staticfiles import StaticFiles
            app.mount(UI_PREFIX, StaticFiles(directory=str(dist), html=True),
                      name="mpcompat-ui-static")
            return
        except Exception:  # noqa: BLE001  静态挂载失败时退回占位页
            pass
    app.include_router(routes_ui.router, prefix=UI_PREFIX)


__all__ = ["API_PREFIX", "UI_PREFIX", "register"]
