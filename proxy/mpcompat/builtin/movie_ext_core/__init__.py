"""影视扩展核心能力桥（P0）。

只做一件事：把 movie-ext 的在线资源检索以 ``search_online`` 动作暴露出去。
真正的检索实现留在 ``providers`` 里，本插件不复制任何逻辑，也不修改其行为。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import sys
from pathlib import Path

# 插件在 proxy/mpcompat/builtin/<id>/ 下，仓库根在向上四级
_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:  # 契约基类；缺失时插件仍可从 manifest 提供表单与动作
    from proxy.mpcompat.contract import MpPluginBase
except Exception:  # noqa: BLE001
    class MpPluginBase:  # type: ignore[no-redef]
        plugin_id = ""
        def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
            self._config = dict(config or {})


class MovieExtCorePlugin(MpPluginBase):
    plugin_id = "movie_ext_core"

    def get_form(self) -> List[Dict[str, Any]]:
        return [
            {"id": "default_limit", "title": "默认检索条数", "type": "number", "default": 20},
            {"id": "include_nsfw_source", "title": "包含非官方源", "type": "switch",
             "default": False},
        ]

    def get_actions(self) -> List[Dict[str, Any]]:
        return [{
            "action_id": "search_online",
            "name": "检索在线资源",
            "desc": "按关键字检索 movie-ext 已配置的全部资源源",
            "params": [
                {"id": "keyword", "title": "关键字", "type": "text", "required": True},
                {"id": "limit", "title": "数量", "type": "number", "default": 20},
            ],
        }]

    async def run_action(self, action_id: str, params: Dict[str, Any]) -> Any:
        if action_id != "search_online":
            raise ValueError(f"未知动作：{action_id}")
        from providers import search_all  # 延迟导入，避免影响宿主启动

        keyword = str(params.get("keyword") or "").strip()
        if not keyword:
            raise ValueError("缺少关键字")
        limit = int(params.get("limit") or self._config.get("default_limit") or 20)
        titles = await search_all(keyword)
        return [
            {
                "title": getattr(t, "title", ""),
                "year": getattr(t, "year", ""),
                "source": getattr(t, "source_id", ""),
            }
            for t in list(titles or [])[:limit]
        ]


PLUGIN_CLASS = MovieExtCorePlugin
