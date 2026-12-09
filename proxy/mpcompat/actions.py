"""内置工作流动作目录。

对齐 MoviePilot-Frontend v3 的 15 个动作节点（``components/workflow/*Action.vue``
与 ``api/constants.ts`` 中的 ``actionStepOptions``），保证工作流画布与侧栏
在 movie-ext 侧拿到同样的动作清单。

每个动作声明三类信息：
* ``tier``：落地分期（``p0`` 已实装 / ``p1`` 待接资源能力 / ``stub`` 仅占位）
* ``params``：节点参数 schema（供前端画布渲染表单，形状对齐 MP 节点定义）
* ``executor``：执行引擎里的实现名，``None`` 表示尚未实装
"""

from __future__ import annotations

from typing import Any, Dict, List

# tier: p0=可执行 / p1=接资源能力后可用 / stub=仅占位
_ACTIONS: List[Dict[str, Any]] = [
    {
        "id": "fetchRss",
        "name": "获取 RSS",
        "type": "fetchRss",
        "group": "资源获取",
        "tier": "p0",
        "desc": "从配置的 RSS 地址抓取条目，输出候选列表",
        "params": [
            {"id": "url", "title": "RSS 地址", "type": "text", "required": True},
            {"id": "proxy", "title": "使用代理", "type": "switch", "default": False},
        ],
    },
    {
        "id": "fetchTorrents",
        "name": "获取站点种子",
        "type": "fetchTorrents",
        "group": "资源获取",
        "tier": "p1",
        "desc": "按关键字从订阅站点检索种子",
        "params": [
            {"id": "site", "title": "站点", "type": "select", "options": []},
            {"id": "keyword", "title": "关键字", "type": "text"},
            {"id": "page", "title": "页数", "type": "number", "default": 1},
        ],
    },
    {
        "id": "fetchDownloads",
        "name": "获取下载器任务",
        "type": "fetchDownloads",
        "group": "资源获取",
        "tier": "stub",
        "desc": "读取下载器当前的种子/任务列表",
        "params": [
            {"id": "downloader", "title": "下载器", "type": "select", "options": []},
            {"id": "states", "title": "状态", "type": "text"},
        ],
    },
    {
        "id": "fetchMedias",
        "name": "获取媒体信息",
        "type": "fetchMedias",
        "group": "资源获取",
        "tier": "p0",
        "desc": "调用 media-ext 在线资源检索，输出媒体/剧集候选",
        "params": [
            {"id": "keyword", "title": "关键字", "type": "text", "required": True},
            {"id": "type", "title": "类型", "type": "select", "options": [
                {"title": "电影", "value": "movie"},
                {"title": "电视剧", "value": "tv"},
            ]},
            {"id": "limit", "title": "数量", "type": "number", "default": 20},
        ],
    },
    {
        "id": "addDownload",
        "name": "添加下载任务",
        "type": "addDownload",
        "group": "下载与订阅",
        "tier": "stub",
        "desc": "把选定种子提交给下载器",
        "params": [
            {"id": "downloader", "title": "下载器", "type": "select", "options": []},
            {"id": "save_path", "title": "保存目录", "type": "text"},
        ],
    },
    {
        "id": "addSubscribe",
        "name": "添加订阅",
        "type": "addSubscribe",
        "group": "下载与订阅",
        "tier": "stub",
        "desc": "按媒体信息创建订阅任务",
        "params": [
            {"id": "keyword", "title": "关键字", "type": "text"},
            {"id": "season", "title": "季", "type": "number", "default": 1},
        ],
    },
    {
        "id": "filterTorrents",
        "name": "过滤种子",
        "type": "filterTorrents",
        "group": "过滤",
        "tier": "p0",
        "desc": "按规则过滤（免费、做种数、体积、优先级）",
        "params": [
            {"id": "rulegroup", "title": "过滤规则组", "type": "select", "options": []},
            {"id": "free_only", "title": "仅免费种", "type": "switch", "default": False},
            {"id": "min_seeders", "title": "最少做种", "type": "number", "default": 0},
        ],
    },
    {
        "id": "filterMedias",
        "name": "过滤媒体",
        "type": "filterMedias",
        "group": "过滤",
        "tier": "p0",
        "desc": "按类型/年份/评分等条件过滤媒体候选",
        "params": [
            {"id": "min_year", "title": "最早年份", "type": "number"},
            {"id": "max_year", "title": "最晚年份", "type": "number"},
            {"id": "min_vote", "title": "最低评分", "type": "number", "default": 0},
        ],
    },
    {
        "id": "scanFile",
        "name": "扫描目录",
        "type": "scanFile",
        "group": "整理",
        "tier": "stub",
        "desc": "扫描存储路径下的媒体文件",
        "params": [
            {"id": "storage", "title": "存储", "type": "text"},
            {"id": "path", "title": "目录", "type": "text"},
        ],
    },
    {
        "id": "scrapeFile",
        "name": "刮削媒体",
        "type": "scrapeFile",
        "group": "整理",
        "tier": "stub",
        "desc": "为已扫描文件补全元数据",
        "params": [
            {"id": "source", "title": "元数据源", "type": "select", "options": []},
        ],
    },
    {
        "id": "transferFile",
        "name": "整理入库",
        "type": "transferFile",
        "group": "整理",
        "tier": "stub",
        "desc": "按命名规则转移/硬链接到媒体库",
        "params": [
            {"id": "target_path", "title": "目标目录", "type": "text"},
            {"id": "mode", "title": "方式", "type": "select", "options": [
                {"title": "移动", "value": "move"},
                {"title": "复制", "value": "copy"},
                {"title": "硬链接", "value": "link"},
            ]},
        ],
    },
    {
        "id": "sendMessage",
        "name": "发送消息",
        "type": "sendMessage",
        "group": "通知",
        "tier": "p0",
        "desc": "发送通知（站内日志 / 未来接 fnOS 通知）",
        "params": [
            {"id": "channel", "title": "渠道", "type": "select", "options": [
                {"title": "站内日志", "value": "local"},
            ]},
            {"id": "title", "title": "标题", "type": "text"},
            {"id": "text", "title": "内容", "type": "textarea"},
        ],
    },
    {
        "id": "sendEvent",
        "name": "触发事件",
        "type": "sendEvent",
        "group": "通知",
        "tier": "p1",
        "desc": "向事件总线广播事件，可级联触发其它工作流",
        "params": [
            {"id": "event_type", "title": "事件类型", "type": "text"},
            {"id": "payload", "title": "载荷", "type": "textarea"},
        ],
    },
    {
        "id": "invokePlugin",
        "name": "调用插件",
        "type": "invokePlugin",
        "group": "插件",
        "tier": "p1",
        "desc": "调用插件注册的动作（契约对齐 MP：plugin_id / action_id / action_params）",
        "params": [
            {"id": "plugin_id", "title": "插件", "type": "select", "options": []},
            {"id": "action_id", "title": "动作", "type": "select", "options": []},
            {"id": "action_params", "title": "参数", "type": "textarea"},
        ],
    },
    {
        "id": "note",
        "name": "注释",
        "type": "note",
        "group": "辅助",
        "tier": "p0",
        "desc": "画布注释节点，不参与执行",
        "params": [
            {"id": "text", "title": "内容", "type": "textarea"},
        ],
    },
]

#: 工作流触发事件类型（对齐 MP ``workflow/event_types``）
EVENT_TYPES: List[Dict[str, str]] = [
    {"value": "manual", "title": "手动触发"},
    {"value": "timer", "title": "定时触发"},
    {"value": "download.added", "title": "下载任务添加"},
    {"value": "download.completed", "title": "下载任务完成"},
    {"value": "media.found", "title": "发现新资源"},
    {"value": "plugin.event", "title": "插件事件"},
]


def list_actions() -> List[Dict[str, Any]]:
    """返回动作目录副本。"""
    return [dict(a) for a in _ACTIONS]


def get_action(action_id: str) -> Dict[str, Any] | None:
    aid = (action_id or "").strip()
    for a in _ACTIONS:
        if a["id"] == aid or a["type"] == aid:
            return dict(a)
    return None


def event_types() -> List[Dict[str, str]]:
    return [dict(e) for e in EVENT_TYPES]
