#!/usr/bin/env python3
"""状态文件的编码安全读写。

`Path.write_text()` / `Path.read_text()` 不传 `encoding` 时会用当前语言环境
的默认编码：Linux（UTF-8）上没问题，但中文 Windows 是 cp936（GBK）。一旦
持久化内容里出现 GBK 之外的字符（例如库标题里的 emoji），`write_text` 会抛
`UnicodeEncodeError`，整份状态保存失败。

因此本模块统一：写盘固定 UTF-8；读盘先按 UTF-8 解，失败再退回 GBK，
以兼容历史上被写成 locale 编码的旧文件，避免升级后读不出来而丢配置。
"""
from __future__ import annotations

from pathlib import Path

_FALLBACK = ("gbk",)


def read_text(path) -> str:
    """读文本状态：UTF-8 优先，兼容历史 GBK 落盘。"""
    raw = Path(path).read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    for enc in _FALLBACK:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def write_text(path, data: str):
    """写文本状态：固定 UTF-8，不受运行环境默认编码影响。"""
    Path(path).write_text(data, encoding="utf-8")


def write_json(path, payload, **dumps) -> None:
    """按 JSON 写状态（默认 ensure_ascii=False），编码固定 UTF-8。"""
    import json

    dumps.setdefault("ensure_ascii", False)
    write_text(path, json.dumps(payload, **dumps))


def read_json(path):
    """按 JSON 读状态，文件不存在或损坏时抛异常，由调用方决定兜底。"""
    import json

    return json.loads(read_text(path))
