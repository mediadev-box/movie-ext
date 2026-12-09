#!/usr/bin/env python3
"""红果短剧注入层：把 hg: guid 命名空间的条目伪造成飞牛原生 item。

与 inject.py 的分工
-------------------
inject.py  管在线资源（``on_`` guid 命名空间，依赖 store 缓存的 brief）；
本模块     管红果短剧（``hg:`` guid 命名空间，guid 自带 series_id/集号，
           不依赖任何反查表，进程重启/缓存淘汰后仍可反解）。

两者输出**同一套飞牛 item 结构**（同样的字段集合、同样的 media/video guid
约定、同样的 files/video_streams 播放负载），因此 app.py 只需按 guid 前缀
分流，在线资源与红果短剧就在同一接管层、同一响应模型下共存。

本轮范围
--------
只新增构造器与出口函数，**不改** app.py / supervise.py。app.py 下一轮的接入
点（本模块已全部准备好）：

* item/list、item/{guid}、season/list、episode/list、stream/list、play/info、
  play/list 各出口：``owns(guid)`` 为真时走本模块对应构造器即可；
* POST /v/api/v1/stream：``relay_of(media_guid)`` 得到内核转发规格
  （series_id/集号/内核路径/鉴权头），由转发路由取流；
* 播放转发路由：``parse_media_path(path)`` 解析 ``/hgmedia/<token>.m3u8``；
* 扩展接口：``dispatch(method, path, query, body)``；
* 搜索结果合并：``merge_search`` 把红果卡片并入在线资源结果（标题去重）。

设计约束
--------
1. 任何构造器都不抛异常：上游脏字段一律兜底，返回值始终是飞牛能反序列化
   的形状（TV/盒子端 Flutter 模型最严格，多余字段或形态不符会让整页
   “加载失败”，所以这里严格对齐 inject.py 的字段集合）。
2. 网络相关的入口（``search``/``hot``/``detail``...）在内核不可用时静默降级为
   空结果——红果挂掉绝不能影响在线资源（v0.2.42 秒播基线是硬底线）。
3. 封面走 ``/online/<token>.jpg`` 复用接管层既有的海报代理（无需内核参与，
   内核抖动时海报墙照常显示）。
"""
from __future__ import annotations

import asyncio
import base64 as _b64
import binascii
import hashlib
import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qs, quote, urlencode

import hongguo as hg
import pinyinit
import textclean as _tc

_log = logging.getLogger(__name__)

# 标题前缀：搜索结果里与本地资源、在线资源直观区分。
HG_TAG = "【红果】"

# 虚拟库身份。guid 用 md5 与其他虚拟库（T4 浏览库、加固专区等）同约定，
# 避免可读 guid 与真实媒体 guid 冲突；key 用于隐藏/排序/ACL 配置。
LIB_KEY = "hongguo:short"
LIB_GUID = hashlib.md5(b"fnmedia-hongguo:short").hexdigest()
_HG_GUID_PREFIX = "fnmedia-hongguo:"

# —— 数据源（板块）→ 独立虚拟库 ——
# 管理台「数据源」区按此顺序展示；某板块被点击开启后，对应媒体库才注入飞牛影视，
# 不点击则该库不出现在影视端。元组含义：(短标识, 显示名, 取数方式, 取数参数)。
HG_SOURCES: tuple = (
    ("short_play",   "短剧",   "genre", "short_play"),
    ("comic_series", "漫剧",   "genre", "comic_series"),
    ("ai_series",    "AI短剧", "genre", "ai_series"),
    ("recommend",    "推荐榜", "board", "recommend"),
    ("hot",          "热播榜", "board", "hot"),
    ("new",          "新剧榜", "board", "new"),
)
HG_SOURCE_LABEL = {s[0]: s[1] for s in HG_SOURCES}
HG_SOURCE_ARG = {s[0]: (s[2], s[3]) for s in HG_SOURCES}


def source_guid(source: str) -> str:
    """数据源库 guid。短剧沿用历史 LIB_GUID，保证老收藏/入口不失效。"""
    if source == "short_play":
        return LIB_GUID
    return hashlib.md5((_HG_GUID_PREFIX + str(source)).encode()).hexdigest()


def source_key(source: str) -> str:
    """数据源库的稳定配置键（显隐/排序/授权按 key 存）。"""
    if source == "short_play":
        return LIB_KEY
    return f"hongguo:{source}"


def source_of(guid: Any) -> str | None:
    """guid 反查「承载库」短标识；只有唯一的红果短剧库根返回 short_play。

    数据源不是独立库：它们只是同一个库里的内容开关，因此这里只认 LIB_GUID。
    """
    g = str(guid or "")
    if g and g == LIB_GUID:
        return "short_play"
    return None


HG_SOURCE_DEFAULT: tuple = ("short_play", "comic_series", "ai_series",
                           "recommend", "hot", "new")   # 默认全开


def enabled_sources() -> list[str]:
    """红果短剧库内已开启的板块短标识（管理台「数据源」点击开关控制）。

    只影响「红果短剧」这一个媒体库内部包含哪些板块的内容，不新增媒体库。
    """
    try:
        import config as _config
        raw = (_config.config.get() or {}).get("hongguo_sources")
    except Exception:  # noqa: BLE001
        raw = None
    order = [s[0] for s in HG_SOURCES]
    if raw is None:
        return [o for o in order if o in HG_SOURCE_DEFAULT]
    picked = {str(x) for x in (raw or [])}
    return [o for o in order if o in picked]


def source_list() -> list[dict]:
    """数据源（板块）清单：管理台按此顺序渲染开关，enabled 表示该板块内容是否入库。"""
    en = set(enabled_sources())
    return [{"id": s[0], "name": s[1], "kind": s[2], "arg": s[3],
             "enabled": s[0] in en} for s in HG_SOURCES]


def set_source_on(source: str, on: bool) -> list[str]:
    """开启/关闭某板块内容进入红果短剧库，返回最新启用列表。"""
    src = str(source or "")
    if src not in HG_SOURCE_LABEL:
        return enabled_sources()
    cur = set(enabled_sources())
    (cur.add if on else cur.discard)(src)
    order = [s[0] for s in HG_SOURCES]
    lst = [o for o in order if o in cur]
    try:
        import config as _config
        _config.config.save({"hongguo_sources": lst})
    except Exception:  # noqa: BLE001
        _log.warning("保存红果数据源开关失败", exc_info=True)
    _SRC_AGG.pop("rows", None)
    _SRC_AGG.pop("ts", None)
    _SRC_AGG.pop("ttl", None)
    return lst

# 媒体库标题前的图标固定为红苹果，管理台只允许改名称文字部分
LIB_ICON = "🍎"
DEFAULT_LIB_NAME = "红果短剧"
DEFAULT_LIB_TITLE = LIB_ICON + DEFAULT_LIB_NAME


def _strip_leading_icon(text: Any) -> str:
    """剥掉名称开头的图标/符号/空白（emoji、标点、空白），只留可读文字。"""
    s = str(text or "").strip()
    i = 0
    while i < len(s):
        ch = s[i]
        cat = unicodedata.category(ch)
        if cat[0] in ("S", "Z", "P") or cat == "Mn":
            i += 1
            continue
        break
    return s[i:].strip()


def build_lib_title(text: Any) -> str:
    """库名统一构造：图标前缀固定 LIB_ICON，只保留用户填写的名称文字。"""
    name = _strip_leading_icon(text) or DEFAULT_LIB_NAME
    return (LIB_ICON + name)[:24]


def lib_title() -> str:
    """红果虚拟媒体库展示名：管理台可改文字部分，图标前缀固定红苹果。"""
    try:
        import config as _config
        raw = str((_config.config.get() or {}).get("hongguo_library_title") or "")
    except Exception:  # noqa: BLE001
        raw = ""
    return build_lib_title(raw)


def lib_icon() -> str:
    """红果虚拟媒体库标题图标：固定红苹果。"""
    return LIB_ICON


def source_label(source: str = "short_play") -> str:
    """数据源库的展示名：短剧沿用可改名的库名，其余固定「🍎红果<板块>」。"""
    if source == "short_play":
        return lib_title()
    name = HG_SOURCE_LABEL.get(source) or DEFAULT_LIB_NAME
    return (LIB_ICON + "红果" + name)[:24]


LIB_TITLE = DEFAULT_LIB_TITLE
ANCESTOR_NAME = LIB_TITLE

# 播放转发路由前缀（下一轮 app.py 注册）：
#   GET /hgmedia/<token>.m3u8  ->  转发内核 /stream?vid=..&quality=..
MEDIA_PREFIX = "/v/api/v1/sys/hgmedia/"
_MEDIA_RE = re.compile(r"^/(?:v/api/v1/sys/)?hgmedia/([0-9A-Za-z_-]{1,160})"
                       r"(?:\.(m3u8|mp4|ts))?/?$")

# 卡片 status：TV(Flutter) 严格模型要求数字枚举串。在线资源沿用 "在线" 是因为
# app.py 出口统一过 client.normalize_card；红果卡片直接给数字串，少依赖一层。
CARD_STATUS = "1"

# 画质梯度：内核支持的清晰度档位（由高到低），供播放器选流与竞速。
QUALITY_CHAIN = ("1080p", "720p", "540p")
# 「优先 H.264 选流」：不是分辨率档位，而是一次选流策略切换。命中时不下发
# quality，让内核走 auto 分支（app-source.js 的 auto 排序 = 编码优先、再分辨率
# 降序），于是同集里只要有 H.264 就绝不会选到 HEVC。投影仪解 HEVC 吃力、但
# 手机上完全正常时用它：画质按最高档给，解码负担却轻得多。
# 注意它必须能和分辨率互斥地出现在同一组选项里，所以单独列进 CHOICES。
PREFER_H264 = "h264"
QUALITY_CHOICES = QUALITY_CHAIN + (PREFER_H264,)
_QUALITY_SIZE = {
    "1080p": (1080, 1920),
    "720p": (720, 1280),
    "540p": (540, 960),
}


# ---------------------------------------------------------------- 小工具


def _b64url(text: str) -> str:
    return _b64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _unb64url(text: str) -> str:
    pad = "=" * (-len(text) % 4)
    try:
        return _b64.urlsafe_b64decode((text + pad).encode()).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return ""


def _text(value: Any, default: str = "") -> str:
    if value is None or isinstance(value, (dict, list)):
        return default
    out = str(value).strip()
    return out or default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def full_date(year: Any) -> str:
    """年份 -> TV 严格模型能解析的 yyyy-MM-dd；无法识别一律空串。

    飞牛 TV/盒子的 Flutter DateTime 解析遇到 "2024"、"0"、"" 都会抛异常并
    让整页卡片空白（HTTP 200 也显示“无数据”），所以这里必须补全或置空。
    """
    raw = _text(year)
    if not raw or raw.lower() in ("0", "none", "null", "-", "nan"):
        return ""
    match = re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", raw)
    if not match:
        return ""
    month = _int(match.group(2) or 1, 1)
    day = _int(match.group(3) or 1, 1)
    month = min(12, max(1, month))
    day = min(28, max(1, day))
    return f"{match.group(1)}-{month:02d}-{day:02d}"


def poster(url: Any) -> str:
    """海报路径：外部 http 图走接管层海报代理（token 编码原图 URL）。"""
    text = hg.normalize_cover(url)
    if not text:
        return ""
    if text.startswith("http"):
        return f"/online/{_b64url(text)}.jpg"
    return text


def backdrop(url: Any) -> str:
    """播放历史/继续观看的横幅图：复用同一 token，追加 16:9 中心裁切。"""
    path = poster(url)
    if path.startswith("/online/"):
        return f"{path}?crop=16x9"
    return path


def brief_of(series: Any) -> dict:
    """把 HgSeries / brief dict / 原始内核 dict 统一成 brief dict。"""
    if isinstance(series, hg.HgSeries):
        return series.to_brief()
    if isinstance(series, Mapping):
        locator = series.get("locator")
        if isinstance(locator, Mapping) and locator.get("kind") == "hongguo":
            data = dict(series)
            data.setdefault("series_id", locator.get("series_id", ""))
            data.setdefault("guid", hg.series_guid(data["series_id"]))
            data.setdefault("episodes", data.get("total", 0))
            data.setdefault("poster", hg.normalize_cover(data.get("poster", "")))
            return data
        try:
            return hg.series_from_raw(series).to_brief()
        except ValueError:
            return {}
    return {}


def _episode(obj: Any) -> hg.HgEpisode | None:
    if isinstance(obj, hg.HgEpisode):
        return obj
    if isinstance(obj, Mapping):
        sid = _text(obj.get("series_id"))
        if not sid:
            return None
        try:
            return hg.episode_from_raw(obj, sid, _int(obj.get("index"), 0))
        except ValueError:
            return None
    return None


def _series_of_episode(series: Any, ep: hg.HgEpisode | None = None) -> dict:
    brief = brief_of(series)
    if not brief and ep is not None:
        brief = hg.series_from_raw({}, ep.series_id).to_brief()
    return brief


def owns(guid: Any) -> bool:
    """guid 是否属于红果命名空间（app.py 分流唯一判据）。"""
    return hg.is_hg_guid(guid)


is_hongguo = owns


# ---------------------------------------------------------------- 集数补齐
_COUNT_CACHE: dict[str, tuple[float, int]] = {}


def _apply_count(row: dict, n: int) -> None:
    if n <= 0:
        return
    row["number_of_episodes"] = n
    if n > 1:
        row["type"] = "TV"
        row["number_of_seasons"] = 1


async def _count_one(row: dict, sid: str, now: float) -> None:
    try:
        eps = await _client(None).episodes(sid)
        n = len(eps or [])
        _COUNT_CACHE[sid] = (now, n)
        _apply_count(row, n)
    except Exception:  # noqa: BLE001
        _log.debug("红果集数回查失败 sid=%s", sid, exc_info=True)


