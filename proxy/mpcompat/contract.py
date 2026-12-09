"""插件契约定义（方案 B 的“演进扩展点”）。

MoviePilot 官方插件是一个 Python 包，插件类继承 ``_PluginBase``，通过一组固定
钩子向宿主暴露能力（配置表单、动态 API、独立页面、工作流动作等）。本文件把
这些钩子名与数据形状固化下来，作为 movie-ext 侧的对齐契约：

* 现在：内建插件只实现其中 ``form`` / ``api`` / ``actions`` 等少数钩子，
  足以支撑插件管理界面与工作流插件动作。
* 将来：若需要兼容官方插件生态，只需让加载器按同一份 HOOKS 去探测/调用，
  前端与路由层无需改动。

插件清单（``plugin.json``）字段与 MoviePilot 返回的 Plugin 结构一一对应，
见 ``registry.PluginRecord.to_public()``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

# ---------------------------------------------------------------- 钩子目录

#: 宿主可探测的插件钩子。名字与 MoviePilot ``_PluginBase`` 保持一致，
#: 便于将来直接复用官方插件的探测逻辑。
HOOK_GET_FORM = "get_form"           # 返回 Vuetify 风格配置表单 schema
HOOK_GET_PAGE = "get_page"           # 返回插件独立页面（HTML/远程组件描述）
HOOK_GET_API = "get_api"             # 返回插件自定义 FastAPI 路由列表
HOOK_GET_ACTIONS = "get_actions"     # 返回插件注册的工作流动作
HOOK_GET_DASHBOARD = "get_dashboard"  # 仪表盘卡片
HOOK_GET_SIDEBAR_NAV = "get_sidebar_nav"  # 侧边导航入口
HOOK_INIT = "init_plugin"            # 插件启用时初始化
HOOK_STOP = "stop_plugin"            # 插件停用/卸载时清理

HOOKS: tuple[str, ...] = (
    HOOK_INIT,
    HOOK_STOP,
    HOOK_GET_FORM,
    HOOK_GET_PAGE,
    HOOK_GET_API,
    HOOK_GET_ACTIONS,
    HOOK_GET_DASHBOARD,
    HOOK_GET_SIDEBAR_NAV,
)

#: 方案 B 当前实装的钩子（其余保留为契约扩展点，未实装时宿主按“不支持”处理）。
IMPLEMENTED_HOOKS: tuple[str, ...] = (
    HOOK_INIT,
    HOOK_STOP,
    HOOK_GET_FORM,
    HOOK_GET_ACTIONS,
)

# ---------------------------------------------------------------- 表单 schema


@dataclass
class FormField:
    """配置表单项，形状对齐 MoviePilot 插件 ``get_form()`` 的返回。"""

    id: str
    title: str = ""
    type: str = "text"          # text / password / number / switch / select / textarea
    default: Any = None
    placeholder: str = ""
    tooltip: str = ""
    required: bool = False
    options: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.id,
            "title": self.title or self.id,
            "type": self.type,
        }
        if self.default is not None:
            out["default"] = self.default
        if self.placeholder:
            out["placeholder"] = self.placeholder
        if self.tooltip:
            out["tooltip"] = self.tooltip
        if self.required:
            out["required"] = True
        if self.options:
            out["options"] = list(self.options)
        return out


# ---------------------------------------------------------------- 插件基类


class MpPluginBase:
    """内建插件的最小基类。

    只约定“宿主会调用什么”，不约束“插件怎么实现”。插件实现可以是纯 Python，
    也可以是薄壳包装既有能力（例如把 movie-ext 的某个子能力暴露成工作流动作）。
    """

    #: 插件唯一 ID，必须与 plugin.json 的 id 一致
    plugin_id: str = ""
    #: 运行时状态（enabled / disabled / error）
    state: bool = False

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self._config: Dict[str, Any] = dict(config or {})

    # -- 配置 ---------------------------------------------------------
    def get_config(self) -> Dict[str, Any]:
        return dict(self._config)

    def set_config(self, cfg: Dict[str, Any]) -> None:
        self._config = dict(cfg or {})

    # -- 钩子（子类按需覆盖）------------------------------------------
    def init_plugin(self, config: Optional[Dict[str, Any]] = None) -> None:  # noqa: D401
        """插件启用时调用。"""

    def stop_plugin(self) -> None:
        """插件停用/卸载时调用。"""

    def get_form(self) -> List[Dict[str, Any]]:
        """返回配置表单项列表（默认空表单）。"""
        return []

    def get_actions(self) -> List[Dict[str, Any]]:
        """返回本插件注册到工作流的动作定义。"""
        return []

    def get_api(self) -> List[Any]:
        """返回插件自定义 API 路由（P1 实装）。"""
        return []

    def get_page(self) -> Optional[Dict[str, Any]]:
        """返回插件独立页面描述（P1 实装）。"""
        return None


#: 插件工厂签名：接收插件配置，返回 MpPluginBase 实例
PluginFactory = Callable[[Optional[Dict[str, Any]]], MpPluginBase]
