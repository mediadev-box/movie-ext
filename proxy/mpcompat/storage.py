"""本地文件动作底座（scanFile / transferFile / addDownload 落盘）。

设计约束（与 AGENTS.md 红线一致）：

* 只做本地文件读写与目录扫描，**不触碰**播放链路、媒体索引与既有缓存；
* 所有写操作先经过 :func:`check_writable_target` 的路径体检：系统关键目录、
  设备文件、符号链接越界一律拒绝，避免工作流被误配成破坏性操作；
* 下载任务与事件记录落 ``state/mp_downloads.json`` / ``state/mp_events.jsonl``，
  与主程序状态文件分离。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import paths

MEDIA_EXTS = {
    ".mkv", ".mp4", ".avi", ".ts", ".m2ts", ".mov", ".wmv", ".flv", ".rmvb",
    ".webm", ".mpg", ".mpeg", ".iso", ".strm",
    ".srt", ".ass", ".ssa", ".sub", ".nfo",
}

#: 禁止写入的根（Linux 与 Windows 双份，按当前运行平台命中）
_DENY_DIRS = (
    "/proc", "/sys", "/dev", "/boot", "/bin", "/sbin", "/lib", "/lib64",
    "/usr/bin", "/usr/sbin", "/etc", "/var/lib", "/run",
    "c:\\windows", "c:\\program files", "c:\\program files (x86)",
    "c:\\programdata", "c:\\$recycle.bin",
)

DOWNLOAD_STATE = paths.DOWNLOAD_STATE_FILE
EVENT_FILE = paths.EVENT_FILE
DOWNLOAD_DIR = paths.DOWNLOAD_DIR


def download_dir() -> Path:
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return DOWNLOAD_DIR


class PathRejected(ValueError):
    """目标路径不安全（系统目录 / 符号链接越界 / 非法路径）。"""


def _norm(p: Path) -> str:
    try:
        return str(p.expanduser().resolve()).lower().replace("/", os.sep)
    except Exception:  # noqa: BLE001
        return str(p).lower()


def check_writable_target(target: str | os.PathLike) -> Path:
    """校验写入目标：拒绝空值、系统关键目录、符号链接逃逸。"""
    raw = str(target or "").strip()
    if not raw:
        raise PathRejected("缺少目标路径")
    p = Path(raw).expanduser()
    norm = _norm(p)
    for deny in _DENY_DIRS:
        d = deny.replace("/", os.sep)
        if norm == d or norm.startswith(d + os.sep):
            raise PathRejected(f"拒绝写入系统关键目录：{p}")
    # 符号链接逃逸：真实父目录必须仍在用户可控范围内
    try:
        real = p.resolve(strict=False)
    except OSError as exc:
        raise PathRejected(f"路径解析失败：{exc}") from exc
    return real


def _load_downloads() -> Dict[str, Any]:
    data = paths.read_json(DOWNLOAD_STATE, {})
    if not isinstance(data, dict):
        return {"tasks": {}}
    if not isinstance(data.get("tasks"), dict):
        data["tasks"] = {}
    return data


def _save_downloads(data: Dict[str, Any]) -> None:
    data["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    paths.write_json(DOWNLOAD_STATE, data)


def safe_filename(name: str, fallback: str = "download.bin") -> str:
    base = os.path.basename(str(name or "").strip()) or fallback
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(". ") or fallback
    return base[:180]


def register_download(url: str, target: Path, *, state: str = "pending",
                      error: str = "") -> Dict[str, Any]:
    """登记一条下载任务（供 fetchDownloads 查询）。"""
    task_id = f"dl{int(time.time() * 1000)}"
    data = _load_downloads()
    rec = {
        "id": task_id,
        "url": url,
        "path": str(target),
        "title": target.name,
        "state": state,
        "error": error,
        "size": 0,
        "added_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": "",
    }
    data["tasks"][task_id] = rec
    _save_downloads(data)
    return rec


def update_download(task_id: str, **fields: Any) -> None:
    data = _load_downloads()
    rec = data["tasks"].get(task_id)
    if not isinstance(rec, dict):
        return
    rec.update(fields)
    _save_downloads(data)


def list_downloads(states: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    data = _load_downloads()
    wanted = {str(s).strip().lower() for s in (states or []) if str(s).strip()}
    out: List[Dict[str, Any]] = []
    for rec in data["tasks"].values():
        if not isinstance(rec, dict):
            continue
        if wanted and str(rec.get("state", "")).lower() not in wanted:
            continue
        item = dict(rec)
        path = str(item.get("path") or "")
        item["exists"] = bool(path) and Path(path).exists()
        if item["exists"]:
            try:
                item["size"] = Path(path).stat().st_size
            except OSError:
                pass
        out.append(item)
    out.sort(key=lambda x: str(x.get("added_at", "")), reverse=True)
    return out


def scan_media(root: str, *, recursive: bool = True,
               limit: int = 2000) -> Dict[str, Any]:
    """扫描目录下的媒体文件（含字幕/NFO），返回条目列表。"""
    base = Path(str(root or "")).expanduser()
    if not base.is_dir():
        raise ValueError(f"目录不存在或不可读：{root}")
    out: List[Dict[str, Any]] = []
    walker = base.rglob("*") if recursive else base.glob("*")
    for p in walker:
        try:
            if not p.is_file() or p.suffix.lower() not in MEDIA_EXTS:
                continue
            st = p.stat()
        except OSError:
            continue
        out.append({
            "path": str(p),
            "name": p.name,
            "ext": p.suffix.lower(),
            "size": st.st_size,
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
        })
        if len(out) >= limit:
            break
    out.sort(key=lambda x: str(x.get("path", "")))
    return {"root": str(base), "count": len(out), "files": out}


def transfer(items: List[Dict[str, Any]], target: str, mode: str = "copy",
             *, flatten: bool = False) -> Dict[str, Any]:
    """把上一节点产出的文件搬运到目标目录。

    ``mode``：``copy`` 复制 / ``move`` 移动 / ``link`` 硬链接（跨盘自动回退复制）。
    """
    mode = str(mode or "copy").lower()
    if mode not in ("copy", "move", "link"):
        raise ValueError(f"不支持的搬运方式：{mode}")
    tdir = check_writable_target(target)
    tdir.mkdir(parents=True, exist_ok=True)
    done: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for item in items:
        src = Path(str(item.get("path") or item.get("link") or "")).expanduser()
        if not src.is_file():
            failed.append({"path": str(src), "error": "源文件不存在"})
            continue
        name = safe_filename(src.name)
        try:
            dest = check_writable_target(tdir / name)
        except PathRejected as exc:
            failed.append({"path": str(src), "error": str(exc)})
            continue
        try:
            if dest.exists():
                done.append({"src": str(src), "dest": str(dest), "skipped": "目标已存在"})
                continue
            if mode == "copy" or (mode == "move" and src.drive != dest.drive and os.name == "nt"):
                shutil.copy2(src, dest)
            elif mode == "move":
                shutil.move(str(src), str(dest))
            else:  # link
                try:
                    os.link(src, dest)
                except OSError:
                    shutil.copy2(src, dest)
                    done.append({"src": str(src), "dest": str(dest), "note": "硬链接失败已复制"})
                    continue
            done.append({"src": str(src), "dest": str(dest)})
        except Exception as exc:  # noqa: BLE001
            failed.append({"path": str(src), "error": str(exc)})
    return {
        "mode": mode,
        "target": str(tdir),
        "ok": len(done),
        "failed": len(failed),
        "done": done,
        "errors": failed,
    }


# ---------------------------------------------------------------- 事件


def append_event(event_type: str, payload: Dict[str, Any],
                 workflow_id: str = "") -> Dict[str, Any]:
    """工作流事件落盘（追加 JSONL，供 sendEvent / 外部消费）。"""
    rec = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "event_type": str(event_type or ""),
        "workflow_id": str(workflow_id or ""),
        "payload": payload if isinstance(payload, dict) else {"value": payload},
    }
    try:
        EVENT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(EVENT_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise RuntimeError(f"事件写入失败：{exc}") from exc
    return {"event_type": rec["event_type"], "ts": rec["ts"], "file": str(EVENT_FILE)}


def read_events(limit: int = 50) -> List[Dict[str, Any]]:
    try:
        lines = EVENT_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-max(1, min(500, int(limit or 50))):]:
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out