async def fill_counts(rows: list[dict], limit: int = 40, ttl: float = 900.0,
                     timeout: float = 15.0, wait: float | None = None) -> list[dict]:
    """给库列表行补总集数：库内卡片原先恒为 0，客户端会当作无可播集。

    wait=0 表示「只吃缓存，缺的丢后台补」：库页首屏不能被 40 部剧的逐部回查
    拖住（一遍下来 10~15 秒，正是「红果短剧加载特别慢」的主因之一）。
    """
    if not rows:
        return rows
    now = time.monotonic()
    tasks = []
    for row in rows[:limit]:
        if _int(row.get("number_of_episodes"), 0) > 0:
            continue
        ref = hg.parse_guid(_text(row.get("guid")))
        sid = getattr(ref, "series_id", "") if ref is not None else ""
        if not sid:
            continue
        hit = _COUNT_CACHE.get(sid)
        if hit and now - hit[0] < ttl:
            _apply_count(row, hit[1])
            continue
        tasks.append(_count_one(row, sid, now))
    if tasks:
        if wait == 0:
            for coro in tasks:
                try:
                    asyncio.get_running_loop().create_task(coro)
                except RuntimeError:
                    coro.close()
        else:
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), timeout=timeout)
            except Exception:  # noqa: BLE001
                _log.debug("红果集数批量回查超时/失败", exc_info=True)
    return rows


def episode_count(brief: Mapping[str, Any]) -> int:
    return max(0, _int(brief.get("episodes") or brief.get("total"), 0))


def is_tv(brief: Mapping[str, Any]) -> bool:
    """红果短剧恒为连载剧集；仅当明确只有 1 集时按 Movie 处理。"""
    return episode_count(brief) != 1


# 播放器要靠 play/info 里的 parent 季反查选集/续播的端。
# Web、安卓、TV 都是这套；iOS 与未知端保持原样，避免动了既有行为。
_FOLD_PLAY_KINDS = ("web", "android", "tv")


def play_guid_for(kind: str, guid: Any) -> str:
    """把「剧集/季」播放身份折成第 1 集。

    这些端拿 Series 形状的 play/info 时，播放器没有可反查的季，于是：
    * 播放器里不出「选集」面板，只能看当前这一集；
    * 片尾也不会自动续下一集（它不知道这是连载剧）。
    折成第 1 集后 parent_guid 指向季，选集与续播链路才成立。
    单集 guid 原样返回。
    """
    gid = _text(guid)
    if kind not in _FOLD_PLAY_KINDS:
        return gid
    ref = hg.parse_guid(gid)
    if ref is not None and ref.kind in ("series", "season"):
        return hg.episode_guid(ref.series_id, 1)
    return gid


def play_media_guid(kind: str, guid: Any) -> str:
    """该端取流时应当使用的 media guid。

    客户端从详情页大按钮直接开播时只发 item_guid（甚至系列 guid），不经过
    play/info，于是 stream/play 回传的 media_guid 还是系列级 `hg:m:s<id>`；
    而播放页内 play/info 折集后是 `hg:m:s<id>:e1`。两者对不上时播放器认不出
    这是同一集的续播对象，选集面板与片尾续播都不出现。这里统一收敛。
    """
    item = hg.item_guid_of(play_guid_for(kind, guid))
    if not item:
        return ""
    if hg.parse_guid(item) is None:
        return ""
    return hg.media_guid(item)


def fnos_type(brief: Mapping[str, Any]) -> str:
    return "TV" if is_tv(brief) else "Movie"


# ---------------------------------------------------------------- 卡片构造


def _media_stream() -> dict:
    return {"resolutions": None, "audio_type": None, "color_range_type": None}


def _base_item(**kw) -> dict:
    """Episode/Season 通用底座，字段集合严格对齐 inject._base_item。"""
    data = {
        "guid": "", "lan": "zh-CN", "imdb_id": "", "trim_id": "", "tv_title": "",
        "parent_guid": "", "parent_title": "", "title": "", "type": "Episode",
        "poster": "", "poster_width": 0, "poster_height": 0, "is_favorite": 0,
        "watched": 0, "watched_ts": 0, "vote_average": "0",
        "media_stream": _media_stream(),
        "release_date": "", "season_number": 1, "episode_number": 0,
        "air_date": "", "number_of_seasons": 0, "number_of_episodes": 0,
        "local_number_of_seasons": 0, "local_number_of_episodes": 0,
        "status": CARD_STATUS, "ancestor_guid": "", "ancestor_name": lib_title(),
        "ancestor_category": "TV", "ts": 0, "duration": 0,
        "single_child_guid": "", "file_name": "", "overview": "", "genres": [],
    }
    data.update(kw)
    return data


def _clean_title(brief: Mapping[str, Any], default: str = "红果短剧") -> str:
    """对外展示的剧名：只保留内核真实剧名，抹掉自家前缀与拼 ID 的兜底值。"""
    title = _text(brief.get("title")).strip()
    if title.startswith(HG_TAG):
        title = title[len(HG_TAG):].strip()
    if not title or _FAKE_TITLE_RE.match(title):
        title = _text(brief.get("series_name")).strip() or default
    return title


_FAKE_TITLE_RE = re.compile(r"^红果短剧[0-9]{6,}$")


def _tagged_title(brief: Mapping[str, Any]) -> str:
    return _clean_title(brief)


def _tags_text(brief: Mapping[str, Any]) -> str:
    tags = brief.get("tags") or []
    if isinstance(tags, str):
        return tags
    return " / ".join(_text(t) for t in tags if _text(t))


def _lib_cover(source: str = "short_play") -> str:
    """库封面：取该数据源缓存池首条真实海报；池空返回空串由客户端兜底。"""
    try:
        for r in cover_rows(source):
            if isinstance(r, Mapping):
                p = _text(r.get("poster"))
                if p.startswith("/online/"):
                    return p
    except Exception:  # noqa: BLE001
        pass
    return ""


def library_card(source: str = "short_play") -> dict:
    cover = _lib_cover(source)
    # 飞牛媒体库卡是「多张海报叠一摞」的样式；只给一张时列表里只剩单张封面，
    # 与其他库（8 张）明显不一致。这里从已有快照里凑前几张，绝不联网。
    covers: list[str] = []
    try:
        for r in cover_rows(source):
            if isinstance(r, Mapping):
                p = _text(r.get("poster"))
                if p.startswith("/online/") and p not in covers:
                    covers.append(p)
            if len(covers) >= 8:
                break
    except Exception:  # noqa: BLE001
        pass
    if cover and cover not in covers:
        covers.insert(0, cover)
    return {"guid": source_guid(source), "title": source_label(source), "poster": cover,
            "posters": covers[:8], "category": "Mix", "view_type": 0,
            "poster_type": 0, "refresh_disabled": True, "sort_num": 9999999}


def cached_card(guid: Any) -> dict | None:
    """从库快照里按 guid 找红果剧卡（title/poster/集数），不联网。"""
    g = str(guid or "")
    if not g:
        return None
    for src in HG_SOURCE_ARG:
        try:
            for r in cover_rows(src):
                if isinstance(r, Mapping) and str(r.get("guid") or "") == g:
                    return dict(r)
        except Exception:  # noqa: BLE001
            continue
    return None


def library_mdb(source: str = "short_play") -> dict:
    """媒体库详情（/v/api/v1/mdb/<guid>）：App 打开库前的存在性校验。

    字段与官方 MediaDB 详情严格一致；缺任何一个客户端都可能判定库不存在。
    """
    c = library_card(source)
    return {
        "guid": source_guid(source),
        "name": source_label(source),
        "category": c.get("category") or "Mix",
        "dir_list": [],
        "lan": "zh-CN",
        "auto_scrap_subtitle": 0,
        "include_adult": False,
        "subtitle_lan": "zh-CN",
        "poster": c.get("poster") or "",
        "poster_type": c.get("poster_type", 0),
        "posters": list(c.get("posters") or []),
        "view_type": c.get("view_type", 0),
        "last_update_time": 0,
        "sort_num": c.get("sort_num", 0),
        "auto_progress_thumb": 0,
        "skip_filesize": 0,
        "prefer_local_nfo": 0,
        "refresh_disabled": True,
    }


def library_detail(source: str = "short_play") -> dict:
    """媒体库自身详情：字段按官方 /v/api/v1/item/<lib> 实测契约补齐。"""
    c = library_card(source)
    cover = c.get("poster") or ""
    count = 0
    try:
        count = int(_count_state(source).get("n") or 0)
    except Exception:  # noqa: BLE001
        count = 0
    if count <= 0:
        try:
            count = len(_pool_state(source).get("rows") or [])
        except Exception:  # noqa: BLE001
            count = 0
    return {
        "guid": source_guid(source), "imdb_id": "", "trim_id": "", "tv_title": "",
        "parent_guid": "", "parent_title": "", "title": source_label(source), "logos": "",
        "original_title": "", "lan": "zh-CN",
        "poster": cover, "posters": cover, "backdrops": cover,
        "poster_width": 0, "poster_height": 0, "vote_average": "0.0",
        "genres": [], "content_ratings": "", "release_date": "", "runtime": 0,
        "production_countries": [], "overview": "红果短剧：由内嵌 Node 内核取流、接管层统一转发",
        "is_favorite": 0, "is_watched": 0, "watched": 0, "watched_ts": 0, "ts": 0,
        "air_date": "", "season_number": 0, "episode_number": 0,
        "number_of_seasons": 1, "number_of_episodes": count,
        "local_number_of_episodes": 0, "local_number_of_seasons": 0,
        "can_play": 0, "type": "MediaDB", "play_error": "", "play_item_guid": "",
        "path": "", "file_name": "", "single_child_guid": "", "duration": 0,
        "logic_type": 0, "status": CARD_STATUS,
        "ancestor_guid": "", "ancestor_name": source_label(source), "ancestor_category": "Mix",
        "category": "Mix", "poster_type": 0, "view_type": 0,
        "refresh_disabled": True, "sort_num": 9999999,
        "media_stream": _media_stream(),
    }


def search_item(series: Any) -> dict:
    """搜索结果卡片。"""
    brief = brief_of(series)
    if not brief:
        return {}
    guid = brief["guid"]
    typ = fnos_type(brief)
    count = episode_count(brief)
    date = full_date(brief.get("year"))
    return {
        "guid": guid,
        # TV/盒子列表模型要求 video_guid/path/runtime，缺失会让整库“加载失败”
        "video_guid": hg.video_guid(guid),
        "path": "",
        "runtime": 0,
        "lan": "zh-CN",
        "imdb_id": "",
        "trim_id": "",
        "tv_title": "",
        "parent_guid": "",
        "parent_title": "",
        "title": _tagged_title(brief),
        "type": typ,
        "genres": [],
        "poster": poster(brief.get("poster")),
        "poster_width": 0,
        "poster_height": 0,
        "is_favorite": 0,
        "watched": 0,
        "watched_ts": 0,
        "vote_average": _text(brief.get("score"), "0") or "0",
        "media_stream": _media_stream(),
        "release_date": date,
        "season_number": 0,
        "episode_number": 0,
        "air_date": date,
        "number_of_seasons": 1 if typ == "TV" else 0,
        "number_of_episodes": count,
        "local_number_of_seasons": 0,
        "local_number_of_episodes": 0,
        "status": CARD_STATUS,
        "overview": _tc.clip(_text(brief.get("overview"))),
        "ancestor_guid": "",
        "ancestor_name": lib_title(),
        "ancestor_category": typ,
        "ts": 0,
        "duration": 0,
        "single_child_guid": "",
        "file_name": "",
        # 列表卡直接可播：TV 点「播放」会读这两个字段，缺了要再进详情
        "can_play": 1,
        "play_error": "",
        "play_item_guid": guid,
    }


def _season_count_of(brief: Mapping[str, Any]) -> int:
    """已知季数（内核归并缓存命中时）优先，否则按 1 季报。"""
    hit = _SEASON_ROWS_CACHE.get(str(brief.get("series_id") or ""))
    return max(1, len(hit[1])) if hit and hit[1] else 1


def detail_item(series: Any) -> dict:
    """详情卡片（点开后进入原生详情页/选集页）。"""
    brief = brief_of(series)
    if not brief:
        return {}
    guid = brief["guid"]
    typ = fnos_type(brief)
    count = episode_count(brief)
    date = full_date(brief.get("year"))
    overview = _tc.clean(_text(brief.get("overview")))
    extras = []
    tags = _tags_text(brief)
    if tags:
        extras.append(f"标签：{tags}")
    author = _text(brief.get("author"))
    if author:
        extras.append(f"原著：{author}")
    area = _text(brief.get("area"))
    if area:
        extras.append(f"地区：{area}")
    if extras:
        overview = (overview + "\n\n" if overview else "") + " / ".join(extras)
    image = poster(brief.get("poster"))
    return {
        "guid": guid,
        "imdb_id": "",
        "trim_id": "",
        "tv_title": "",
        "parent_title": "",
        "title": _clean_title(brief),
        "logos": "",
        "original_title": "",
        "poster": image,
        "backdrops": image,
        "posters": image,
        "poster_width": 0,
        "poster_height": 0,
        "vote_average": _text(brief.get("score"), "0") or "0",
        # 飞牛详情模型的 genres 契约是整型类型 ID，字符串会让 iOS/TV 整页
        # fromJson 失败；红果没有官方类型 ID，名称只放简介，字段保持空整型数组。
        "genres": [],
        "content_ratings": "",
        "release_date": date,
        "runtime": 0,
        "production_countries": [area] if area else [],
        "overview": overview,
        "is_favorite": 0,
        "is_watched": 0,
        "watched_ts": 0,
        "air_date": date,
        "season_number": 0,
        "number_of_seasons": 1 if typ == "TV" else 0,
        "number_of_episodes": count,
        "local_number_of_episodes": 0,
        "local_number_of_seasons": 0,
        # TV 也允许点播放键：play/info 会续播到该播的那一集
        "can_play": 1,
        "type": typ,
        "play_error": "",
        "parent_guid": "",
        "ancestor_guid": "",
        "ancestor_name": lib_title(),
        "ancestor_category": typ,
        "play_item_guid": guid,
        "duration": 0,
        "logic_type": 0,
        "status": CARD_STATUS,
        "media_stream": _media_stream(),
    }


