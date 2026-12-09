"""RSS / Atom / RDF 解析（P1，零外部依赖）。

MoviePilot 的 ``fetchRss`` 语义是「从站点的 RSS 拿到种子列表」，movie-ext 侧
没有 PT 站点配置，因此这里做通用实现：任意 RSS2.0 / Atom / RDF(RSS1.0) 均可解析，
输出与 ``filterTorrents`` 对齐的字段（title / link / enclosure / size / seeders /
pubdate / category），供后续节点过滤。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

_SIZE_UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}


def _local(tag: str) -> str:
    """去命名空间：``{ns}title`` → ``title``。"""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return (node.text or "").strip()


def _child(node: ET.Element, *names: str) -> ET.Element | None:
    wanted = {n.lower() for n in names}
    for child in list(node):
        if _local(child.tag) in wanted:
            return child
    return None


def _children(node: ET.Element, *names: str) -> List[ET.Element]:
    wanted = {n.lower() for n in names}
    return [c for c in list(node) if _local(c.tag) in wanted]


def parse_size(value: Any) -> int:
    """``1.2 GB`` / ``123456789`` → 字节数；解析失败返回 0。"""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().replace(",", "")
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    m = re.match(r"^([\d.]+)\s*([KMGT]?B)$", s, re.IGNORECASE)
    if not m:
        return 0
    try:
        num = float(m.group(1))
    except ValueError:
        return 0
    unit = m.group(2).upper()
    return int(num * _SIZE_UNITS.get(unit, 1))


def _torrent_from_node(node: ET.Element) -> Dict[str, Any]:
    title = _text(_child(node, "title"))
    link = _text(_child(node, "link")) or _text(_child(node, "guid"))
    if not link:
        link_node = _child(node, "link")
        if link_node is not None and link_node.attrib.get("href"):
            link = link_node.attrib["href"]
    enclosure = ""
    size = 0
    enc = _child(node, "enclosure")
    if enc is not None:
        enclosure = enc.attrib.get("url") or ""
        size = parse_size(enc.attrib.get("length"))
    # RSS2 / torznab / TVBox 常见扩展字段
    for name in ("size", "contentlength", "length"):
        if size:
            break
        size = parse_size(_text(_child(node, name)))
    seeders = 0
    for name in ("seeders", "seeds", "torrent_seeds"):
        t = _text(_child(node, name))
        if t.isdigit():
            seeders = int(t)
            break
    free = False
    for name in ("downloadvolumefactor", "download_volume_factor", "free"):
        t = _text(_child(node, name)).lower()
        if t in ("0", "0.0", "true", "yes", "free"):
            free = True
            break
    category = ""
    cat = _child(node, "category")
    if cat is not None:
        category = _text(cat) or cat.attrib.get("text", "") or cat.attrib.get("term", "")
    pubdate = ""
    for name in ("pubdate", "published", "updated", "dc:date", "date"):
        pubdate = _text(_child(node, name))
        if pubdate:
            break
    desc = ""
    for name in ("description", "summary", "content"):
        desc = _text(_child(node, name))
        if desc:
            break
    magnet = ""
    for name in ("magnet", "magneturi", "magnet_url"):
        magnet = _text(_child(node, name))
        if magnet:
            break
    if not magnet and "magnet:" in (desc or ""):
        m = re.search(r"magnet:\?[^\s\"'<>]+", desc)
        magnet = m.group(0) if m else ""
    if not enclosure and magnet:
        enclosure = magnet
    return {
        "title": title,
        "link": link,
        "enclosure": enclosure,
        "size": size,
        "seeders": seeders,
        "free": free,
        "category": category,
        "pubdate": pubdate,
        "magnet": magnet,
        "description": (desc or "")[:500],
    }


def parse(raw: str) -> Dict[str, Any]:
    """解析 RSS/Atom 文本，返回 ``{"feed_title": str, "items": [...]}``。"""
    text = (raw or "").strip()
    if not text:
        raise ValueError("RSS 内容为空")
    # 去掉 BOM 与 XML 声明前的杂质，避免 ElementTree 直接报错
    start = text.find("<")
    if start > 0:
        text = text[start:]
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"RSS 解析失败：{exc}") from exc

    root_name = _local(root.tag)
    feed_title = ""
    items: List[Dict[str, Any]] = []

    if root_name == "feed":  # Atom
        feed_title = _text(_child(root, "title"))
        for entry in _children(root, "entry"):
            items.append(_torrent_from_node(entry))
        return {"feed_title": feed_title, "items": items}

    if root_name == "rss":  # RSS 2.0
        channel = _child(root, "channel")
        scope = channel if channel is not None else root
        feed_title = _text(_child(scope, "title"))
        for item in _children(scope, "item"):
            items.append(_torrent_from_node(item))
        return {"feed_title": feed_title, "items": items}

    # RDF (RSS 1.0) 或其它：整体按 item/entry 收集
    feed_title = _text(_child(root, "title"))
    for item in list(root):
        if _local(item.tag) in ("item", "entry"):
            items.append(_torrent_from_node(item))
    return {"feed_title": feed_title, "items": items}
