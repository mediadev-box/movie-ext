"""mpcompat 的目录与状态文件约定。

刻意不复用主程序的 ``config`` 单例：兼容层的状态必须与播放链路配置分离，
避免任何误写影响既有行为。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent
_PROXY_DIR = _PKG_DIR.parent
_REPO_ROOT = _PROXY_DIR.parent

#: 公开的仓库根与状态目录（供 storage / net 等模块引用，避免触碰私有名）
REPO_ROOT = _REPO_ROOT
STATE_DIR = _REPO_ROOT / "state"

# 内置插件目录（随包分发，随 fpk 一起升级）
BUILTIN_PLUGIN_DIR = _PKG_DIR / "builtin"
# 用户安装/自建插件目录（state 下，可写、不随包覆盖）
USER_PLUGIN_DIR = STATE_DIR / "mp_plugins"
# 兼容层状态文件
PLUGIN_STATE_FILE = STATE_DIR / "mp_plugins.json"
WORKFLOW_STATE_FILE = STATE_DIR / "mp_workflows.json"
# P1 动作落盘：下载任务、下载目录、事件流
DOWNLOAD_STATE_FILE = STATE_DIR / "mp_downloads.json"
DOWNLOAD_DIR = STATE_DIR / "mp_downloads"
EVENT_FILE = STATE_DIR / "mp_events.jsonl"
#: 插件安装临时目录（下载的 zip 解包用）
PLUGIN_TMP_DIR = STATE_DIR / "mp_plugin_tmp"
# 前端构建产物（Vite 输出目录，打包时随 app/ui 一起进包）
UI_DIST_DIR = _PKG_DIR / "ui_dist"

_LOCK = threading.RLock()


def ensure_dirs() -> None:
    for d in (USER_PLUGIN_DIR, PLUGIN_STATE_FILE.parent):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def read_json(path: Path, default):
    """读取 JSON，任何异常都回落默认值（兼容层不允许因状态文件损坏而崩溃）。"""
    with _LOCK:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return default


def write_json(path: Path, data) -> bool:
    """原子写 JSON（先写 tmp 再 replace），失败返回 False。"""
    with _LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, path)
            return True
        except Exception:  # noqa: BLE001
            return False