def season_title(number: int) -> str:
    return f"第 {number} 季" if number else "特别内容"


def season_item(series: Any, season: int = 1, full: bool = False,
                member: Mapping[str, Any] | None = None) -> dict:
    """合成季卡。

    默认按当前剧合成一季；member 传入其它季的信息（series_id / 封面 / 集数）
    时，季卡绑定那一季自己的 series_id，点进去拉的就是那一季的集——这是多季
    剧能播不同季的关键。parent_guid 仍指向主剧，详情页才聚合成一部剧。

    集数报 0 + can_play=None 的规则只作用于 non-full：若在季卡上给真实集数或
    can_play=1，部分端（飞牛 Web）会把包装季当真实季而隐藏集列表/选集入口。
    full=True 只给「季页自己的 item 详情」用，那一页要拿 number_of_episodes
    才能显示总集数和播放按钮。
    """
    brief = brief_of(series)
    if not brief:
        return {}
    row = member if isinstance(member, Mapping) else {}
    sid = _text(row.get("series_id")) or brief["series_id"]
    number = max(1, _int(row.get("season") or season, 1))
    eps = max(0, _int(row.get("episodes") or row.get("episode_cnt"), 0))
    if not eps and sid == brief["series_id"]:
        eps = episode_count(brief)
    image = poster(row.get("cover")) or poster(brief.get("poster"))
    label = _text(row.get("title")) or season_title(number)
    data = _base_item(
        guid=hg.season_guid(sid, number),
        type="Season",
        title=label,
        parent_guid=brief["guid"],
        parent_title=_clean_title(brief),
        tv_title=_clean_title(brief),
        season_number=number,
        episode_number=0,
        number_of_episodes=(eps or episode_count(brief)) if full else 0,
        number_of_seasons=1 if full else 0,
        # number_of_episodes 必须保持 0：给真实集数会让飞牛 Web 把包装季当成
        # 真实季，把集列表/选集入口藏掉（见上方 docstring）。但 local_* 是卡片
        # 副标题用的“本地集数”，两个都为 0 时客户端没有副标题可显示，就拿季名
        # 兜底再显示一遍——现场就是季卡上下两行都写「第1季」。
        local_number_of_episodes=eps,
        can_play=1 if full else None,
        poster=image,
        # 季页头图取的是 posters（不是 poster），缺了这张就是灰底文件夹占位图。
        posters=image,
        backdrops=image,
        release_date=full_date(brief.get("year")),
        air_date=full_date(brief.get("year")),
        vote_average=_text(brief.get("score"), "0") or "0",
        overview=_tc.clip(_text(brief.get("overview"))),
        ancestor_category=fnos_type(brief),
    )
    return data


def season_list(series: Any, seasons: Sequence[Any] | None = None,
                full: bool = False) -> list[dict]:
    """季列表；同一季号只留集数最多的一条，按季号升序。"""
    brief = brief_of(series)
    if not brief:
        return []
    rows = [r for r in (seasons or []) if isinstance(r, Mapping)]
    if not rows:
        return [season_item(brief, 1, full=full)]
    by_num: dict[int, Mapping[str, Any]] = {}
    for row in rows:
        number = max(1, _int(row.get("season"), 1))
        cur = by_num.get(number)
        if cur is None or _int(row.get("episodes"), 0) > _int(cur.get("episodes"), 0):
            by_num[number] = row
    return [season_item(brief, number, full=full, member=by_num[number])
            for number in sorted(by_num)]



def episode_item(series: Any, episode: Any, season: int | None = None) -> dict:
    """单集卡片（type=Episode），绑定该集自己的 media/video guid。

    season 只由「按季拉集」的入口（episode_list / episodes）传进来。红果的
    「第二季/第三季」其实是另一部独立的剧，集自己的 season 恒为 1；照它写
    parent_guid，整页 100 集就全挂在 :g1 上了。客户端进 /v/tv/season/<guid:g3>
    翻集时按 parent_guid 归属筛，一条都对不上，于是判定这一季空掉、弹回剧集
    主页——现场就是「点第 3 季没集数、没播放」。所以季页拉集时必须按请求进来的
    季号打标，让 :g3 的集写 :g3。
    """
    ep = _episode(episode)
    brief = _series_of_episode(series, ep)
    if not ep or not brief:
        return {}
    guid = ep.guid
    number = max(1, _int(season, 0) or ep.season)
    return _base_item(
        guid=guid,
        type="Episode",
        title=ep.title or f"第{ep.episode}集",
        parent_guid=hg.season_guid(ep.series_id, number),
        parent_title=season_title(number),
        tv_title=_clean_title(brief),
        season_number=number,
        episode_number=ep.episode,
        number_of_seasons=1,
        number_of_episodes=max(episode_count(brief), ep.episode),
        can_play=1,
        play_item_guid=guid,
        play_error="",
        poster=poster(brief.get("poster")),
        posters=poster(brief.get("poster")),
        backdrops=poster(brief.get("poster")),
        media_guid=hg.media_guid(guid),
        video_guid=hg.video_guid(guid),
        audio_guid="",
        subtitle_guid="",
        duration=item_duration(guid, ep),
        release_date=full_date(brief.get("year")),
        air_date=full_date(brief.get("year")),
        vote_average=_text(brief.get("score"), "0") or "0",
        ancestor_category=fnos_type(brief),
    )


def episodes_of(series: Any, episodes: Sequence[Any] | int | None = None,
                ) -> list[hg.HgEpisode]:
    """把「真实集列表」或「集数」规整成 HgEpisode 列表。"""
    brief = brief_of(series)
    if not brief:
        return []
    sid = brief["series_id"]
    if isinstance(episodes, int) or episodes is None:
        count = _int(episodes, 0) or episode_count(brief)
        return [hg.HgEpisode(sid, i + 1, f"第{i + 1}集") for i in range(max(0, count))]
    out: list[hg.HgEpisode] = []
    seen: set[int] = set()
    for i, row in enumerate(episodes):
        if isinstance(row, hg.HgEpisode):
            ep = row
        elif isinstance(row, Mapping):
            try:
                ep = hg.episode_from_raw(row, sid, i)
            except ValueError:
                continue
        else:
            continue
        if ep.episode in seen:
            continue
        seen.add(ep.episode)
        out.append(ep)
    return sorted(out, key=lambda e: e.episode)


def episode_list(series: Any, episodes: Sequence[Any] | int | None = None,
                 season: int | None = None) -> list[dict]:
    """选集列表（GET /episode/list 的响应）。season 的含义见 episode_item。"""
    brief = brief_of(series)
    if not brief:
        return []
    number = max(1, _int(season, 0)) or None
    return [card for card in
            (episode_item(brief, ep, season=number)
             for ep in episodes_of(brief, episodes))
            if card]


# ---------------------------------------------------------------- 播放负载


def qualities(series: Any, episode: Any = None,
              chain: Sequence[str] = QUALITY_CHAIN) -> list[dict]:
    """可播地址列表（HLS）：每条指向接管层转发路径，不暴露内核地址。

    接管层转发是必须的：内核只在 127.0.0.1 上、且取流要内核侧签名/解密，
    飞牛客户端（TV/手机/Web）不能也不应该直接访问内核。
    """
    brief = brief_of(series)
    ep = _episode(episode)
    if not brief:
        return []
    if ep is not None:
        target = ep.guid
        series_id, number = ep.series_id, ep.episode
    else:
        target = brief["guid"]
        series_id, number = brief["series_id"], 0
    out = []
    for quality in chain or QUALITY_CHAIN:
        width, height = _QUALITY_SIZE.get(quality, (0, 0))
        out.append({
            "resolution": quality,
            "quality": quality,
            "url": media_path(target, quality),
            "wrapper": "MP4",
            "width": width,
            "height": height,
            "series_id": series_id,
            "episode": number,
        })
    return out


def _is_hls_profile(quality: str) -> bool:
    """该档位是否「服务端转码后按 HLS 下发」。

    `PREFER_H264` 是策略值不是分辨率：选它就意味着接管层把源转成 H.264、回
    HLS 清单。载荷里的 wrapper / codec / is_m3u8 必须跟着它走——播放器就是拿
    这几个字段挑播放模式的，声明成 MP4+HEVC 会去用原生 MP4 播放器解 m3u8
    文本，直接报「无法播放」。
    """
    return _text(quality) == PREFER_H264


def _video_stream(media_guid: str, video_guid: str, title: str = "",
                  quality: str = "1080p", hls: bool = False,
                  codec: str = "hevc") -> dict:
    width, height = _QUALITY_SIZE.get(quality, (1920, 1080))
    v = {
        "media_guid": media_guid, "title": title, "guid": video_guid,
        "resolution_type": quality, "color_range_type": "SDR",
        "codec_name": "hevc", "codec_type": "video", "color_range": "tv",
        # 飞牛播放器按小写枚举比对 HEVC profile（main / main 10），"Main" 会被判
        # 不支持，播放模式降级成 HLS，MP4 当 m3u8 解 → 播放页报错重试。
        "profile": "main", "index": 0, "width": width, "height": height,
        "coded_width": 0, "coded_height": 0, "display_aspect_ratio": "9:16",
        "pix_fmt": "yuv420p", "level": "40", "color_space": "",
        "color_transfer": "", "color_primaries": "", "duration": 0,
        "dv_profile": 0, "refs": 1, "r_frame_rate": "25 fps",
        "avg_frame_rate": "25 fps", "bits_per_raw_sample": "8", "bps": 0,
        "progressive": 1, "bit_depth": 8, "wrapper": "MP4",
        "create_time": 0, "update_time": 0, "rotation": 0, "ext1": 0,
        "is_bluray": False,
    }
    if codec == "h264":
        # 转码档：声明的编码必须和实际下发的一致（H.264），容器按交付方式定：
        # HLS 清单 wrapper=HLS，整集 MP4 就是普通 MP4。profile 用 high ——
        # 转码器（vaapi/qsv/libx264）在 720p 默认输出就是 High。
        v.update({"codec_name": "h264", "profile": "high",
                  "wrapper": "HLS" if hls else "MP4"})
    return v


def _audio_stream(media: str, item_guid: str) -> dict:
    """红果源统一为 AAC-LC 双声道，供客户端渲染音轨与切换。"""
    raw = str(item_guid or "")
    sid = raw.split(":")[1] if ":" in raw else raw
    return {
        "guid": f"hg:a:{sid}", "media_guid": media, "codec_name": "aac",
        "codec_type": "audio", "profile": "LC", "channels": 2,
        "channel_layout": "stereo", "sample_rate": 44100, "bit_rate": 0,
        "language": "zh", "title": "中文", "is_default": True,
        "wrapper": "MP4", "can_play": 1,
    }


def default_quality() -> str:
    """未显式指定档位时的兜底清晰度：取管理台「画质偏好」。

    此前这里直接回落 QUALITY_CHAIN[0]（硬编码 1080p），导致管理台把画质
    偏好改成 720P/540P 后，非 TV 端的首次 stream/list 仍下发 1080p ——
    设置项看起来完全无效。

    现在也认 PREFER_H264：它不是分辨率，而是一次「编码优先」的选流策略。
    配置读不到时也回落 PREFER_H264 —— 与 config.DEFAULTS 的默认值保持一致，
    否则「默认 1080P」和「界面显示优先H.264」会各说一套。
    """
    try:
        q = _text(hg._config_dict().get("hongguo_quality"))
    except Exception:  # noqa: BLE001 - 配置不可读时按默认档，不影响播放
        q = ""
    return q if q in QUALITY_CHOICES else PREFER_H264


def stream_list(series: Any, episode: Any = None,
                quality: str = "", delivery: str = "hls",
                transcode: bool | None = None) -> dict:
    """GET /stream/list 的响应：files + video_streams（HLS 单路 + 清晰度梯度）。

    quality 是该次请求的清晰度（全局画质偏好）。
    delivery 只看转码档：`mp4` 时声明成「普通 MP4（H.264）」，与整集转完再
    下发的文件一致；`hls` 时声明成 HLS。声明和实际必须一致，否则播放器会按
    错误的方式解析（这正是「无法播放」「秒切下一集」反复出现的根源）。

    transcode：这台设备这次是否真的要转码（由调用方按勾选/名单算）。为 None 时
    退回旧口径（看 quality 是否 h264）——「优先H.264」本身只是选源偏好，不等于
    转码，两者必须分开。
    """
    brief = brief_of(series)
    ep = _episode(episode)
    pick = _text(quality) or default_quality()
    if pick not in QUALITY_CHOICES:
        pick = QUALITY_CHAIN[0]
    # pick 会原样进 token（/hgmedia，供转发层还原选流策略），但对外展示字段
    # （video_streams.resolution_type / qualities[].resolution）必须是播放器认识的
    # 分辨率枚举。h264 是策略值而非分辨率，展示层降成最高档。
    show = pick if pick in QUALITY_CHAIN else QUALITY_CHAIN[0]
    if not brief:
        return {"files": [], "video_streams": [], "audio_streams": [],
                "subtitle_streams": []}
    if ep is not None:
        item_guid = ep.guid
        title = ep.title or f"第{ep.episode}集"
    else:
        item_guid = brief["guid"]
        title = _clean_title(brief)
    media = hg.media_guid(item_guid)
    video = hg.video_guid(item_guid)
    if transcode is None:
        transcode = _is_hls_profile(pick)      # 旧口径：看档位
    transcode = bool(transcode)
    hls = transcode and _text(delivery) != "mp4"
    codec = "h264" if transcode else "hevc"
    ext = "m3u8" if hls else "mp4"
    return {
        "files": [{
            # path 必须是可反解的转发 token（parse_media_path 要认得出来），
            # 剧名只能放 file_name —— 客户端播放时只认 path。
            "guid": media,
            "path": media_path(item_guid, pick, delivery, transcode=transcode),
            "file_name": f"{title}.{ext}",
            "size": 0, "timestamp": 0,
            "type": 1, "sort_num": 0, "can_play": 1, "play_error": "",
            "create_time": 0, "update_time": 0, "parent_fv_guid": "",
            "file_birth_time": 0, "progress_thumb_hash_dir": "",
        }],
        "video_streams": [_video_stream(media, video, "", show, hls=hls,
                                        codec=codec)],
        "audio_streams": [_audio_stream(media, item_guid)],
        "subtitle_streams": [],
        # 播放器的「清晰度/直链」判定要读 qualities；空数组时它拿不到选中项，
        # 会退到 HLS 分支。红果只有一路直链，给一条同分辨率条目即可。
        # HLS 档必须留空：TV 上能正常播的在线源载荷就是 qualities=[]，塞一条
        # bitrate=0 的梯度会让它去找实际不存在的多码率，选不出档位就当场报错。
        "qualities": [] if hls else [{"resolution": show, "bitrate": 0,
                                      "progressive": True, "is_m3u8": False}],
    }


