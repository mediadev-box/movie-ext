---
AIGC:
    Label: "1"
    ContentProducer: 001191440300708461136T1XGW3
    ProduceID: 07b910fb4922b401421831ff06eee70c_d61927a3ed6811f1961f525400f8a581
    ReservedCode1: Ze7yrElldMGv7bYKXx9tC7fy2ZPkrFCQv8O79PMdZJQf+YC7vjvJk7tbUK/ayMPNqOrCThtcKfZ+Enw1QoY6gkDkJn+QknmlEgzW+DGzLPpYrXBcJlikEqGWUk2q2I7aJQHJX15DyXmzns+L/yQrE5eTI5gF7kc6uqtcej6YBf2rwy/lLCxZaGDvr0M=
    ContentPropagator: 001191440300708461136T1XGW3
    PropagateID: 07b910fb4922b401421831ff06eee70c_d61927a3ed6811f1961f525400f8a581
    ReservedCode2: Ze7yrElldMGv7bYKXx9tC7fy2ZPkrFCQv8O79PMdZJQf+YC7vjvJk7tbUK/ayMPNqOrCThtcKfZ+Enw1QoY6gkDkJn+QknmlEgzW+DGzLPpYrXBcJlikEqGWUk2q2I7aJQHJX15DyXmzns+L/yQrE5eTI5gF7kc6uqtcej6YBf2rwy/lLCxZaGDvr0M=
---

# MoviePilot 兼容层（mpcompat）

> 定位：把 MoviePilot 的**插件管理**与**工作流**两套能力搬到 movie-ext（方案 B：自建适配插件，保留兼容官方生态的契约扩展点）。
> 红线：不触碰播放链路、不改主配置单例、未实装能力显式返回 501。

## 1. 目录与挂载

| 项 | 路径 / 值 |
| --- | --- |
| 后端兼容层 | `proxy/mpcompat/` |
| 前端子应用 | `web/`（Vue 3 + Vuetify 3 + Pinia + Vue Router，hash 路由） |
| 前端产物 | `web/dist` → 复制到 `proxy/mpcompat/ui_dist`（入库快照，打包机无需 Node） |
| API 前缀 | `/mp/api/v1`（经 fnOS 网关完整路径为 `/app/movie-ext/mp/api/v1`） |
| UI 前缀 | `/mp`（网关完整路径 `/app/movie-ext/mp/`） |
| 状态文件 | `state/mp_plugins.json`、`state/mp_workflows.json` |
| 用户插件目录 | `state/mp_plugins/<plugin_id>/`（与内置同名时覆盖内置） |
| 内置插件目录 | `proxy/mpcompat/builtin/<plugin_id>/` |

`proxy/app.py` 在 catch_all 兜底路由**之前**调用 `mpcompat.register(app)`，并用 `try/except` 包住：兼容层任何异常只记 warning，不影响主程序与播放链路启动。

`packaging/fpk/app/ui/config` 提供第二个 fnOS 入口 `movie-ext.mp`（标题「插件与工作流」）指向 `/app/movie-ext/mp/`，与原有 `movie-ext.main` 并存。

## 2. 插件契约（contract v1）

契约版本常量 `mpcompat/1`，钩子目录对齐 MoviePilot `_PluginBase`：

```
init_plugin / stop_plugin / get_form / get_page / get_api / get_actions / get_dashboard / get_sidebar_nav
```

当前**已实装**：`init_plugin`、`stop_plugin`、`get_form`、`get_actions`。
其余钩子为扩展点：`GET /plugin/runtime/capabilities` 会如实返回 `implemented_hooks`、`module_federation=false`、`page_host=false`、`install_from_remote=false`。

插件通过 `plugin.json` 声明清单（id / name / desc / version / tier / default_enabled / form / actions / readme），实现侧暴露 `PLUGIN_CLASS`，继承 `contract.MpPluginBase`。

内置插件：

| id | 名称 | 层级 | 作用 |
| --- | --- | --- | --- |
| `movie_ext_core` | 影视扩展核心能力桥 | p0 | 把 movie-ext 在线资源检索封装为插件动作 `search_online` |
| `notify_local` | 站内通知 | p0 | 承载工作流 `sendMessage` 的 local 渠道 |
| `rss_watcher` | RSS 订阅观察 | p1 | 配置占位，抓取实现待 P1 |

## 3. 插件 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `plugin/` | 插件列表（字段对齐 MoviePilot `Plugin`，附 `builtin`/`tier`/`contract`） |
| GET | `plugin/statistic` | total / enabled / disabled / builtin |
| GET | `plugin/form/{id}` | 配置表单字段 |
| GET | `plugin/readme/{id}` | readme |
| GET | `plugin/history/{id}` | 变更历史（P0 为空数组） |
| GET | `plugin/actions` | 全部插件注册的动作（含参数声明） |
| GET | `plugin/sidebar_nav` | 侧边导航贡献（P0 为空） |
| GET | `plugin/runtime/capabilities` | 契约与能力探测 |
| POST | `plugin/{id}` | 保存 `{"enabled": bool, "config": {...}}` 或平铺字段 |
| POST | `plugin/install/{id}` | 已存在则启用；远端安装 → 501 |
| POST | `plugin/reset/{id}` | 恢复默认配置 |
| DELETE | `plugin/{id}` | 内置插件仅停用；用户插件删除 → P1 501 |
| GET | `plugin/page/{id}` | 插件页面宿主 → P1 501 |

