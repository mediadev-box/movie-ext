# -*- coding: utf-8 -*-
"""虚拟媒体库「同步状态」记录（管理台媒体库页表格数据源）。

职责
----
媒体库页表格里每行有两列需要"活"数据：**条目 · 最近同步** 与 **状态**。
飞牛影视每次打开某张虚拟库都会走 ``/v/api/v1/item/list``，那就是一次真实的
同步访问 —— 在这里打点，页面就能显示"今天 21:28 / 同步中 / 超时"。

- 访问成功：写 ``ok_ts``
- 访问失败或超时：写 ``err`` + ``err_ts``（状态列显示"超时"，操作列给"重试"）
- 手动触发同步：``syncing`` 写开始时间戳，超过 ``SYNC_TTL`` 秒自动视为结束，
  避免进程重启后永久卡在"同步中"

状态落盘 ``state/libsync.json``，进程重启不丢；写入做 5 秒节流，读路径不阻塞。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import stateio

_STATE = Path(__file__).resolve().parent.parent / "state" / "libsync.json"
_LOCK = threading.RLock()
_D: dict = {"libs": {}}
_loaded = False
_last_flush = 0.0

# 「同步中」最长显示时长（秒）；超时视为异常结束，回落到上一次真实状态
SYNC_TTL = 300
# 状态里最多保留多少张库，防止历史库无限堆积
_MAX = 400


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        raw = stateio.read_json(_STATE)
        libs = raw.get("libs") if isinstance(raw, dict) else None
        if isinstance(libs, dict):
            _D["libs"] = {str(k): dict(v or {}) for k, v in libs.items()}
    except Exception:  # noqa: BLE001  状态文件缺失/损坏 → 空表起步
        pass


def _flush(force: bool = False) -> None:
    global _last_flush
    now = time.time()
    if not force and now - _last_flush < 5:
        return
    _last_flush = now
    try:
        if len(_D["libs"]) > _MAX:
            keep = sorted(_D["libs"].items(),
                          key=lambda kv: max(kv[1].get("ok_ts") or 0,
                                             kv[1].get("err_ts") or 0),
                          reverse=True)[:_MAX]
            _D["libs"] = dict(keep)
        _STATE.parent.mkdir(parents=True, exist_ok=True)
        stateio.write_json(_STATE, _D)
    except Exception:  # noqa: BLE001  写盘失败不影响主流程
        pass


def _entry(key: str, create: bool = False) -> dict | None:
    _load()
    with _LOCK:
        e = _D["libs"].get(key)
        if e is None:
            if not create:
                return None
            e = {"ok_ts": 0.0, "err": "", "err_ts": 0.0, "syncing": 0.0}
            _D["libs"][key] = e
        return e


def mark_access(key: str) -> None:
    """飞牛影视成功读取了这张库 → 记为一次同步。"""
    if not key:
        return
    with _LOCK:
        e = _entry(key, True)
        e["ok_ts"] = time.time()
        e["err"] = ""
        e["syncing"] = 0.0
    _flush()


def mark_error(key: str, msg: str = "") -> None:
    """这张库最近一次读取失败/超时。"""
    if not key:
        return
    with _LOCK:
        e = _entry(key, True)
        e["err"] = str(msg or "读取超时")[:180]
        e["err_ts"] = time.time()
        e["syncing"] = 0.0
    _flush(force=True)


def mark_syncing(key: str, on: bool = True) -> None:
    """手动同步：开始置时间戳，结束清零。"""
    if not key:
        return
    with _LOCK:
        e = _entry(key, True)
        e["syncing"] = time.time() if on else 0.0
    _flush(force=True)


def get(key: str) -> dict:
    """单库状态：``{ok_ts, err, err_ts, syncing, state}``。"""
    with _LOCK:
        e = dict(_entry(key) or {})
    return _decorate(key, e)


def _decorate(key: str, e: dict) -> dict:
    now = time.time()
    ok_ts = float(e.get("ok_ts") or 0)
    err_ts = float(e.get("err_ts") or 0)
    syncing = float(e.get("syncing") or 0)
    if syncing and now - syncing < SYNC_TTL:
        state = "syncing"
    elif err_ts and err_ts > ok_ts:
        state = "timeout"
    elif ok_ts:
        state = "ok"
    else:
        state = "idle"
    return {"key": key, "ok_ts": ok_ts, "err": e.get("err") or "",
            "err_ts": err_ts, "syncing": syncing, "state": state}


def snapshot() -> dict:
    """全部库状态快照：``{key: {...}}``。"""
    _load()
    with _LOCK:
        keys = list(_D["libs"].keys())
        raw = {k: dict(_D["libs"][k]) for k in keys}
    return {k: _decorate(k, v) for k, v in raw.items()}


def summary() -> dict:
    """汇总：最近一次同步时间（所有库取最大 ok_ts）。"""
    snap = snapshot()
    last = max((v["ok_ts"] for v in snap.values() if v["ok_ts"]), default=0.0)
    return {"last_sync": last, "libs": len(snap)}