def play_info(series: Any, episode: Any = None, season: int | None = None) -> dict:
    """GET /play/info：剧集返回 Series 级 info，单集返回 Episode 级 info。

    season 由调用方从「用户点进来的那个季 guid」带下来：季页按播放时 guid 是
    :gN，播放器要拿 item.parent_guid 回查 /season/list 与 /episode/list 出选集，
    落回 :g1 会让播放器里的选集面板跳回第 1 季（见 episode_item 的说明）。
    """
    brief = brief_of(series)
    ep = _episode(episode)
    if not brief:
        return {}
    if ep is not None:
        guid = ep.guid
        number = max(1, _int(season, 0) or ep.season)
        parent = hg.season_guid(ep.series_id, number)
        typ = "Episode"
        item = episode_item(brief, ep, season=number)
    else:
        guid = brief["guid"]
        parent = ""
        typ = fnos_type(brief)
        item = detail_item(brief)
    return {
        "grand_guid": "",
        "guid": guid,
        "parent_guid": parent,
        "play_config": play_config(guid),
        "ts": 0,
        "type": typ,
        "video_guid": hg.video_guid(guid),
        "audio_guid": "",
        "subtitle_guid": "",
        "media_guid": hg.media_guid(guid),
        "item": item,
        "direct_link_audio_index": -1,
    }


def play_config(guid: Any) -> dict:
    """跳过片头片尾配置：红果短剧无片头信息，返回空配置占位。

    形状与 skip_marks.play_config 一致（app.py 的 play/info 出口直接拼接本
    函数结果即可），空值让客户端走默认（不跳过）。
    """
    return {
        "guid": _text(guid),
        "enable": False,
        "skip_intro": 0,
        "skip_ending": 0,
        "intro_start": 0,
        "intro_end": 0,
        "ending_start": 0,
        "ending_end": 0,
    }


def history_item(series: Any, rec: Mapping[str, Any] | None = None,
                 episode: Any = None) -> dict:
    """GET /play/list 的一条红果播放历史（含进度 ts/duration）。"""
    brief = brief_of(series)
    if not brief:
        return {}
    rec = rec if isinstance(rec, Mapping) else {}
    ep = _episode(episode)
    title = _clean_title(brief)
    if ep is not None:
        item_guid = ep.guid
        typ = "Episode"
        tv_title = title
        parent_guid = hg.season_guid(ep.series_id, ep.season)
        parent_title = season_title(ep.season)
        season_number = ep.season
        episode_number = ep.episode
        display = ep.title or f"第{ep.episode}集"
    else:
        item_guid = brief["guid"]
        typ = "Movie"
        tv_title = parent_title = ""
        parent_guid = ""
        season_number = episode_number = 0
        display = title

    ts = _int(rec.get("ts"), 0)
    dur = _int(rec.get("duration"), 0) or item_duration(item_guid, ep)
    if dur and ts >= dur * 0.95:
        ts = 0  # 已看完不占“继续观看”
    landscape = backdrop(brief.get("poster"))
    return {
        "guid": item_guid,
        "lan": "zh-CN",
        "imdb_id": "",
        "tv_title": tv_title,
        "parent_guid": parent_guid,
        "parent_title": parent_title,
        "title": display,
        "type": typ,
        "poster": landscape,
        "posters": landscape,
        "backdrops": landscape,
        "poster_width": 0,
        "poster_height": 0,
        "runtime": int(dur / 60) if dur else 0,
        "is_favorite": 0,
        "watched": 0,
        "watched_ts": 0,
        "vote_average": _text(brief.get("score"), "0") or "0",
        "media_stream": _media_stream(),
        "season_number": season_number,
        "episode_number": episode_number,
        "number_of_seasons": _season_count_of(brief) if is_tv(brief) else 0,
        "number_of_episodes": episode_count(brief),
        "local_number_of_seasons": 0,
        "local_number_of_episodes": 0,
        "status": CARD_STATUS,
        "ancestor_guid": "",
        "ancestor_name": lib_title(),
        "ancestor_category": "TV" if is_tv(brief) else "Movie",
        "ts": ts,
        "duration": dur,
        "single_child_guid": "",
        "media_guid": _text(rec.get("media_guid")) or hg.media_guid(item_guid),
        "audio_guid": _text(rec.get("audio_guid")),
        "video_guid": _text(rec.get("video_guid")) or hg.video_guid(item_guid),
        "subtitle_guid": _text(rec.get("subtitle_guid"), "_no_display_"),
        "file_name": "",
        "path": "",
        "_hongguo": True,
        "_year": _text(brief.get("year")),
        "_updated_at": _int(rec.get("updated_at"), 0),
    }


# ---------------------------------------------------------------- 转发规格


@dataclass(frozen=True)
class Relay:
    """一条播放转发规格：接管层按它向内核取流并回灌客户端。"""

    guid: str                # item guid（剧集或单集）
    series_id: str
    episode: int = 0         # 0 表示由内核自选（剧集级起播）
    quality: str = ""
    kernel_path: str = "/stream"
    # 这段地址是「转码」还是「直连」——下发载荷时定，取流时照办。
    # None = 老地址（token 里没这一位），只能按取流请求重新判。
    transcode: bool | None = None

    @property
    def media_guid(self) -> str:
        return hg.media_guid(self.guid)

    @property
    def video_guid(self) -> str:
        return hg.video_guid(self.guid)

    def params(self) -> dict:
        out: dict[str, str] = {}
        # 内核取流接口的参数名是 ep（README: /stream?series_id=&ep=1），
        # 不是 episode：传 episode 会被静默忽略，于是每集都回第 1 集的文件
        # （实测 e1/e3 前 1MB 的 sha256 完全一致）。
        if self.episode:
            out["series_id"] = self.series_id
            out["ep"] = str(self.episode)
        else:
            out["series_id"] = self.series_id
        # PREFER_H264 是一次「不指定档位」的请求：不下发 quality，内核的
        # /stream 会按 'best' 处理，进 auto 分支做编码优先排序。若把 "h264"
        # 原样透传，内核的 pixelsOf("h264") 解析不出数字，会当成 0 像素过滤。
        if self.quality and self.quality != PREFER_H264:
            out["quality"] = self.quality
        return out

    def query(self) -> str:
        return urlencode(self.params())

    def kernel_url(self, base_url: str) -> str:
        return f"{str(base_url).rstrip('/')}{self.kernel_path}?{self.query()}"

    def to_dict(self) -> dict:
        return {
            "guid": self.guid,
            "series_id": self.series_id,
            "episode": self.episode,
            "quality": self.quality,
            "kernel_path": self.kernel_path,
            "media_guid": self.media_guid,
            "video_guid": self.video_guid,
            "params": self.params(),
        }


def media_path(guid: Any, quality: str = "", delivery: str = "hls",
               transcode: bool | None = None) -> str:
    """接管层播放转发路径：/hgmedia/<token>.<ext>。

    token 自解释（series_id:episode:quality[:转码位]），转发路由无需查表即可还原；
    对客户端是不透明路径，且不泄露内核 8788 端口。

    第四位是**这次播放的决定**：`1` 转码、`0` 直连。决定只在载荷出口做一次
    （那里能拿到页面请求的 UA），取流时照它执行，不再拿播放器网络栈的 UA
    重判一次——那一层的 UA 经常是 stagefright/ExoPlayer，认不出是电视，
    勾了「电视/盒子」也会被当场降级成直连。

    扩展名跟着**实际交付方式**走（后缀、载荷声明、实际内容三者必须一致，
    否则播放器按错的方式解析）：
      * 转码 + hls：`.m3u8`（转码清单，一路追着转）
      * 转码 + mp4：`.mp4`（整集转完的普通 MP4，给不认直播清单的老播放器）
      * 不转码：    `.mp4`（内核原始流本身就是 MP4）

    `transcode` 必须由调用方按「这台设备这次到底转不转」算好传进来。
    早先这里是按 `quality == "h264"` 推的，于是「画质偏好＝优先H.264、但没勾
    服务端转码」的端（手机就是）拿到一个 `.m3u8` 后缀，服务端却给它 MP4 字节，
    播放器按清单解析直接报「链接失效」。transcode 为 None 时保留旧口径，
    只为兼容还没改到的调用点。
    """
    ref = hg.parse_guid(guid)
    if ref is None:
        return ""
    core = f"{ref.series_id}:{ref.episode}:{_text(quality)}"
    if transcode is None:
        hls = _text(quality) == PREFER_H264 and _text(delivery) != "mp4"
    else:
        hls = bool(transcode) and _text(delivery) != "mp4"
        core += ":1" if transcode else ":0"
    ext = "m3u8" if hls else "mp4"
    return f"{MEDIA_PREFIX}{_b64url(core)}.{ext}"


def parse_media_path(path: str) -> Relay | None:
    """解析 /hgmedia/<token>.m3u8 -> Relay；非法返回 None。"""
    match = _MEDIA_RE.match(_text(path).split("?", 1)[0])
    if not match:
        return None
    raw = _unb64url(match.group(1))
    if not raw:
        return None
    parts = raw.split(":")
    series_id = _text(parts[0] if parts else "")
    if not series_id:
        return None
    episode = _int(parts[1], 0) if len(parts) > 1 else 0
    quality = _text(parts[2]) if len(parts) > 2 else ""
    # 第四位：载荷出口定下的交付决定（1 转码 / 0 直连）。老地址没有这一位。
    tc: bool | None = None
    if len(parts) > 3:
        flag = _text(parts[3]).strip()
        if flag in ("1", "0"):
            tc = flag == "1"
    try:
        item = hg.episode_guid(series_id, episode) if episode \
            else hg.series_guid(series_id)
    except ValueError:
        return None
    return Relay(item, series_id, max(0, episode), quality, transcode=tc)


def relay_of(guid: Any, quality: str = "") -> Relay | None:
    """由 item/media/video guid 得到转发规格（app.py 的 stream 出口用）。"""
    ref = hg.parse_guid(guid)
    if ref is None:
        return None
    if ref.kind == "series":
        return Relay(ref.item_guid, ref.series_id, 0, quality)
    if ref.kind == "season":
        # 季卡 guid（hg:s<id>:g1）：Web 播放页会直接拿季 guid 请求 stream/list，
        # 此前这里返回 None → 404「红果短剧地址无法识别」，播放页随即闪退回详情。
        # 季与剧级共用同一份流规格（media 恒为 hg:m:<series>），与 play/info 对
        # 季 guid 下发的 Series 级 info 保持一致；内核把 episode=0 视为第 1 集。
        return Relay(ref.item_guid, ref.series_id, ref.episode or 0, quality)
    if ref.kind == "episode":
        return Relay(ref.item_guid, ref.series_id, ref.episode, quality)
    return None


async def relay_headers(client: hg.HongguoClient | None = None) -> dict:
    """转发到内核时要带的鉴权头（内核未就绪时返回空 dict，不抛异常）。"""
    try:
        return await (client or hg.client()).auth_headers()
    except hg.HongguoError:
        return {}
    except Exception:  # noqa: BLE001
        _log.debug("红果鉴权头获取失败", exc_info=True)
        return {}


def _client(client: hg.HongguoClient | None) -> hg.HongguoClient:
    return client or hg.client()


# ---------------------------------------------------------------- 异步出口


_COLLAPSE_PREFIX = re.compile(r"^【[^】]*】")


def _collapse_seasons(cards: list[dict], keyword: str = "") -> list[dict]:
    """同一部剧的多个季在列表里只留一季（季号最小，其次集数最多）。

    红果把每一季当成独立剧集上架，搜索「糯糯下山」会回 6 条同名条目。
    列表层归并成一条，点进去仍是完整的 6 季（详情页按 series_id 分别取集）。
    用户明确搜「第X季」时不启��，否则会把想找的那一季藏掉。
    """
    if len(cards) < 2:
        return cards
    if hg.split_season_title(keyword)[1] > 1:
        return cards
    groups: dict[str, list[tuple[int, int, dict]]] = {}
    order: list[str] = []
    for card in cards:
        title = _COLLAPSE_PREFIX.sub("", _text(card.get("title"))).strip()
        base, num = hg.split_season_title(title)
        key = (base or title).strip().lower()
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((num, _int(card.get("number_of_episodes"), 0), card))
    keep: set[int] = set()
    for key in order:
        members = groups[key]
        if len(members) < 2:
            keep.add(id(members[0][2]))
            continue
        members.sort(key=lambda item: (item[0], -item[1]))
        keep.add(id(members[0][2]))
    return [card for card in cards if id(card) in keep]


