#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""海报角标合成：在海报图上叠加「源健康点」角标。

飞牛原生媒体库海报墙不接受自定义 UI 标记，唯一能被用户直接看到的途径就是把角标
烧进海报图片本身。这里用 Pillow 合成：
  - 右上：健康点（绿/黄/红 = 该资源当前最优线路的健康画像）；
合成结果按 (图片字节哈希, 角标参数) 做内存 LRU 缓存，海报请求高频、绝大多数命中缓存，
PIL 只在首张合成时跑一次。通用能力（不含任何私有源信息），公开构建保留。
"""
from __future__ import annotations

import io
import threading

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception:  # noqa: BLE001
    Image = None  # type: ignore

_CACHE: dict[str, bytes] = {}
_CACHE_MAX = 400
_LOCK = threading.Lock()

# 健康等级 -> (圆点色, 中文)
_HEALTH_COLOR = {
    0: ((74, 222, 128), "优"),    # 健康 绿
    1: ((250, 204, 21), "健"),    # 慢 黄
    2: ((251, 146, 60), "差"),    # 高失败率 橙
    3: ((248, 113, 113), "死"),   # 死亡冷却 红
}


def _font(size: int):
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()


def _cjk_font(size: int):
    for path in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    return _font(size)


def available() -> bool:
    return Image is not None


# 横幅（backdrop）裁切结果缓存：key=图片字节哈希，value=16:9 JPEG。
_LANDSCAPE_CACHE: dict[int, bytes] = {}
_LANDSCAPE_CACHE_MAX = 400


def landscape(poster_bytes: bytes, ratio: float = 16 / 9) -> bytes | None:
    """把任意比例海报中心裁切为横幅（默认 16:9），返回 JPEG 字节。

    在线资源只有竖幅封面，而飞牛「播放历史/继续观看」按横幅 backdrop 排版：
    直接塞竖图会被按竖幅渲染。这里做中心裁切（保留画面中部主体），结果按图片
    字节哈希做 LRU 缓存，历史刷新高频、绝大多数命中，PIL 只在首张跑一次。
    已经是横幅（宽≥高）的图原样转存，不做放大。无法处理时返回 None 回退原图。
    """
    if Image is None or not poster_bytes:
        return None
    cache_key = hash(poster_bytes) ^ int(ratio * 100)
    with _LOCK:
        hit = _LANDSCAPE_CACHE.get(cache_key)
        if hit is not None:
            return hit
    try:
        im = Image.open(io.BytesIO(poster_bytes)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    w, h = im.size
    target_h = int(round(w / ratio))
    if target_h < h:
        # 竖图：中心裁切成满幅 16:9（裁掉标题字与底部留白，保留人物主体）。
        # 不做模糊补边、不做留黑：继续观看里必须是一张铺满卡片的横图，
        # 否则竖图塞进横槽，卡片视觉尺寸和电影卡永远对不上。
        top = (h - target_h) // 2
        im = im.crop((0, top, w, top + target_h))
    elif target_h > h:
        # 过窄：按高度定宽，水平居中裁掉两侧
        target_w = max(1, int(round(h * ratio)))
        if target_w < w:
            left = (w - target_w) // 2
            im = im.crop((left, 0, left + target_w, h))
    # 横幅只用于卡片，限制最大宽度，别把几 MB 的大图塞给安卓客户端。
    if im.width > 1280:
        im = im.resize((1280, max(1, int(round(im.height * 1280 / im.width)))))
    out = io.BytesIO()
    im.save(out, format="JPEG", quality=88)
    data = out.getvalue()
    with _LOCK:
        if len(_LANDSCAPE_CACHE) >= _LANDSCAPE_CACHE_MAX:
            for k in list(_LANDSCAPE_CACHE)[:_LANDSCAPE_CACHE_MAX // 4]:
                _LANDSCAPE_CACHE.pop(k, None)
        _LANDSCAPE_CACHE[cache_key] = data
    return data


def badge(poster_bytes: bytes, health_grade: int | None = None) -> bytes | None:
    """在海报上合成角标，返回 JPEG 字节；无法处理时返回 None（调用方回退原图）。"""
    if Image is None or not poster_bytes:
        return None
    if health_grade is None:
        return poster_bytes
    cache_key = f"{hash(poster_bytes)}|{health_grade}"
    with _LOCK:
        hit = _CACHE.get(cache_key)
        if hit is not None:
            return hit
    try:
        im = Image.open(io.BytesIO(poster_bytes)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    w, h = im.size
    draw = ImageDraw.Draw(im, "RGBA")
    scale = max(1.0, w / 300.0)  # 以 300px 宽海报为基准缩放角标

    def _round_rect(xy, radius, fill):
        draw.rounded_rectangle(xy, radius=radius, fill=fill)

    # —— 右下角：速度/健康点（1快绿 / 2中黄 / 3慢橙 / 0优绿）——
    if health_grade is not None and health_grade in _HEALTH_COLOR:
        color, _cn = _HEALTH_COLOR[health_grade]
        r = int(11 * scale)
        m = int(12 * scale)
        cx, cy = w - m - r, h - m - r
        draw.ellipse((cx - r, cy - r, cx + r, cy + r),
                     fill=color + (235,), outline=(0, 0, 0, 160),
                     width=max(1, int(2 * scale)))

    out = io.BytesIO()
    im.save(out, format="JPEG", quality=88)
    data = out.getvalue()
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            for k in list(_CACHE)[:_CACHE_MAX // 4]:
                _CACHE.pop(k, None)
        _CACHE[cache_key] = data
    return data