## 4. 工作流 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `workflow/` | 列表 |
| POST | `workflow/` | 新建 |
| GET/PUT/DELETE | `workflow/{id}` | 详情 / 保存 / 删除 |
| POST | `workflow/{id}/run?from_begin=` | 立即执行 |
| POST | `workflow/{id}/start` \| `/pause` \| `/reset` | 恢复 / 暂停 / 重置运行态 |
| GET | `workflow/actions` | 15 个动作目录（对齐 v3 `actionStepOptions`） |
| GET | `workflow/event_types` | 触发事件类型 |
| GET | `workflow/plugin/actions` | 插件贡献的动作 |
| GET | `workflow/share` | 分享列表（P0 为空数组） |
| GET/POST | `workflow/timer/status` \| `timer/run` | 定时调度器状态 / 立即检查一次 |

动作层级（`actions.py`）：

- p0 实装：`note`、`sendMessage`、`fetchMedias`、`filterMedias`、`filterTorrents`
- 占位待接（运行到节点时记失败并给明确原因，不静默跳过）：`addDownload`、`addSubscribe`、`fetchDownloads`、`fetchRss`、`fetchTorrents`、`filterTorrents` 之外的下载/订阅/整理/扫描/刮削类动作
- `invokePlugin`：调用插件动作 `search_online` 等（P0 可用）

工作流状态沿用 MoviePilot 语义：`S` 空闲 / `R` 运行中 / `P` 已暂停 / `F` 失败 / `W` 等待。

### 4.1 定时调度（`cron.py` + `scheduler.py`）

- `cron.py`：自研 5 字段 cron（分 时 日 月 周），无第三方依赖。支持 `*`、`*/n`、`a`、`a-b`、`a-b/s`、`a/n` 与逗号列表；周字段 0/7 均表示周日；日与周同时受限时按标准 cron 取“或”。`next_after()` 按月→日→时→分字段跳跃推进，不会逐分钟扫描；非法表达式抛 `CronError`。
- `scheduler.py`：单个 asyncio 协程循环（`mpcompat-scheduler`），`TICK_SECONDS=20`，**不占 asyncio 默认线程池**，不触碰播放/搜索/DNS/海报链路。
- 触发条件：`trigger_type == "timer"`、`timer` 为合法 cron、工作流状态非 `P`（暂停）。
- 并发与隔离：全局并发上限 `MAX_CONCURRENT=2`；同一工作流不可重入（`running` 标记）；单次执行超时 `RUN_TIMEOUT=300s`，超时按失败记录并释放。
- 幂等：同一工作流同分钟最多触发一次（`last_minute`），重启后从 `state/mp_scheduler.json` 恢复；超过并发上限被跳过的任务在下一个 tick 补触发。
- 状态落盘：`state/mp_scheduler.json`（`fired.<workflow_id>`：`last_minute/last_fire/last_finish/last_state/last_result/last_error/next_fire/cron_error`）。
- 生命周期：主应用 `proxy/app.py` 的 `lifespan` 内显式调用 `ensure_started()` / `shutdown()`；因 `FastAPI(lifespan=...)` 会让 Starlette 忽略 `on_event`，`mpcompat.register()` 里的 startup 钩子只覆盖裸 FastAPI 场景。工作流相关请求也会兜底 `ensure_started()`。
- 展示字段：`GET workflow/` 与 `GET workflow/{id}` 在原始记录上叠加只读字段 `scheduled/cron_valid/cron_error/next_fire/last_fire/last_finish/last_state/last_error/running/skipped`。
- 校验：`trigger_type=timer` 时保存前校验 cron，非法返回 400；局部更新（只提交 `timer`）会读取库内记录回填 `trigger_type` 后校验。
- 异常策略：调度循环、单个任务执行、状态读写全部 `try/except` 兜底，异常只记日志（`last_error`），不影响主程序与播放。

## 5. 前端构建

```bash
cd web
npm install
npm run build
# 产物同步到后端静态目录（Windows）
robocopy web\dist proxy\mpcompat\ui_dist /MIR
# Linux/macOS
rsync -a --delete web/dist/ proxy/mpcompat/ui_dist/
```

- 生产构建 `base: './'`，产物以相对路径引用资源，可安全挂在任意子路径。
- 路由用 hash 模式，后端无需 rewrite。
- 开发态：`npm run dev`（默认 5273 端口，代理 `/app/movie-ext/mp/api` 到本机后端）。
- 若 `ui_dist/index.html` 不存在，`/mp/` 返回中文说明页而非 404，提示构建步骤。

## 6. 分期

| 阶段 | 范围 | 状态 |
| --- | --- | --- |
| P0 | 兼容层骨架、插件列表/启停/配置表单、工作流列表/执行、前端两页 | 已完成 |
| P1-1 | 定时调度：cron 解析、调度器、`timer/*` 端点、前端定时配置与下次/上次执行展示 | 已完成 |
| P1 | 插件 CRUD、插件页面宿主、RSS/下载/订阅动作 | 待做 |
| P2 | Vue Flow 可视化画布、执行态实时推送 | 待做 |
| P3 | 与 movie-ext 资源/线路能力打通（搜索、下载、整理入库） | 待做 |

P0–P2 全程不触碰 `docs/PLAYBACK_BASELINE.md` 定义的播放策略。
*（内容由AI生成，仅供参考）*