async def search(keyword: str, limit: int | None = None,
                 client: hg.HongguoClient | None = None) -> list[dict]:
    """关键词搜索 -> 飞牛搜索结果卡片；内核异常时返回空列表。"""
    try:
        rows = await _client(client).search(keyword, limit=limit)
    except hg.HongguoError as exc:
        _log.info("红果搜索降级（%s）：%s", _text(keyword), exc)
        return []
    except Exception:  # noqa: BLE001
        _log.warning("红果搜索异常", exc_info=True)
        return []
    cards = [card for card in (search_item(s) for s in rows) if card]
    cards = _collapse_seasons(cards, keyword)
    # 搜过就进简拼索引：用户先用中文搜到《反相之地》，随后 fx / fxzd 就能
    # 直接从本地索引命中，不必再等内核那一次 5~7 秒的冷查询。
    note_cards(cards)
    return cards


# ------------------------------------------------------------ 简拼本地索引
# 内核的首字母搜索是「上游全表模糊查」：冷查询单页要 5~7 秒，一页只回 40 条，
# 目标片还可能排在第 2 页以后；搜索框里等不起，超时后结果被整段丢弃，用户
# 看到的就是「fxzd / fx 什么都搜不到」。
# 因此把红果侧见过的片名按拼音首字母落盘成索引：中文搜索、简拼搜索、榜单、
# 最新、库快照，只要见过一次，后续 fx / fxzd / Fxzd 都能瞬时命中，并且
# 跨进程重启保留（state/hg_pinyin.json）。
_PY_PATH = Path(__file__).resolve().parent.parent / "state" / "hg_pinyin.json"
_PY_LOCK = threading.RLock()
_PY_CARDS: dict[str, dict] = {}          # guid -> 精简卡（可直接回给客户端）
_PY_KEYS: dict[str, str] = {}            # guid -> 首字母（fxzd）
_PY_MAX = 8000
_PY_STATE = {"loaded": False, "dirty": 0, "saved": 0.0}
# 两字母简拼的翻页断点：query -> (时间戳, 下次从哪个 offset 继续)。
_PY_SCAN: dict[str, tuple[float, int]] = {}
_PY_SCAN_TTL = 300.0
# 卡片最小字段集：搜索结果页/TV 端渲染所需字段，多余的（media_stream 等常量、
# 播放态）一律不落盘，控制索引体积。
_PY_KEEP = ("guid", "video_guid", "path", "runtime", "lan", "imdb_id", "trim_id",
            "tv_title", "parent_guid", "parent_title", "title", "type", "genres",
            "poster", "poster_width", "poster_height", "is_favorite", "watched",
            "watched_ts", "vote_average", "media_stream", "release_date",
            "season_number",
            "episode_number", "air_date", "number_of_seasons",
            "number_of_episodes", "local_number_of_seasons",
            "local_number_of_episodes", "status", "overview", "ancestor_guid",
            "ancestor_name", "ancestor_category", "ts", "duration",
            "single_child_guid", "file_name", "can_play", "play_error",
            "play_item_guid")


def _py_key_of(card: Mapping[str, Any] | None) -> str:
    """卡片 -> 首字母（去掉【红果】等前缀标签）。"""
    if not isinstance(card, Mapping):
        return ""
    title = re.sub(r"^【[^】]*】", "", _text(card.get("title")).strip()).strip()
    if not title:
        return ""
    try:
        return pinyinit.initials(title)
    except Exception:  # noqa: BLE001
        return ""


def _py_score(key: str, q: str) -> float:
    pos = key.find(q)
    if pos < 0:
        return -1.0
    if key == q:
        base = 400.0
    elif pos == 0:
        base = 300.0
    else:
        base = 200.0 - min(pos, 40) * 3
    return base - len(key) * 0.2


def _py_put(card: Mapping[str, Any] | None) -> bool:
    """把一张 hg: 卡片并入索引；返回是否新增。"""
    if not isinstance(card, Mapping):
        return False
    guid = _text(card.get("guid"))
    if not guid.startswith("hg:"):
        return False
    key = _py_key_of(card)
    if len(key) < 2:
        return False
    with _PY_LOCK:
        if guid in _PY_CARDS:
            # 命中即刷到队尾，让下面的淘汰近似 LRU（保留近期还在被搜到的片）
            _PY_CARDS[guid] = _PY_CARDS.pop(guid)
            return False
        if len(_PY_CARDS) >= _PY_MAX:
            # 索引满额时淘汰最旧的一条。此前是直接 return False，索引定型后
            # 新片永远进不来，简拼搜索退化成内核 5~7 秒冷查询。
            try:
                _old = next(iter(_PY_CARDS))
            except StopIteration:
                _old = ""
            if _old:
                _PY_CARDS.pop(_old, None)
                _PY_KEYS.pop(_old, None)
        _PY_CARDS[guid] = {k: card.get(k) for k in _PY_KEEP if k in card}
        _PY_KEYS[guid] = key
        _PY_STATE["dirty"] += 1
    return True


def _py_save(force: bool = False) -> None:
    with _PY_LOCK:
        if not _PY_STATE["dirty"]:
            return
        now = time.time()
        if not force and now - float(_PY_STATE["saved"] or 0) < 10.0:
            return
        rows = list(_PY_CARDS.values())
        _PY_STATE["dirty"] = 0
        _PY_STATE["saved"] = now
    try:
        _PY_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _PY_PATH.with_name(_PY_PATH.name + ".tmp")
        tmp.write_text(json.dumps({"v": 1, "cards": rows}, ensure_ascii=False), "utf-8")
        tmp.replace(_PY_PATH)
    except Exception:  # noqa: BLE001
        _log.debug("红果简拼索引落盘失败", exc_info=True)


def _py_load() -> None:
    with _PY_LOCK:
        if _PY_STATE["loaded"]:
            return
        _PY_STATE["loaded"] = True
    try:
        data = json.loads(_PY_PATH.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        data = None
    if isinstance(data, dict):
        for row in data.get("cards") or []:
            _py_put(row)
    # 库快照里已有的片子（进程刚起、索引还是空的时候）直接并进来，
    # 这样第一次打开搜索框就有一批可命的简拼。
    cards: list = []
    try:
        cards.extend(_SRC_AGG.get("rows") or [])
        for st in _SRC_POOLS.values():
            cards.extend(st.get("rows") or [])
    except Exception:  # noqa: BLE001
        pass
    if cards:
        note_cards(cards)


def note_cards(cards: Iterable[Any] | None) -> int:
    """把一批红果卡片并入简拼索引（失败静默，绝不影响主链路）。"""
    added = 0
    try:
        _py_load()
        for card in cards or []:
            try:
                if _py_put(card):
                    added += 1
            except Exception:  # noqa: BLE001
                continue
        if added:
            _py_save()
    except Exception:  # noqa: BLE001
        _log.debug("红果简拼索引写入失败", exc_info=True)
    return added


def pinyin_cards(keyword: str, limit: int = 12) -> list[dict]:
    """本地首字母索引检索：q=fx 命中前缀，q=fxzd 精确命中。"""
    q = _text(keyword).strip().lower()
    if len(q) < 2:
        return []
    _py_load()
    with _PY_LOCK:
        entries = list(_PY_KEYS.items())
        cards = dict(_PY_CARDS)
    ranked: list[tuple[float, int, str, dict]] = []
    for guid, key in entries:
        score = _py_score(key, q)
        if score < 0:
            continue
        card = cards.get(guid)
        if not card:
            continue
        ranked.append((score, len(key), guid, card))
    ranked.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [dict(c) for *_x, c in ranked[:max(1, limit)]]


def pinyin_titles(keyword: str, limit: int = 3) -> list[str]:
    """简拼命中的**片名**（去重、按匹配度排序），给「拿中文名补搜」用。

    上游不认拼音：光拿 gyrq 去问内核，返回的多半是无关条目。先在本机索引里
    把 gyrq 还原成《诡异入侵，当值者异闻录》这样的真名，再用真名去搜在线源
    和短剧，才能把「这一部的全部线路/全部短剧」补齐。
    """
    q = _text(keyword).strip().lower()
    if len(q) < 2:
        return []
    _py_load()
    with _PY_LOCK:
        entries = list(_PY_KEYS.items())
        cards = dict(_PY_CARDS)
    ranked: list[tuple[float, int, str]] = []
    seen: set[str] = set()
    for guid, key in entries:
        score = _py_score(key, q)
        if score < 0:
            continue
        card = cards.get(guid)
        title = _text(card.get("title")).strip() if isinstance(card, Mapping) else ""
        title = re.sub(r"^【[^】]*】", "", title).strip()
        if not title or title in seen:
            continue
        seen.add(title)
        ranked.append((score, len(key), title))
    ranked.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [t for *_x, t in ranked[:max(1, limit)]]


async def search_initials(keyword: str, limit: int = 20, max_pages: int = 3,
                          budget: float = 6.0,
                          client: hg.HongguoClient | None = None) -> list[dict]:
    """红果简拼搜索：fx / fxzd 等。

    两级策略：
    1. 本地首字母索引（pinyin_cards）—— 见过一次的片名瞬时命中，零网络；
    2. 索引没命中时才问内核，且最多 max_pages 页、总预算 budget 秒，
       一旦拿到精确命中立刻停止翻页（内核冷查询单页 5~7 秒，翻多页必然超时）。

    关键点：任何一页的命中都会先并入索引；即使后面某页超时，已拿到的结果
    照常返回——旧实现把结果攒到最后，一次超时就把整段丢掉，才会出现
    「fxzd 明明第一页就是目标，却返回 0 条」。
    """
    q = _text(keyword).strip().lower()
    if len(q) < 2:
        return []
    local = pinyin_cards(q, limit=limit)
    local_keys = [_py_key_of(c) for c in local]
    # 本地只要命中了精确片名或前缀片名就直接返回：内核冷查询单页 5~7 秒，
    # 为了多凑几条把搜索框卡住 8 秒不值得，命中即出比「更全更慢」重要。
    if any(k == q for k in local_keys) or any(k.startswith(q) for k in local_keys):
        return local[:limit]
    deadline = time.monotonic() + max(1.0, float(budget))
    cli = _client(client)
    offset = 0
    # 两字母简拼（fx）在上游不是前缀匹配，目标片常落在第 2 页之后；而冷查询
    # 一页就要 5~7 秒，一次请求翻不了几页。这里按「查询 -> 上次翻到的位置」
    # 记住断点：用户再搜一次就接着往后翻，几轮之内必然扫到，且每轮都在预算内。
    if len(q) == 2:
        prev = _PY_SCAN.get(q)
        if prev and time.time() - prev[0] < _PY_SCAN_TTL:
            offset = max(0, int(prev[1] or 0))
    pages = 0
    ranked: list[tuple[float, int, dict]] = []
    seen: set[str] = {str(c.get("guid") or "") for c in local}
    while pages < max(1, max_pages):
        pages += 1
        left = deadline - time.monotonic()
        if left <= 0.5:
            break
        try:
            # 单页也必须设上限：内核冷查询可能单页就 7~10 秒，不能让它把
            # 路由整体拖过网关/客户端超时。
            rows, has_more, nxt = await asyncio.wait_for(
                cli.search_page(q, offset=offset, limit=40),
                timeout=min(7.5, max(1.0, left)))
        except hg.HongguoError as exc:
            _log.info("红果简拼搜索降级（%s）：%s", q, exc)
            break
        except asyncio.TimeoutError:
            _log.info("红果简拼搜索超时（%s），返回已命中 %d 条", q, len(ranked))
            break
        except Exception:  # noqa: BLE001
            _log.debug("红果简拼搜索异常 q=%s", q, exc_info=True)
            break
        cards: list[dict] = []
        for s in rows:
            title = _text(getattr(s, "title", "")).strip()
            if not title:
                continue
            card = search_item(s)
            if not card:
                continue
            cards.append(card)
        note_cards(cards)
        exact = False
        for card in cards:
            key = _py_key_of(card)
            score = _py_score(key, q)
            if score < 0:
                continue
            guid = _text(card.get("guid"))
            if guid and guid in seen:
                continue
            if guid:
                seen.add(guid)
            ranked.append((score, len(key), card))
            if key == q:
                exact = True
        if exact:
            break
        if not rows or not has_more or nxt <= offset:
            _PY_SCAN.pop(q, None)
            break
        if time.monotonic() >= deadline:
            _log.info("简拼搜索预算用尽，返回已命中 %d 条（q=%s）", len(ranked), q)
            _PY_SCAN[q] = (time.time(), int(nxt))
            if len(_PY_SCAN) > 64:
                for k, _v in sorted(_PY_SCAN.items(), key=lambda kv: kv[1][0])[:16]:
                    _PY_SCAN.pop(k, None)
            break
        offset = nxt
        _PY_SCAN[q] = (time.time(), int(offset))
    ranked.sort(key=lambda x: (-x[0], x[1], _text(x[2].get("title"))))
    merged: list[dict] = [c for c in local]
    merged.extend(c for _s, _n, c in ranked)
    out: list[dict] = []
    seen_g: set[str] = set()
    for c in merged:
        g = _text(c.get("guid"))
        if g and g in seen_g:
            continue
        if g:
            seen_g.add(g)
        out.append(c)
        if len(out) >= max(1, limit):
            break
    # 简拼索引里每一季都是一条独立记录，直接回给搜索页会出现同一部剧好几条；
    # 季关系由详情页（内核 /seasons）负责，列表层按同一套规则合并。
    return _collapse_seasons(out, q)



async def hot(limit: int | None = None, board: str = "recommend",
              client: hg.HongguoClient | None = None,
              timeout: float | None = None) -> list[dict]:
    """热门榜 -> 卡片列表。"""
    try:
        rows = await _client(client).rank(board=board, limit=limit, timeout=timeout)
    except hg.HongguoError as exc:
        _log.info("红果榜单降级：%s", exc)
        return []
    except Exception:  # noqa: BLE001
        _log.warning("红果榜单异常", exc_info=True)
        return []
    cards = [card for card in (search_item(s) for s in rows) if card]
    note_cards(cards)
    return cards


async def latest(limit: int | None = None, genre: str = "short_play",
                 only_today: bool = False,
                 client: hg.HongguoClient | None = None,
                 timeout: float | None = None) -> list[dict]:
    """最新上架 -> 卡片列表。"""
    try:
        rows = await _client(client).latest(genre=genre, only_today=only_today,
                                           limit=limit, timeout=timeout)
    except hg.HongguoError as exc:
        _log.info("红果最新降级：%s", exc)
        return []
    except Exception:  # noqa: BLE001
        _log.warning("红果最新异常", exc_info=True)
        return []
    cards = [card for card in (search_item(s) for s in rows) if card]
    note_cards(cards)
    return cards


# 每个数据源（短剧/漫剧/AI短剧/推荐榜/热播榜/新剧榜）各有一份独立的列表快照与
# 计数缓存，互不干扰；库键即 HG_SOURCES 的短标识。
_SRC_POOLS: dict[str, dict] = {}
_SRC_COUNTS: dict[str, dict] = {}
# 红果短剧库的合并快照：只由「已开启板块」的内容拼成，开关变化即清空
_SRC_AGG: dict = {"ts": 0.0, "rows": [], "sig": "", "ttl": 0.0}
# 每个板块的取数上限：必须覆盖单板块真实总量（短剧约 850 条），否则合并库
# 的 total 是全量、可翻内容却被截断，翻到中后段就空页。快照签名带该值，
# 改大后旧快照会自动失效重建。
#
# 实测（1.4.25，NAS 上直接打内核 /latest）：
#   limit=60   → 25.9s/60 条
#   limit=200  → 0.04s（命中内核缓存）/200 条
#   limit=600  → 60s 网关超时
#   limit=2000 → 51.7s，最后只回 285 条
# 也就是说单板块真实总量只有 ~285 条，而向内核要 2000 会白等 50 秒。
# 取 400 足够覆盖，冷启动一轮从 50s+ 降到秒级。
_POOL_LIMIT = 400
# 聚合快照有效期：全部板块都取到才用长缓存；有板块失败/超时只缓存很短时间，
# 否则一次冷启动的残缺结果会被固化 5 分钟，用户看到的就是「数据变少了」。
_AGG_TTL_FULL = 300.0
# 残缺快照也别 15 秒就重建：一轮 2000 条聚合要 20~35 秒，重建间隔比构建时间还短，
# 库页就会长期处在「一直在转」的状态。两分钟足够等内核自愈。
_AGG_TTL_PARTIAL = 120.0
# 聚合取数并发上限：内核刚起来时同时打 6 个请求极易集体读超时，改成少量并发
_AGG_CONCURRENCY = 3
# 一轮聚合的总时间预算，超出的板块取消后走补试，避免拖死调用方
# 实测内核冷启动单板块要 24 秒（limit=400 回 285 条），20 秒预算会把每一轮都
# 取消掉，库页永远空白 —— 这就是「红果打不开」。预算必须大于冷启动耗时。
_AGG_BUDGET = 45.0
# 冷启动首轮（该板块还没有任何快照）时单请求超时放宽，内核预热较慢
_COLD_TIMEOUT = 40.0
# 一轮聚合（含补试）的硬上限，超时则沿用现有快照，绝不无限变慢
_AGG_TOTAL_BUDGET = 70.0
# 聚合守卫：同一时刻只跑一轮聚合，并发调用共享该 task
_AGG_TASK: dict = {"t": None}
# 快照落盘：内核冷启动/扩展升级后进程内快照必空，而内核 /latest 单次 6~50 秒，
# 于是每次重启后的第一次打开红果库都要几十秒。把上一轮结果存盘、开机即用。
_SNAP_PATH = Path(__file__).resolve().parent.parent / "state" / "hg_pool.json"
_SNAP_LAST: dict = {"t": 0.0}


def restore_snapshot() -> int:
    """开机恢复红果库快照；返回恢复条数（失败静默）。"""
    try:
        raw = _SNAP_PATH.read_text("utf-8")
    except Exception:  # noqa: BLE001
        return 0
    try:
        data = json.loads(raw)
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows:
            return 0
        _SRC_AGG.update({
            "ts": float(data.get("ts") or 0),
            "rows": [r for r in rows if isinstance(r, dict)],
            "sig": str(data.get("sig") or ""),
            "ttl": float(data.get("ttl") or _AGG_TTL_FULL),
        })
        _log.info("红果库快照已从磁盘恢复：%d 条", len(_SRC_AGG["rows"]))
        return len(_SRC_AGG["rows"])
    except Exception:  # noqa: BLE001
        _log.warning("红果库快照恢复失败", exc_info=True)
        return 0


def save_snapshot(force: bool = False) -> None:
    """把当前合并快照落盘（原子写）；失败只记日志，不影响请求。

    渐进发布时每个板块都会调一次，做 8 秒节流避免频繁写盘。
    """
    now = time.time()
    if not force and now - float(_SNAP_LAST.get("t") or 0) < 8.0:
        return
    rows = _SRC_AGG.get("rows") or []
    if not rows:
        return
    try:
        _SNAP_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _SNAP_PATH.with_name(_SNAP_PATH.name + ".tmp")
        tmp.write_text(json.dumps({
            "ts": float(_SRC_AGG.get("ts") or 0),
            "sig": str(_SRC_AGG.get("sig") or ""),
            "ttl": float(_SRC_AGG.get("ttl") or _AGG_TTL_FULL),
            "rows": rows,
        }, ensure_ascii=False), "utf-8")
        tmp.replace(_SNAP_PATH)
        _SNAP_LAST["t"] = now
    except Exception:  # noqa: BLE001
        _log.debug("红果库快照落盘失败", exc_info=True)


def _pool_state(source: str) -> dict:
    key = str(source or "short_play")
    st = _SRC_POOLS.get(key)
    if st is None:
        st = {"ts": 0.0, "rows": []}
        _SRC_POOLS[key] = st
    return st


def cover_rows(source: str = "short_play") -> list:
    """库卡封面用的行：优先该板块池，池空退到合并快照。

    进程刚起时只有 restore_snapshot() 落回来的 _SRC_AGG，各板块 _SRC_POOLS 还是
    空的；此时库卡 poster/posters 直接空着，客户端渲染成胶片占位图（要等用户
    点进库、跑完一轮聚合才补上，表现为「媒体库卡片加载很慢」）。合并快照里
    本来就带 poster，直接拿来做封面，开机就是有图的。
    """
    try:
        rows = list(_pool_state(source).get("rows") or [])
    except Exception:  # noqa: BLE001
        rows = []
    if not rows:
        rows = list(_SRC_AGG.get("rows") or [])
    return rows


def _count_state(source: str) -> dict:
    key = str(source or "short_play")
    st = _SRC_COUNTS.get(key)
    if st is None:
        st = {"ts": 0.0, "n": 0, "busy": False}
        _SRC_COUNTS[key] = st
    return st


async def _refresh_count(source: str = "short_play") -> None:
    """与列表同源：用稳定分页快照计数，保证计数与列表总量一致。"""
    st = _count_state(source)
    if st["busy"]:
        return
    st["busy"] = True
    try:
        rows = await lib_pool(source, limit=200)
        if rows:
            st["n"] = len(rows)
            st["ts"] = time.time()
    finally:
        st["busy"] = False



def note_count(n: int, source: str = "short_play") -> None:
    """列表实取到的条目数回填计数缓存，避免服务内刷新超时导致长期为 0。"""
    try:
        n = int(n or 0)
    except Exception:  # noqa: BLE001
        return
    st = _count_state(source)
    if n > int(st["n"] or 0):
        st["n"] = n
        st["ts"] = time.time()


async def lib_pool(source: str = "short_play", limit: int = _POOL_LIMIT) -> list:
    """单个数据源的稳定分页快照：按板块取数去重，5 分钟缓存，保证翻页一致。"""
    st = _pool_state(source)
    now = time.time()
    cached = st.get("rows") or []
    if cached and now - float(st.get("ts") or 0) < 300:
        st["ok"] = True
        return cached[:limit]
    kind, arg = HG_SOURCE_ARG.get(source, ("genre", "short_play"))
    # 冷启动首轮（尚无任何快照）放宽单请求超时，规避内核预热期的读超时
    tmo = None if cached else _COLD_TIMEOUT
    ok = False
    try:
        if kind == "board":
            part = await hot(limit=limit, board=arg, timeout=tmo)
        else:
            part = await latest(limit=limit, genre=arg, timeout=tmo)
        ok = True
    except Exception:  # noqa: BLE001
        part = []
    out: list = []
    seen: set = set()
    for card in part or []:
        g = str(card.get("guid") or "")
        if g and g not in seen:
            seen.add(g)
            out.append(card)
    st["ok"] = bool(ok and out)
    if out and len(out) >= len(cached):
        # 只增不减：计数刷新等小 limit 调用不能把已经取全的快照砍回 200 条
        st["rows"] = out
        st["ts"] = now
    return (out or cached)[:limit]


async def lib_pool_all(limit: int = _POOL_LIMIT) -> list:
    """红果短剧媒体库的实际内容（带守卫的对外入口）。

    同一时刻只跑一轮聚合，并发调用共享同一轮结果；整轮超过
    _AGG_TOTAL_BUDGET 就沿用现有快照，避免冷启动或内核异常时把
    mediadb 调用拖成几十秒。
    """
    task = _AGG_TASK.get("t")
    if task is None or task.done():
        task = asyncio.ensure_future(_lib_pool_all_guarded(limit=limit))
        _AGG_TASK["t"] = task
    try:
        return await asyncio.wait_for(asyncio.shield(task),
                                      timeout=_AGG_TOTAL_BUDGET + 5.0)
    except Exception:  # noqa: BLE001
        return _SRC_AGG.get("rows") or []


async def lib_pool_fast(limit: int = _POOL_LIMIT, wait: float = 30.0) -> list:
    """库浏览专用：有快照就立刻返回，过期只丢后台刷新，绝不把首屏拖到几十秒。

    以前 item/list 走 lib_pool_all，聚合预算 35 秒、外加逐部补集数 15 秒，
    冷缓存/过期后的第一次打开红果库要等 40~60 秒（网关还会 504）。
    只有「进程刚起、一份快照都没有」时才短暂等待。
    """
    rows = _SRC_AGG.get("rows") or []
    now = time.time()
    # 库浏览一律按 5 分钟保鲜：部分快照原来只有 15 秒 TTL，等于每 15 秒重建一整轮
    # 2000 条聚合（一轮 20~35 秒），库页因此长期卡在「一直在加载」。
    ttl = max(_AGG_TTL_FULL, float(_SRC_AGG.get("ttl") or 0))
    stale = now - float(_SRC_AGG.get("ts") or 0) >= ttl
    if not rows or stale:
        _kick_agg(limit)
    if rows:
        return rows
    task = _AGG_TASK.get("t")
    if task is None:
        return []
    try:
        return await asyncio.wait_for(asyncio.shield(task), timeout=wait)
    except Exception:  # noqa: BLE001
        return _SRC_AGG.get("rows") or []


def _kick_agg(limit: int) -> None:
    """确保后台有一轮聚合在跑（同一时刻只跑一轮）。"""
    task = _AGG_TASK.get("t")
    if task is not None and not task.done():
        return
    try:
        _AGG_TASK["t"] = asyncio.ensure_future(_lib_pool_all_guarded(limit=limit))
    except RuntimeError:
        pass


async def _lib_pool_all_guarded(limit: int = _POOL_LIMIT) -> list:
    """一轮聚合的外壳：限总时长，异常/超时统一回落到现有快照。"""
    try:
        return await asyncio.wait_for(_lib_pool_all_impl(limit=limit),
                                      timeout=_AGG_TOTAL_BUDGET)
    except asyncio.TimeoutError:
        _log.info("红果库聚合超出总预算 %.0f 秒，沿用现有快照", _AGG_TOTAL_BUDGET)
        return _SRC_AGG.get("rows") or []
    except Exception:  # noqa: BLE001
        _log.warning("红果库聚合异常", exc_info=True)
        return _SRC_AGG.get("rows") or []


async def _lib_pool_all_impl(limit: int = _POOL_LIMIT) -> list:
    """红果短剧媒体库的实际内容：已开启板块按「短剧→漫剧→AI短剧→榜单」顺序合并去重。

    limit 是「每个板块」的取数上限；合并结果不截断，交给调用方分页。
    """
    srcs = enabled_sources()
    sig = ",".join(srcs) + f"|{int(limit)}"
    now = time.time()
    ttl = float(_SRC_AGG.get("ttl") or _AGG_TTL_FULL)
    if _SRC_AGG.get("sig") == sig and now - float(_SRC_AGG.get("ts") or 0) < ttl:
        cached = _SRC_AGG.get("rows") or []
        if cached:
            return cached
    if not srcs:
        _SRC_AGG.update({"ts": now, "rows": [], "sig": sig,
                         "ttl": _AGG_TTL_PARTIAL})
        return []

    sem = asyncio.Semaphore(_AGG_CONCURRENCY)
    pub: dict[str, list] = {}

    def _publish() -> None:
        """某个板块一取到就立刻并进快照：库页无需等 6 个板块全部到齐。"""
        merged: list = []
        seen_pub: set = set()
        for s in srcs:
            for card in pub.get(s) or []:
                g = str(card.get("guid") or "")
                if g and g not in seen_pub:
                    seen_pub.add(g)
                    merged.append(card)
        if merged:
            _SRC_AGG.update({"ts": time.time(), "rows": merged, "sig": sig,
                             "ttl": _AGG_TTL_PARTIAL})
            save_snapshot()

    async def _one(src: str) -> list:
        async with sem:
            rows = await lib_pool(src, limit=limit)
        if rows:
            pub[src] = rows
            _publish()
        return rows

    taskmap = {asyncio.ensure_future(_one(s)): s for s in srcs}
    got: dict[str, list] = {}
    done, pending = await asyncio.wait(set(taskmap), timeout=_AGG_BUDGET)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    for task in done:
        try:
            rows = task.result()
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            got[taskmap[task]] = rows
    # 失败/超时的板块串行补试一次：冷启动时把并发齐发改成逐个重试，成功率更高
    # 补试预算从总预算里扣掉首轮实际耗时，至少保留 6 秒，避免首轮差点超时就完全放弃
    deadline = time.monotonic() + max(6.0, _AGG_TOTAL_BUDGET - _AGG_BUDGET)
    for src in [s for s in srcs if s not in got]:
        remain = deadline - time.monotonic()
        if remain <= 2.0:
            break
        try:
            rows = await asyncio.wait_for(lib_pool(src, limit=limit), timeout=remain)
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            got[src] = rows
            pub[src] = rows
            _publish()

    out: list = []
    seen: set = set()
    for src in srcs:
        for card in got.get(src) or []:
            g = str(card.get("guid") or "")
            if g and g not in seen:
                seen.add(g)
                out.append(card)

    complete = len(got) == len(srcs)
    if not complete:
        _log.info("红果库聚合不完整：%d/%d 板块取到数据（缺 %s），%d 秒后重试",
                  len(got), len(srcs),
                  ",".join(s for s in srcs if s not in got) or "-",
                  int(_AGG_TTL_PARTIAL))
        # 残缺结果不覆盖同签名下更完整的旧快照，避免「越刷新越少」
        if _SRC_AGG.get("sig") == sig:
            old_rows = _SRC_AGG.get("rows") or []
            if len(old_rows) > len(out):
                out = old_rows
    _SRC_AGG.update({"ts": time.time(), "rows": out, "sig": sig,
                     "ttl": _AGG_TTL_FULL if complete else _AGG_TTL_PARTIAL})
    if out:
        save_snapshot(force=True)
    return out


async def warmup(limit: int = _POOL_LIMIT, wait: float = 120.0) -> int:
    """内核就绪后按板块串行预热，把冷启动首轮的慢请求挪到后台。

    进程刚起来时内核自身还要加载页面模板与远端缓存，多个板块并发齐发极易
    集体读超时，导致首轮聚合只拿到少数板块的数据。这里先等内核可达，再逐个
    板块取一遍写进快照，等 mediadb 或用户来读时直接命中完整结果。
    """
    deadline = time.monotonic() + max(0.0, wait)
    while time.monotonic() < deadline:
        if not enabled_sources():
            return 0
        try:
            if await upstream_ok(timeout=3.0):
                break
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(2.0)
    else:
        _log.info("红果预热跳过：内核 %.0f 秒内未就绪", wait)
        return len(_SRC_AGG.get("rows") or [])

    srcs = enabled_sources()
    ready = 0
    for src in srcs:
        try:
            rows = await lib_pool(src, limit=limit)
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            ready += 1
        # 串行 + 轻微间隔，避免把刚起来的内核打满
        await asyncio.sleep(0.2)
    # 各板块快照就绪后强制重建一次合并快照：启动早期若有并发聚合写入了残缺结果，
    # 它会按 15 秒 TTL 挡住刷新；这里只把时间戳置零（保留旧 rows 兜底），
    # 重建本身是内存合并，不再打内核
    _SRC_AGG["ts"] = 0.0
    try:
        rows = await lib_pool_all(limit=limit)
    except Exception:  # noqa: BLE001
        rows = _SRC_AGG.get("rows") or []
    _log.info("红果预热完成：%d/%d 板块就绪，合并 %d 条",
              ready, len(srcs), len(rows or []))
    return len(rows or [])


async def lib_count_all() -> int:
    """红果短剧媒体库条目数：优先用现成快照，不再触发一轮聚合。"""
    rows = _SRC_AGG.get("rows") or []
    if rows:
        return len(rows)
    try:
        return len(await lib_pool_fast(wait=1.0))
    except Exception:  # noqa: BLE001
        return 0


async def lib_count(source: str = "short_play", timeout: float = 1.2) -> int:
    """单个数据源虚拟库的条目数（mediadb/sum 用）。

    内核没有该板块总量接口，这里用列表快照条数作为规模量级，5 分钟缓存。
    过期时【不再等】刷新：直接回旧值并丢后台任务，否则每次过期后的第一次
    打开媒体库都要被这 2~4 秒挡住（Web 端是拿 mediadb/sum 之后才拉列表的）。
    只有从来没取到过值（进程刚起）才短暂等一下，避免库卡显示 0。
    """
    st = _count_state(source)
    if time.time() - float(st["ts"] or 0) > 300 and not st["busy"]:
        if int(st["n"] or 0) <= 0:
            try:
                await asyncio.wait_for(_refresh_count(source), timeout=timeout)
            except Exception:  # noqa: BLE001
                _log.info("红果计数首次刷新超时 source=%s 沿用旧值 %s", source, st["n"])
        else:
            try:
                asyncio.get_running_loop().create_task(_refresh_count(source))
            except RuntimeError:
                pass
    return int(st["n"] or 0)
    return int(st["n"] or 0)


async def detail(guid: Any, client: hg.HongguoClient | None = None) -> dict:
    """详情卡片；guid 可以是剧集/单集（单集折叠到剧集取详情）。"""
    ref = hg.parse_guid(guid)
    if ref is None:
        return {}
    try:
        series = await _client(client).series(ref.series_id)
    except hg.HongguoError as exc:
        _log.info("红果详情降级：%s", exc)
        return {}
    except Exception:  # noqa: BLE001
        _log.warning("红果详情异常", exc_info=True)
        return {}
    return detail_item(series)


async def detail_child(guid: Any, client: hg.HongguoClient | None = None) -> dict:
    """季/集 guid 的原生详情卡（GET /item/<季或集 guid>）。

    飞牛 Web 的季页（/v/tv/season/<guid>）和播放页都会先拿这个 guid 的 item
    详情，并按返回的 type 决定页面形态：拿回剧集卡（type=TV）时路由对不上，
    页面直接退回首页——表现就是「点季卡闪回」。这里按 guid 形态回季卡/集卡，
    与官方语义一致。
    """
    ref = hg.parse_guid(guid)
    if ref is None or ref.kind not in ("season", "episode"):
        return {}
    try:
        series = await _client(client).series(ref.series_id)
    except hg.HongguoError as exc:
        _log.info("红果季/集详情降级：%s", exc)
        return {}
    except Exception:  # noqa: BLE001
        _log.warning("红果季/集详情异常", exc_info=True)
        return {}
    if ref.kind == "season":
        return season_item(series, ref.season, full=True)
    return episode_item(
        series, hg.HgEpisode(ref.series_id, ref.episode, f"第{ref.episode}集"))


async def episodes(guid: Any, client: hg.HongguoClient | None = None,
                   ) -> list[dict]:
    """选集卡片；内核异常时按剧集卡上报的集数合成占位集（仍可点播）。"""
    ref = hg.parse_guid(guid)
    if ref is None:
        return []
    cli = _client(client)
    try:
        # 两个内核调用互不依赖，串行会把冷启动的两次上游往返叠加成 2 倍等待
        series, real = await asyncio.gather(
            cli.series(ref.series_id), cli.episodes(ref.series_id))
    except hg.HongguoError as exc:
        _log.info("红果选集降级：%s", exc)
        return []
    except Exception:  # noqa: BLE001
        _log.warning("红果选集异常", exc_info=True)
        return []
    # 季 guid（:gN）拉集要按 N 打标：非 1 的季号不能丢，否则客户端按 parent_guid
    # 归属筛不到任何一集（见 episode_item 的说明）。
    return episode_list(series, real, season=ref.season if ref.kind == "season" else None)


async def seasons(guid: Any, client: hg.HongguoClient | None = None,
                  full: bool = False) -> list[dict]:
    """季列表：多季剧要把每季自己的 series_id 带出来。

    首屏最多等 _SEASON_WAIT 秒（缓存命中立即返回）；超时的那次内核请求不会被
    打断，转后台继续跑，完成后写缓存——第二次打开就是完整的 N 季。这样既不
    会出现「点开红果要转 6 秒」，也不会永远只有 1 季。
    """
    ref = hg.parse_guid(guid)
    if ref is None:
        return []
    cli = _client(client)
    try:
        series = await cli.series(ref.series_id)
    except hg.HongguoError:
        series = None
    except Exception:  # noqa: BLE001
        series = None
    if series is None:
        return []
    rows = await _season_rows(cli, ref.series_id, series.title)
    # 季卡的集数不能信 /seasons 里那个数字：它是内核搜索结果的 episode_cnt，
    # 红果搜索经常给 1（或干脆不给）。报 1 集的季，TV 会把这一季当单片渲染：
    # 没有选集、播放按钮只播第 1 集（1 分 17 秒就没了）。这里对「≤1 集」的季
    # 现查一次它自己的 /episodes 真实条数，并发跑、总预算 1.6s，查不到就保持原值。
    _need = [r for r in (rows or []) if isinstance(r, dict)
             and _int(r.get("episodes") or r.get("episode_cnt"), 0) <= 1
             and _text(r.get("series_id"))]
    if _need:
        try:
            await asyncio.wait_for(
                asyncio.gather(*[_season_real_count(cli, r) for r in _need]),
                timeout=1.6)
        except Exception:  # noqa: BLE001
            _log.debug("季集数补查超时", exc_info=True)
    return season_list(series, rows, full=full)


_SEASON_CNT_TTL = 600.0
_SEASON_CNT_CACHE: dict[str, tuple[float, int]] = {}


async def _season_real_count(cli: "hg.HongguoClient", row: dict) -> None:
    """把某一季的真实集数写回季行（缓存 10 分钟，失败静默）。"""
    sid = _text(row.get("series_id"))
    if not sid:
        return
    hit = _SEASON_CNT_CACHE.get(sid)
    if hit and time.time() - hit[0] < _SEASON_CNT_TTL and hit[1] > 0:
        row["episodes"] = hit[1]
        return
    try:
        got = await cli.series(sid)
    except Exception:  # noqa: BLE001
        return
    total = _int(getattr(got, "total", 0), 0)
    if total > 0:
        _SEASON_CNT_CACHE[sid] = (time.time(), total)
        row["episodes"] = total


_SEASON_WAIT = 0.9
_SEASON_TTL = 300.0
_SEASON_ROWS_CACHE: dict[str, tuple[float, list]] = {}
_SEASON_ROWS_INFLIGHT: set[str] = set()


def _season_fresh(ts: float) -> bool:
    return time.time() - ts < _SEASON_TTL


async def _season_rows(cli: "hg.HongguoClient", series_id: Any,
                       title: str = "") -> list:
    """取季列表：命中缓存秒回；否则最多等 _SEASON_WAIT 秒，超时转后台。"""
    key = str(series_id)
    hit = _SEASON_ROWS_CACHE.get(key)
    if hit and _season_fresh(hit[0]):
        return hit[1]
    if key in _SEASON_ROWS_INFLIGHT:
        return []
    task = asyncio.ensure_future(_warm_seasons(cli, series_id, title))
    try:
        await asyncio.wait_for(asyncio.shield(task), _SEASON_WAIT)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        pass
    except Exception:  # noqa: BLE001
        pass
    hit = _SEASON_ROWS_CACHE.get(key)
    return hit[1] if hit and _season_fresh(hit[0]) else []


async def _warm_seasons(cli: "hg.HongguoClient", series_id: Any,
                        title: str = "") -> None:
    """把内核 /seasons 拉进缓存（带剧名，省内核一次 /episodes 回源）。"""
    key = str(series_id)
    hit = _SEASON_ROWS_CACHE.get(key)
    if hit and _season_fresh(hit[0]):
        return
    if key in _SEASON_ROWS_INFLIGHT:
        return
    _SEASON_ROWS_INFLIGHT.add(key)
    try:
        rows = await cli.seasons(series_id, title)
        _SEASON_ROWS_CACHE[key] = (time.time(), list(rows or []))
    except Exception:  # noqa: BLE001
        pass
    finally:
        _SEASON_ROWS_INFLIGHT.discard(key)



async def stream(guid: Any, client: hg.HongguoClient | None = None,
                 quality: str = "", delivery: str = "hls",
                 transcode: bool | None = None) -> dict:
    """stream/list 负载；集号可由 guid 直接反解，无需再查内核。

    delivery：转码后怎么交给客户端。`hls` 是直播式清单（一路追着转），
    `mp4` 是整集转完再给一个普通 MP4 —— 不认直播清单的老播放器用后者。
    transcode：这台设备这次是否真的转码（见 stream_list）。
    """
    ref = hg.parse_guid(guid)
    if ref is None:
        return {"files": [], "video_streams": [], "audio_streams": [],
                "subtitle_streams": []}
    if ref.kind == "episode":
        series = hg.HgSeries(ref.series_id, "")
        return stream_list(series, hg.HgEpisode(ref.series_id, ref.episode),
                           quality, delivery, transcode)
    return stream_list(hg.HgSeries(ref.series_id, ""), None, quality, delivery,
                       transcode)


_DUR_CACHE: dict[str, tuple[float, float]] = {}

# 「实测到的真实时长」（guid -> (记下的时间, 秒)）。
#
# 播放器载荷里的 item.duration 必须是真的：老盒子按这个数画进度条、也按它
# 判断「这一集播完了」，写小了（上游给 0，或者把 133 秒写成 2 分钟）就会
# 播两秒自动跳下一集 —— 转码清单再正确也拦不住。所以转发层一旦实测到真值
# （ffmpeg 读源容器头），就记在这里，之后同集的载荷一律用这个数。
_TRUSTED_DUR: dict[str, tuple[float, float]] = {}
_TRUSTED_TTL = 3600.0


def note_duration(guid: Any, seconds: Any) -> float:
    """记下这一集实测到的真实时长（秒）。不合理就不记，返回 0。"""
    key = _text(guid)
    secs = hg.sane_seconds(seconds)
    if not key or secs <= 0:
        return 0.0
    _TRUSTED_DUR[key] = (time.time(), secs)
    return secs


def known_duration(guid: Any) -> float:
    """之前实测过的真实时长；没测过/过期返回 0。"""
    key = _text(guid)
    hit = _TRUSTED_DUR.get(key)
    if not hit:
        return 0.0
    if time.time() - hit[0] > _TRUSTED_TTL:
        _TRUSTED_DUR.pop(key, None)
        return 0.0
    return hit[1]


def item_duration(guid: Any, ep: Any = None) -> int:
    """下发给播放器的时长：实测优先，其次入口已归一过的元数据，都没有给 0。

    给 0 是安全的（播放器当「未知」，按实际流长播）；给一个偏小的错数字才是
    致命的（播放器照着它收尾）。
    """
    secs = known_duration(guid)
    if secs <= 0:
        secs = hg.sane_seconds(getattr(ep, "duration", 0) or 0)
    return int(round(secs)) if secs > 0 else 0


async def duration_of(guid: Any) -> float:
    """这一集的时长（秒），拿不到返回 0。

    用途很具体：转码清单要「一次性声明整集有多少片」。不声明时只能给 EVENT
    清单，而老播放器读完当前几片就判播完（秒切下一集）；声明成 VOD 之后，
    播放器知道这一集有多长，会按片顺序取到底。
    """
    ref = hg.parse_guid(guid)
    if ref is None:
        return 0.0
    trust = known_duration(guid)      # 实测过就直接用，别再去问内核
    if trust > 0:
        return trust
    ep_no = ref.episode or 1
    key = f"{ref.series_id}:{ep_no}"
    now = time.time()
    hit = _DUR_CACHE.get(key)
    if hit and now - hit[0] < 900:
        return hit[1]
    try:
        series = await _client().series(ref.series_id)
    except Exception:  # noqa: BLE001
        return 0.0
    ep = None
    for cand in (getattr(series, "episodes", None) or []):
        if cand.episode == ep_no:
            ep = cand
            break
    secs = hg.sane_seconds(getattr(ep, "duration", 0) or 0) if ep is not None else 0.0
    _DUR_CACHE[key] = (now, secs)
    return secs


async def play(guid: Any, client: hg.HongguoClient | None = None,
               season: int | None = None) -> dict:
    """play/info 负载；剧集级会带上第 1 集信息以便续播。season 见 play_info。"""
    ref = hg.parse_guid(guid)
    if ref is None:
        return {}
    series = None
    if ref.kind == "series":
        try:
            series = await _client(client).series(ref.series_id)
        except hg.HongguoError:
            series = None
    if series is None:
        series = hg.HgSeries(ref.series_id, "")
    if ref.kind == "episode":
        return play_info(series, hg.HgEpisode(ref.series_id, ref.episode),
                         season=season)
    return play_info(series, season=season)


# ---------------------------------------------------------------- 运行状态
# 与社区 hongguo-ext 后台「运行状态」四格对应的真实取值：本包接管的是飞牛影视
# 自己的 socket（SELF_SOCK），向上游转发到官方后端 socket（UPSTREAM_SOCK），
# 内嵌后端则是红果内核的 loopback 地址。
TAKEOVER_SOCK = os.environ.get("FNM_SELF_SOCK", "/var/run/trim_media.sock")
REAL_SOCK = os.environ.get("FNMEDIA_UPSTREAM_SOCK", "/var/run/trim_media_upstream.sock")


async def upstream_ok(timeout: float = 2.0) -> bool:
    """官方影视后端是否仍在接管层上游响应（管理台「影视」健康灯）。"""
    if not os.path.exists(REAL_SOCK):
        return False
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(REAL_SOCK), timeout)
        writer.write(b"GET / HTTP/1.0\r\nHost: fnmedia.upstream\r\n\r\n")
        await asyncio.wait_for(writer.drain(), timeout)
        head = await asyncio.wait_for(reader.readline(), timeout)
        return head.startswith(b"HTTP/")
    except Exception:  # noqa: BLE001
        return False
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


async def status(client: hg.HongguoClient | None = None) -> dict:
    """扩展状态：开关、内核地址、可达性、库信息（供 /v/api/ext/hongguo/status）。"""
    cli = _client(client)
    try:
        snapshot = await cli.status()
    except Exception:  # noqa: BLE001
        snapshot = {"enabled": cli.settings.enabled, "base_url": cli.base_url,
                    "reachable": False, "latency_ms": -1}
    st = getattr(cli, "settings", None)
    if st is not None:
        # 管理台「接管设置」需要用到的实时参数，避免前端再猜默认值
        snapshot.setdefault("port", int(getattr(st, "port", 0) or 0))
        snapshot.setdefault("quality", str(getattr(st, "quality", "") or ""))
        snapshot["search_limit"] = int(getattr(st, "search_limit", 20) or 20)
        snapshot["page_size"] = max(1, int(getattr(st, "page_size", 10) or 10))
        snapshot["cover_proxy"] = bool(getattr(st, "cover_proxy", True))
        snapshot["cache_ttl"] = float(getattr(st, "cache_ttl", 0.0) or 0.0)
    # Node 运行时不再随包内置：把解析结果暴露给管理台，缺失/来源异常时
    # 用户能直接看到"用的是哪个 node"，而不是只看到内核不可达。
    try:
        snapshot["node"] = hg.node_runtime_info(st)
    except Exception:  # noqa: BLE001 - 状态接口不因诊断信息失败
        snapshot["node"] = {"node_bin": "", "node_version": "",
                            "node_source": "unknown", "node_ready": False}
    snapshot.update({
        "library": {"key": LIB_KEY, "guid": LIB_GUID, "title": lib_title(),
                    "icon": lib_icon(), "cover": _lib_cover()},
        # 数据源（板块）清单：管理台按此顺序渲染；点击只控制该板块内容在
        # 「红果短剧」这一个媒体库里显不显示，不新增媒体库、不做分类。
        "data_sources": source_list(),
        "media_prefix": MEDIA_PREFIX,
        "qualities": list(QUALITY_CHAIN),
        # 与社区 hongguo-ext 后台「运行状态」四格一一对应的真实取值
        "takeover_socket": TAKEOVER_SOCK,
        "real_socket": REAL_SOCK,
        "backend_base": cli.base_url,
        "backend_ok": bool(snapshot.get("reachable")),
        "upstream_ok": await upstream_ok(),
    })
    return snapshot


def dedupe_key(title: Any) -> str:
    """标题归一化键：去标签/空白/标点，用于在线资源与红果之间的去重。"""
    text = _text(title)
    text = re.sub(r"【[^】]*】", "", text)
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = re.sub(r"[（(][^）)]*[）)]", "", text)
    text = re.sub(r"[\s·:：,，.。!！?？'\"“”‘’\-—_/|]+", "", text)
    return text.lower()


async def merge_search(keyword: str, rows: Iterable[Mapping[str, Any]] | None,
                       limit: int | None = None,
                       client: hg.HongguoClient | None = None,
                       ) -> list[dict]:
    """把红果结果并入在线资源搜索结果（单一接管层的合并出口）。

    规则：在线资源结果整体保留且顺序不变；红果卡片按标题去重后追加在其后
    （同名标题视为同一部剧，避免搜索页出现两条一样的条目）；limit 只约束
    红果追加部分占用的余量，不裁剪既有在线结果。
    """
    base = [r for r in (rows or []) if isinstance(r, Mapping)]
    out: list[dict] = [dict(r) for r in base]
    seen = {dedupe_key(r.get("title")) for r in base if dedupe_key(r.get("title"))}
    remaining = None
    if limit is not None:
        remaining = max(0, _int(limit, 0) - len(out))
        if remaining <= 0:
            return out
    cards = await search(keyword, limit=remaining or None, client=client)
    for card in cards:
        key = dedupe_key(card.get("title"))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(card)
        if remaining is not None:
            remaining -= 1
            if remaining <= 0:
                break
    return out


# ---------------------------------------------------------------- 扩展接口


_EXT_PREFIX = "/v/api/ext/hongguo"


def _norm_path(path: str) -> str:
    text = _text(path).split("?", 1)[0]
    while len(text) > 1 and text.endswith("/"):
        text = text[:-1]
    return text


def _qs(query: Any, key: str, default: str = "") -> str:
    if isinstance(query, Mapping):
        return _text(query.get(key), default)
    if isinstance(query, str):
        parsed = parse_qs(query.lstrip("?"))
        values = parsed.get(key) or []
        return _text(values[0], default) if values else default
    return default


def _pick_str(source: Any, *keys: str) -> str:
    if not isinstance(source, Mapping):
        return ""
    for key in keys:
        value = _text(source.get(key))
        if value:
            return value
    return ""


async def dispatch(method: str, path: str, query: Any = None, body: Any = None,
                   client: hg.HongguoClient | None = None) -> dict | None:
    """红果扩展接口的纯逻辑分派；不归本模块的路径返回 None。

    app.py 下一轮只需：
        data = await hginject.dispatch(method, path, query, body)
        if data is not None: return data
    就完成接入，不必在 app.py 里再写红果业务分支。
    """
    target = _norm_path(path)
    if not target.startswith(_EXT_PREFIX):
        return None
    route = target[len(_EXT_PREFIX):] or "/"
    verb = _text(method, "GET").upper()
    cli = _client(client)

    if route == "/status" and verb == "GET":
        return {"code": 0, "data": await status(cli)}

    if route == "/hot" and verb == "GET":
        limit = _int(_qs(query, "limit", "20"), 20)
        board = _qs(query, "board", "recommend") or "recommend"
        rows = await hot(limit=limit, board=board, client=cli)
        return {"code": 0, "data": {"list": rows, "total": len(rows),
                                    "board": board}}

    if route == "/latest" and verb == "GET":
        limit = _int(_qs(query, "limit", "20"), 20)
        rows = await latest(limit=limit, client=cli)
        return {"code": 0, "data": {"list": rows, "total": len(rows)}}

    if route == "/search" and verb in ("GET", "POST"):
        keyword = _qs(query, "q") or _pick_str(body, "q", "keyword", "kw")
        limit = _int(_qs(query, "limit", "0"), 0) \
            or _int(_pick_str(body, "limit"), 0) or None
        rows = await search(keyword, limit=limit, client=cli)
        return {"code": 0, "data": {"list": rows, "total": len(rows),
                                    "q": keyword}}

    if route == "/series" and verb == "GET":
        guid = _qs(query, "guid") or _qs(query, "series_id")
        if not _qs(query, "guid"):
            sid = _qs(query, "series_id")
            guid = hg.series_guid(sid) if sid else ""
        return {"code": 0, "data": await detail(guid, client=cli)}

    if route == "/episodes" and verb == "GET":
        guid = _qs(query, "guid") or (
            hg.series_guid(_qs(query, "series_id"))
            if _qs(query, "series_id") else "")
        rows = await episodes(guid, client=cli)
        return {"code": 0, "data": {"list": rows, "total": len(rows)}}

    if route == "/relay" and verb == "GET":
        spec = relay_of(_qs(query, "guid") or _qs(query, "media_guid"),
                        _qs(query, "quality"))
        if spec is None:
            return {"code": 1, "msg": "不是红果 guid"}
        data = spec.to_dict()
        data["kernel_url"] = spec.kernel_url(cli.base_url)
        data["headers"] = await relay_headers(cli)
        return {"code": 0, "data": data}

    if route == "/cache/clear" and verb in ("POST", "GET"):
        return {"code": 0, "data": {"cleared": cli.clear_cache()}}

    # 数据源板块开关：只控制「红果短剧」这一个库里显不显示该板块内容
    if route in ("/sources", "/sources/set") and verb in ("GET", "POST"):
        if verb == "POST" and body is not None:
            src = _pick_str(body, "source", "id")
            on = body.get("on", body.get("enabled", True))
            if isinstance(on, str):
                on = on.strip().lower() not in ("0", "false", "off", "no", "")
            if src:
                set_source_on(src, bool(on))
        return {"code": 0, "data": {"enabled": enabled_sources(),
                                    "sources": source_list()}}

    return {"code": 1, "msg": f"未知的红果扩展接口：{route}"}


__all__ = [
    "HG_TAG", "LIB_KEY", "LIB_GUID", "LIB_TITLE", "ANCESTOR_NAME",
    "HG_SOURCES", "HG_SOURCE_LABEL", "HG_SOURCE_ARG", "source_guid",
    "source_key", "source_of", "source_label", "source_list",
    "enabled_sources", "set_source_on", "lib_pool_all", "lib_count_all",
    "LIB_ICON", "DEFAULT_LIB_NAME", "DEFAULT_LIB_TITLE", "lib_title",
    "build_lib_title",
    "MEDIA_PREFIX", "CARD_STATUS", "QUALITY_CHAIN", "Relay",
    "owns", "is_hongguo", "brief_of", "full_date", "poster", "backdrop",
    "episode_count", "is_tv", "fnos_type",
    "library_card", "search_item", "detail_item", "season_item", "season_list",
    "episode_item", "episodes_of", "episode_list", "qualities",
    "stream_list", "play_info", "play_config", "history_item",
    "media_path", "parse_media_path", "relay_of", "relay_headers",
    "search", "hot", "latest", "detail", "episodes", "seasons", "stream",
    "play", "status", "merge_search", "dedupe_key", "dispatch",
    "quote", "urlencode",
]
