#!/usr/bin/env python3
"""movie-ext（影视扩展）主代理（FastAPI）。

链路：nginx(/v) -> 本代理(UDS) -> trim-media 官方后端(upstream UDS)
策略：
  - 搜索 GET /v/api/v1/search/list   透传本地结果 + 追加在线资源
  - 详情 GET /v/api/v1/item/<guid>   在线 guid 返回伪造详情
  - 播放 POST /play/info、GET /stream/list、POST /stream、POST /play/play
                                     在线 guid/media_guid 返回伪造链路
  - 流   GET /v/media/online/<mg>/*  HLS 代理（重写 m3u8 分片/密钥）
  - 海报 GET /v/online/poster        外站海报同源代理
  - 其余全部原样透传官方后端
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import signal
import re
import struct
import unicodedata
import threading
import time
import urllib.parse
import zlib
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import (HTMLResponse, JSONResponse, RedirectResponse,
                               StreamingResponse, FileResponse)

import features
import netutil
import providers
import sourcehealth
import hls_short
import linepredict
import t4
from t4_service import T4Service
from t4_media import T4Media
import t4_metadata
from t4_browser import T4Browser, LIB_GUID as T4_LIB_GUID, LIB_TITLE as T4_LIB_TITLE
import client as clientmod
import live as livemod
import inject as inj
import config as cfgmod
from config import config
import pinyinit
import vlibs
import libsync
import customlibs
import fnusers
import hot as hotmod
from hot import hot_cache
import charts as chartmod
from charts import chart_cache
import chartbind
import catalog as catalogmod
from catalog import catalog
import history as histmod
from history import history
import marks as marksmod
from marks import marks
import updater
import kernel_updater
import hgtrans
from store import (store, make_guid, media_guid, video_guid, is_online_guid,
                   season_guid, episode_guid, ep_media_guid, ep_video_guid)

# T4 运行时【懒加载】：导入期保持 None，绝不构造重型对象（T4Browser.__init__ 会读
# 节点状态文件并创建 asyncio.Semaphore，导入期构造既做磁盘 I/O 又有事件循环风险）。
# 仅当确实存在已启用的 T4 源、相关路由被调用时才按需创建，未启用 T4 时零开销，也保证
# CMS 共存契约：普通 CMS 请求路径永远不会实例化 T4 运行时。
t4_service = None
t4_media = None
t4_browser = None


def _get_t4_service():
    global t4_service
    if t4_service is None:
        t4_service = T4Service(store, config)
    return t4_service


def _get_t4_media():
    global t4_media
    if t4_media is None:
        t4_media = T4Media()
    return t4_media


def _get_t4_browser():
    global t4_browser
    if t4_browser is None:
        t4_browser = T4Browser(store, config)
    return t4_browser


def _t4_sources():
    if not config.get().get("t4_library_enabled", True):
        return []
    return [s for s in config.enabled_sources() if s.get("kind") == "t4"]


def _t4_node(guid):
    if not guid:
        return None
    if t4_browser is not None:
        return t4_browser.node(guid)
    # 尚未构造浏览器：仅当确实启用了 T4 源时才创建，避免普通 CMS 路径误实例化
    if not any(s.get("kind") == "t4" for s in config.enabled_sources()):
        return None
    return _get_t4_browser().node(guid)


UPSTREAM_SOCK = os.environ.get("FNMEDIA_UPSTREAM_SOCK",
                               "/var/run/trim_media_upstream.sock")
# 本服务自调用：网盘原画/转码播放地址、HLS 探测/改写等需要把根相对地址绝对化后
# 由本机再请求一次。默认走本应用接管的 unix socket（SELF_SOCK），与 nginx 对外
# 端口完全解耦——用户把飞牛影视改成任意非标准端口都不影响自调用（全端口兼容）。
# 仅当显式设置 FNM_SELF_BASE（TCP 回环基址）时才退回旧的 nginx TCP 自调用。
SELF_SOCK = os.environ.get("FNM_SELF_SOCK", "/var/run/trim_media.sock")
SELF_BASE = os.environ.get("FNM_SELF_BASE", "http://fnmedia.self")
_SELF_UDS = not os.environ.get("FNM_SELF_BASE")
ONLINE_PREFIX = "/v/media/online"


def _self_url(url: str) -> str:
    """把本服务根相对地址绝对化为自调用地址；外站绝对地址原样返回。"""
    if url.startswith("/"):
        return SELF_BASE.rstrip("/") + url
    return url


def _is_self_url(url: str) -> bool:
    """是否本服务自调用地址（_self_url 产物）。外站地址返回 False。"""
    return isinstance(url, str) and url.startswith(SELF_BASE.rstrip("/") + "/")


def _self_or(client, req: Request, url: str):
    """自调用地址改走 unix socket 客户端（端口无关）；外站地址用原客户端。

    显式配置 FNM_SELF_BASE 时保持 TCP 回环（_SELF_UDS=False），原样走原客户端。
    """
    if _SELF_UDS and _is_self_url(url):
        return self_client(req)
    return client
_search_cache: dict[str, tuple[float, list]] = {}
_search_inflight: dict[str, asyncio.Future] = {}
CACHE_TTL = 120
# 绑定聚合缓存池：同一(片名·是否快源·是否含T4)在 TTL 内复用聚合后的 briefs，
# 榜单绑定 / 播放回源 / 搜索等多次调用同一片名时不重复扇出所有源。
# 注意：缓存的是 remember_merged 之后的 brief（含线路），命中即等价一次完整聚合。
_AGG_CACHE: dict[str, tuple[float, list]] = {}
_AGG_INFLIGHT: dict[str, asyncio.Future] = {}
AGG_CACHE_TTL = 180
# [p15] 空聚合结果只缓存 20s。全源同批超时/无片时若按 180s 缓存空列表，用户重试
# 也拿不到结果（要等 3 分钟），短 TTL 让下一次重试能真正重新扇出一次。
_AGG_EMPTY_TTL = 20.0
_AGG_CACHE_MAX = 800
T4_STREAM_READY_BUDGET = 8.0
# 在线热门按内容拆成 4 个虚拟媒体库。guid 由固定串 md5 派生，保持稳定。
HOT_CATEGORIES = [
    ("movie",   "🌐在线电影", "Movie"),
    ("tv",      "🌐在线剧集", "TV"),
    ("anime",   "🌐在线动漫", "Mix"),
    ("variety", "🌐在线综艺", "Mix"),
]
HOT_LIB_GUIDS: dict[str, str] = {
    "movie":   "f4f27c311388d90f658670995a7fddb8",
    "tv":      "2a6937a71b652ea061a68456a72e69a8",
    "anime":   "5036a366ecfc047b4732b6bc2a39c3d8",
    "variety": "61d5d026ae7390a9f333b5d3a43ef5ff",
}
HOT_GUID_CAT = {g: c for c, g in HOT_LIB_GUIDS.items()}
# 兼容历史单库 guid：旧链接/旧缓存仍可打开，映射到剧集库。
HOT_LEGACY_GUID = "a110c1a0b1a04000900010000000f001"
HOT_DEFAULT_TITLE = "🌐在线热门"

# 真实榜单虚拟媒体库（方案 B：豆瓣周榜/推荐做展示，点击时按需搜源解析播放）。
CHART_LIB_GUIDS: dict[str, str] = {
    "movie":   "0b10d767319eb8cab9d99373ede48d0a",
    "tv":      "9e75c8f2616bd01851911eea649db367",
    "anime":   "18372cada44b72c305343c2bfcc026f0",
    "variety": "cb606d5f699560c630c97f7acc84f75b",
}
CHART_GUID_CAT = {g: c for c, g in CHART_LIB_GUIDS.items()}
# chart guid -> 已解析（挂载到 store）的可播放 brief
_chart_resolved: dict[str, dict] = {}
_chart_resolving: dict[str, asyncio.Future] = {}
# 秒进播放页时，榜单片可能尚未绑定；暂记 media_guid -> chart guid，
# 让播放页内的 stream/play/HLS 请求能找到同一个后台绑定任务，而不是漏给官方后端。
_PENDING_MEDIA_CHART: dict[str, str] = {}
# 已确认暂无可播源的榜单片：短时间内不要反复全网搜索（TTL 10 分钟）。
_CHART_FAILED_TS: dict[str, float] = {}
_CHART_FAILED_TTL = 10 * 60
# 快源未命中、慢源兜底仍在进行时的短冷却（秒）：避免反复压源站，但不把播放页锁死。
_CHART_FAST_MISS_TTL = 45.0
# 榜单绑定的聚合候选窗口：比全局搜索的 12 宽，避免兜底热榜长剧挤掉同名真片。
_CHART_BIND_MAXN = 60
# 失败等级：""=快源未命中(短冷却,慢源兜底中) / "dead"=快源+全源均确认无源(长冷却)
_CHART_FAIL_LEVEL: dict[str, str] = {}
# 已确认「全网没有正片」的榜单 guid -> 确认时间（秒）。热门库列表据此收起这类
# 条目（未上映片、只有预告的片），过期后自动放回来重试，避免长期误伤新上架的片。
_CHART_NO_SOURCE: dict[str, float] = {}
_CHART_NO_SOURCE_TTL = 6 * 3600.0
# 正在跑“慢源兜底”的榜单 guid，避免对同一卡片重复起全源搜索
_CHART_SLOW_RUNNING: set[str] = set()
# 浏览热门库时的后台预解析并发上限（仅限流预取，播放触发的解析不限流）
_CHART_PREFETCH_SEM: "asyncio.Semaphore | None" = None


def _chart_cooldown_left(guid: str) -> float:
    """剩余冷却秒数：dead（快源+全源均无）按长 TTL，快源未命中按短 TTL。<=0 可重试。"""
    ts = _CHART_FAILED_TS.get(guid, 0)
    if not ts:
        return 0.0
    ttl = _CHART_FAILED_TTL if _CHART_FAIL_LEVEL.get(guid) == "dead" \
        else _CHART_FAST_MISS_TTL
    return ttl - (time.time() - ts)


def _chart_prefetch_sem() -> asyncio.Semaphore:
    global _CHART_PREFETCH_SEM
    if _CHART_PREFETCH_SEM is None:
        _CHART_PREFETCH_SEM = asyncio.Semaphore(6)
    return _CHART_PREFETCH_SEM


# 二级目录“全源兜底”必须真的等完全部源：普通聚合搜索为了首屏速度，会在
# 0.8s 且已有 15 条模糊结果时取消在途慢源；而冷片绑定恰恰经常只有慢源才有
# 精确同名结果，提前取消会让页面永久显示“无资源”。这里用一个不可能达到的
# 结果阈值关闭早停，只受显式 soft_timeout 约束。
_FULL_SEARCH_EARLY_RESULTS = 10 ** 9
# 二级目录绑定的全局并发闸门。媒体库快速翻页/连点会同时触发多个冷片绑定，
# 每个绑定又会扇出全部资源站；不设上限时会把扩展进程/网关压到 501/502，
# 表现为“有的片有线路、有的片没有”。6 路足以覆盖首屏，且远低于压垮网关的
# 并发量。播放链路不经过此闸门。
_FOLDER_BIND_SEM: "asyncio.Semaphore | None" = None
_FOLDER_BIND_TASK: dict[str, asyncio.Task] = {}
_FOLDER_BIND_GEN: dict[str, int] = {}


def _folder_bind_sem() -> asyncio.Semaphore:
    global _FOLDER_BIND_SEM
    if _FOLDER_BIND_SEM is None:
        _FOLDER_BIND_SEM = asyncio.Semaphore(6)
    return _FOLDER_BIND_SEM


def _full_search_kwargs(budget: float) -> dict:
    """关闭早停的全源搜索参数；budget 同时作为软超时与最小等待。

    单次兜底最多等 20s：冷片已用掉快源阶段约 5s，总等待仍落在 25s
    客户端窗口内；再长的源交给后台补线与下次进入，避免单个请求拖死。
    """
    budget = min(20.0, max(6.0, float(budget)))
    return {"soft_timeout": budget, "refresh": True,
            "early_min_wait": budget,
            "early_min_results": _FULL_SEARCH_EARLY_RESULTS}

# 海量分类片库（方案 C：按资源站分类深翻，每类数千部，无限滚动）。
CATALOG_LIB_GUIDS: dict[str, str] = {
    "movie":   "e91dd7347a49dbd874fb8a0e78ad7ad7",
    "tv":      "196381f891d66a4de32f9032e8f244f3",
    "anime":   "97fc49015edcb20cc423658401711b6c",
    "variety": "cfff30730cffca2d1357e0c2b52fc2f5",
}
CATALOG_GUID_CAT = {g: c for c, g in CATALOG_LIB_GUIDS.items()}

# —— 单源独立媒体库：每个启用 standalone 的源生成一张库卡片 ——
_STANDALONE_PREFIX = "fnmedia-standalone:"


def standalone_lib_guid(source_id: str) -> str:
    return hashlib.md5((_STANDALONE_PREFIX + source_id).encode()).hexdigest()


def standalone_source_of(lib_guid: str) -> str | None:
    """库 guid 反查 source_id；非独立库返回 None。"""
    if not lib_guid:
        return None
    for s in config.all_sources():
        if standalone_lib_guid(s["id"]) == lib_guid:
            return s["id"]
    return None


def standalone_sources_active() -> list[dict]:
    return [s for s in config.enabled_sources() if s.get("standalone")]


def _vkey_for_guid(guid: str) -> str | None:
    """虚拟库 guid → 稳定库键（含动态库现场反查）；非虚拟库返回 None。"""
    if not guid:
        return None
    if _t4_node(guid):
        return vlibs.K_T4
    k = vlibs.key_of_guid(guid)
    if k:
        return k
    # 自建「影视分类」库：guid 由 id 派生，需经配置反查并顺带注册进程内索引
    _cl = customlibs.get(guid)
    if _cl:
        return vlibs.make_key(vlibs.K_CUSTOM, _cl["id"])
    sid = standalone_source_of(guid)
    if sid:
        return vlibs.make_key(vlibs.K_STANDALONE, sid)
    return None


def _viewer_can_open_lib(request: Request, guid: str) -> bool:
    """当前账号是否允许打开该虚拟库（隐藏/无权限返回 False）。非虚拟库恒 True。"""
    key = _vkey_for_guid(guid)
    if not key:
        return True
    return vlibs.account_can_see(fnusers.resolve(request), key)



def standalone_lib_name(src: dict) -> str:
    base = "📡" + (src.get("name") or src.get("id") or "")
    return base






def charts_enabled() -> bool:
    return bool(config.get().get("hot_library_enabled", True))


def catalog_enabled() -> bool:
    """海量四库独立开关（与热门榜单互不影响）。"""
    return bool(config.get().get("catalog_library_enabled", True))


def any_virtual_lib_enabled() -> bool:
    if charts_enabled() or catalog_enabled() or _t4_sources():
        return True
    if customlibs.any_enabled():
        return True
    return _hg_on()


# ------------------------------------------------------- 自建「影视分类」虚拟库
# 管理台「新建」= 先选影视分类 + 在线来源，再落一张独立库卡。库 guid 独立（可
# 自定义名称、可单独隐藏/排序），但浏览链路不复制：请求时把 guid 重映射到内建
# 榜单库 (chart) 或海量库 (catalog)，只在返回体上换标题。

def _cl_target_guid(lib: dict) -> str:
    if lib.get("mode") == "catalog":
        return CATALOG_LIB_GUIDS.get(lib.get("cat"), "")
    return CHART_LIB_GUIDS.get(lib.get("cat"), "")


def _cl_by_guid(guid) -> dict | None:
    """自建库条目（附带 target_guid）；非自建库返回 None。"""
    lib = customlibs.get(str(guid or ""))
    if not lib:
        return None
    lib = dict(lib)
    lib["target_guid"] = _cl_target_guid(lib)
    return lib


def _cl_posters(lib: dict, n: int = 8) -> list[str]:
    """库卡海报：只读本地缓存，绝不联网（该接口对超时极敏感）。"""
    cat = lib.get("cat")
    ps: list[str] = []
    try:
        if lib.get("mode") == "catalog":
            for p in catalog.cached_page_posters(cat, n):
                q = inj._poster(p)
                if q and q not in ps:
                    ps.append(q)
        else:
            for it in chart_cache.items(cat):
                q = inj._poster(it.get("cover") or "")
                if q and q not in ps:
                    ps.append(q)
                if len(ps) >= n:
                    break
    except Exception:  # noqa: BLE001
        pass
    return ps


def _cl_count(lib: dict) -> int:
    try:
        if lib.get("mode") == "catalog":
            return int(catalog.total(lib.get("cat")) or 0)
        return len(chart_cache.items(lib.get("cat")))
    except Exception:  # noqa: BLE001
        return 0


def _cl_relabel(resp, lib: dict):
    """把内建库返回体里的标题/归属换成自建库的，其余原样保留。"""
    try:
        payload = json.loads(getattr(resp, "body", b"{}") or b"{}")
    except Exception:  # noqa: BLE001
        return resp
    data = payload.get("data")
    if not isinstance(data, dict):
        return resp
    title = lib["title"]
    data["mdb_name"] = title
    data["dir"] = title
    rows = data.get("list")
    if isinstance(rows, list):
        for r in rows:
            if isinstance(r, dict) and r.get("ancestor_guid"):
                r["ancestor_guid"] = lib["guid"]
                r["ancestor_name"] = title
    return JSONResponse(payload)


# --------------------------------------------------------------- 红果短剧接线
# 红果短剧与在线资源并列，属于“第二类虚拟内容”：所有 guid 自带 hg: 前缀且可
# 反解，因此接线只需按前缀分流，不依赖额外反查表 / 索引。所有红果分支都在既有
# 分支之前短路返回，非 hg: 请求根本不进入，在线资源与豆瓣/资源站行为不变。


def _hg_on() -> bool:
    """红果短剧总开关（config.json 的 hongguo_enabled，默认开）。"""
    try:
        return bool(hongguo_mod.enabled(config.get()))
    except Exception:  # 配置损坏也不能拖累既有在线链路
        _log.debug("读取 hongguo_enabled 失败", exc_info=True)
        return False


def _hg_ok(data, extra: dict | None = None) -> JSONResponse:
    payload: dict = {"code": 0, "msg": "", "data": data}
    if extra:
        payload.update(extra)
    return JSONResponse(payload)


def _hg_fail(msg: str = "红果短剧暂不可用", code: int = -1, status: int = 502) -> JSONResponse:
    return JSONResponse({"code": code, "msg": msg, "data": None}, status_code=status)


def _hg_norm_guid(guid: str) -> str:
    """把 media/video guid 折回它所属的 item guid。

    历史记录（尤其 TV 端播完回写的那条）保存的可能是 media guid
    （`hg:m:s<剧>:e<集>`）而不是 item guid。网页「继续观看」点进去是按这个
    guid 请求详情的，而详情只认 item 形态 —— 折不过去就一路透传给官方，官方
    当然没有这条记录，页面直接「资源不存在」。
    """
    ref = hgi.hg.parse_guid(guid)
    if ref is None:
        return guid
    return ref.item_guid or guid


_HG_LEGACY_CACHE: dict[str, object] = {"at": 0.0, "map": {}}
_HG_LEGACY_TTL = 5.0


def _hg_legacy_map() -> dict[str, str]:
    """老版「继续观看」卡片里给红果算出来的 32 位 hash guid → hg: 身份。

    1.4.99 及更早的 play/list 用的是在线资源的 inject.history_item，它把季 guid
    和视频 guid 用 store.season_guid/video_guid(剧集 guid) 现算成 md5。红果没有
    这两个 hash 对象：网页点卡片会拿这个 hash 去问详情/季/集，插件认不出 → 透
    传官方 → 整页「资源不存在」；手机端同样缺失 → 「连接失效」。
    这里按同样的哈希公式反查回 hg: 身份，客户端即使还缓存着老卡片也能打开。
    """
    now = time.time()
    cached = _HG_LEGACY_CACHE.get("map")
    if isinstance(cached, dict) and now - float(_HG_LEGACY_CACHE.get("at") or 0) < _HG_LEGACY_TTL:
        return cached
    mapping: dict[str, str] = {}
    try:
        for rec in history.all():
            raw = str(rec.get("item_guid") or rec.get("media_guid") or "")
            ref = hongguo_mod.parse_guid(raw)
            if ref is None:
                continue
            sid = ref.series_id
            series_guid = hongguo_mod.series_guid(sid)
            ep_no = int(getattr(ref, "episode", 0) or 0)
            ep_guid = (hongguo_mod.episode_guid(sid, ep_no) if ep_no
                       else series_guid)
            item_guid = ep_guid if ep_no else series_guid
            season_g = hongguo_mod.season_guid(sid)
            try:
                mapping.setdefault(inj.season_guid(series_guid, 1), season_g)
                mapping.setdefault(inj.season_guid(series_guid, int(ref.season or 1)),
                                   season_g)
            except Exception:  # noqa: BLE001
                pass
            for gid in {series_guid, ep_guid}:
                for factory in (inj.video_guid, inj.media_guid,
                                inj.ep_video_guid, inj.ep_media_guid):
                    try:
                        mapping.setdefault(factory(gid), item_guid)
                    except Exception:  # noqa: BLE001
                        continue
    except Exception:  # noqa: BLE001  反查失败不得影响主链路
        _log.info("红果老卡片 guid 反查失败", exc_info=True)
    _HG_LEGACY_CACHE["at"] = now
    _HG_LEGACY_CACHE["map"] = mapping
    return mapping


def _hg_rescue_guid(guid: str) -> str:
    """请求 guid 若还是老卡片里的 32 位 hash，折回 hg: 身份；否则原样返回。"""
    text = str(guid or "").strip()
    if not text or hgi.owns(text) or hgi.source_of(text):
        return guid
    if len(text) != 32:
        return guid
    try:
        if not _hg_on():
            return guid
        hit = _hg_legacy_map().get(text.lower())
    except Exception:  # noqa: BLE001
        return guid
    return hit or guid


def _hg_card_identity(card: dict, brief: dict | None = None) -> dict:
    """把「继续观看」卡片里的身份字段改回 hg: 命名空间。

    inject.history_item 是给在线资源写的：parent_guid/media_guid/video_guid 都
    用 store.* 现算 hash。红果没有这些 hash 对象，卡片能显示但点进去必然查无
    此片（网页「资源不存在」、手机「连接失效」）。红果记录必须带自己的
    `hg:s<剧>:e<集>` / `hg:s<剧>:g1` / `hg:m:…` / `hg:v:…`。
    """
    if not isinstance(card, dict):
        return card
    ref = hongguo_mod.parse_guid(_hg_norm_guid(str(card.get("guid") or "")))
    if ref is None:
        return card
    sid = ref.series_id
    ep_no = int(getattr(ref, "episode", 0) or 0)
    item_guid = (hongguo_mod.episode_guid(sid, ep_no) if ep_no
                 else hongguo_mod.series_guid(sid))
    card["guid"] = item_guid
    card["media_guid"] = hongguo_mod.media_guid(item_guid)
    card["video_guid"] = hongguo_mod.video_guid(item_guid)
    card["subtitle_guid"] = card.get("subtitle_guid") or "_no_display_"
    seasons = 0
    episodes = 0
    try:
        episodes = int(hgi.episode_count(brief or {}) or 0)
    except Exception:  # noqa: BLE001
        episodes = 0
    if ep_no:
        card["type"] = "Episode"
        card["parent_guid"] = hongguo_mod.season_guid(sid, 1)
        card["parent_title"] = card.get("parent_title") or "第 1 季"
        card["season_number"] = 1
        card["episode_number"] = ep_no
        seasons = 1
        episodes = max(episodes, ep_no)
    else:
        card["type"] = "TV"
        card["parent_guid"] = ""
        card["parent_title"] = ""
        card["season_number"] = 0
        card["episode_number"] = 0
    card["number_of_seasons"] = seasons
    card["number_of_episodes"] = episodes
    try:
        card["ancestor_name"] = hgi.lib_title()
    except Exception:  # noqa: BLE001
        pass
    card["ancestor_category"] = "TV" if ep_no else "Movie"
    return card


async def _hg_item_detail(guid: str, request: Request):
    """详情：库根 guid 返回虚拟库卡片；剧集/单集按 hg: 反解后向内核取。"""
    guid = _hg_norm_guid(guid)
    _hgsrc = hgi.source_of(guid)
    if _hgsrc:
        if not _viewer_can_open_lib(request, guid):
            return JSONResponse({"code": -6, "msg": "此媒体库不存在", "data": None})
        data = hgi.library_detail(_hgsrc)
        try:
            _n = await hgi.lib_count(_hgsrc)
        except Exception:
            _n = 0
        data["type"] = "MediaDB"
        data["number_of_episodes"] = int(_n or 0)
        data["number_of_seasons"] = 1 if _n else 0
    else:
        # 季/集 guid 要回季卡/集卡：飞牛 Web 的季页按 item.type 决定页面形态，
        # 拿回 type=TV 的剧集卡会对不上路由直接弹回首页（点季卡「闪回」）。
        data = await hgi.detail_child(guid)
        if not data:
            data = await hgi.detail(guid)
        if not data:
            return _hg_fail("红果短剧内容暂不可用")
    out = clientmod.normalize_detail(data, _client_of(request))
    if _hgsrc:
        out["type"] = "MediaDB"
        out["number_of_episodes"] = int(data.get("number_of_episodes") or 0)
        out["number_of_seasons"] = int(data.get("number_of_seasons") or 0)
    return JSONResponse({"code": 0, "msg": "", "data": out})


async def _hg_season_list(guid: str, request: Request):
    # Web 端的季卡必须保持「集数 0 + can_play=None」，否则它会把包装季当真实季、
    # 藏掉集列表；安卓/TV 相反——季页头部的「共 N 集」和选集上限就读季卡的
    # number_of_episodes，报 0 时选集只出 6 个按钮还写着「共 0」。按端区分。
    _full = _client_of(request).kind != clientmod.WEB
    data = await hgi.seasons(guid, full=_full)
    return _hg_ok(clientmod.normalize_cards(data or [], _client_of(request)))


async def _hg_episode_list(guid: str, request: Request):
    data = await hgi.episodes(guid)
    if data is None:
        return _hg_fail("红果短剧选集暂不可用")
    return _hg_ok(clientmod.normalize_cards(data, _client_of(request)))


async def _hg_play_info(guid: str, request: Request):
    # 飞牛 Web/安卓播放页只认 Episode 形状的 play/info（type=Episode、parent 指向季）：
    # 拿 TV 形状时它没有可反查的季，播放器里就不出「选集」面板——从剧集/季页点
    # 播放进去只能看当前这一集。这里对 Web/安卓把剧集/季 guid 折成第 1 集再取。
    # TV/盒子同理，且它的问题更明显：拿到 Series 形状后播放器既不显示选集，片尾
    # 也不会自动续下一集（它不知道这是一部连载剧）。三端统一折叠。
    client = _client_of(request)
    # 季页点播放时 guid 是 :gN（第 3 季就是 :g3），折叠成第 1 集会把季号丢掉，
    # 播放器里的选集面板就会跳回第 1 季；先把季号取下来，随载荷带下去。
    _ref = hongguo_mod.parse_guid(guid)
    _season = _ref.season if (_ref is not None and _ref.kind == "season") else None
    guid = hgi.play_guid_for(client.kind, guid)
    # 先把这一集的真实时长探出来（后台）：载荷里的 item.duration 一旦偏小，
    # 播放器会按它当「这集播完了」直接跳下一集（转码清单拦不住）。
    try:
        _hg_warm_duration(hgi.relay_of(guid))
    except Exception:  # noqa: BLE001
        _log.info("红果时长预热失败 guid=%s", guid, exc_info=True)
    data = await hgi.play(guid, season=_season)
    if not data:
        _log.warning("红果play/info返回空 guid=%s", guid)
        return _hg_fail("红果短剧详情暂不可用")
    item = data.get("item") or {}
    _log.info("红果play/info guid=%s item=%s media=%s video=%s type=%s",
              guid, item.get("guid"), data.get("media_guid"),
              data.get("video_guid"), item.get("type"))
    # 播放页打开到真正取流之间有几秒（建解码器、拉封面）。这段空档三端都有，
    # 就用它把这一集准备好：直连的先把容器整理成盘上的文件，等播放器来取时
    # 命中文件，走的就是「读盘」而不是「边拉边发」——108 的顺就是这么来的。
    # 三端同一套，不按端分叉；播着的时候不会跑（_hg_bg_tidy 里那道闸），
    # 所以也不抢盘。
    _relay = None
    try:
        _relay = hgi.relay_of(guid, _hg_device_quality(request))
        if _relay is not None and not _hg_want_transcode(request, _relay):
            _root = _hg_kernel_root()
            if _root:
                _hg_bg_tidy(_relay, _root)
        elif _relay is not None:
            # 要转码的端：页面打开到真正取流之间那几秒，先把它转起来。
            # 清单交付预热会话（出分片），整集 MP4 交付预热整集。
            # 浏览器的等待窗口比电视短得多，没有这段提前量，它会在第一片
            # 出来之前就自己判超时、报「无法播放」。三端同一套，不分叉。
            if _hg_delivery(request) == "mp4":
                _hg_warm_mp4(_relay, request)
            else:
                _hg_warm_session(_relay, request)
    except Exception:  # noqa: BLE001
        _log.info("红果详情页预热失败 guid=%s", guid, exc_info=True)
    if client.kind == clientmod.TV:
        # TV 是严格模型：日期/状态/空值要先归一才能进播放页，否则解析失败即黑屏。
        data = clientmod.normalize_detail(data, client)
    return _hg_ok(data)


async def _hg_fill_media_size(guid: str, data: dict, request: Request):
    """补齐 files[0].size：客户端按 size 判可播，内核内存流不带长度。

    用 Range: bytes=0-0 探测总长（内核无论是否支持 Range 都会回 Content-Length
    或 Content-Range），失败则保持 0，不影响播放。
    """
    files = data.get("files") or []
    if not files or int(files[0].get("size") or 0) > 0:
        return
    root = _hg_kernel_root()
    relay = hgi.relay_of(guid)
    if not root or relay is None:
        return
    try:
        headers = dict(await hgi.relay_headers())
        headers["Range"] = "bytes=0-0"
        client = ext_client(request)
        resp = await client.send(
            client.build_request("GET", relay.kernel_url(root), headers=headers),
            stream=True)
        try:
            total = 0
            cr = resp.headers.get("content-range") or ""
            if "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[1])
                except (TypeError, ValueError):
                    total = 0
            if total <= 1:
                try:
                    total = int(resp.headers.get("content-length") or 0)
                except (TypeError, ValueError):
                    total = 0
            if total > 1:
                files[0]["size"] = total
            # 这条探测同时是「直连端到底拿到什么」的唯一现场：手机这类不转码的
            # 端不会产生任何分片，面板只能靠它回答「内核给了状态码几多、什么类型」。
            hgtrans.note_direct(
                getattr(resp, "status_code", 0),
                resp.headers.get("content-type") or "", total,
                "stream/list 预检", request)
        finally:
            await resp.aclose()
    except Exception as exc:  # noqa: BLE001
        hgtrans.note_direct(0, "", 0, f"探测失败 {type(exc).__name__}", request)
        _log.info("红果 size 探测失败 guid=%s", guid, exc_info=True)


# 直连不阻塞：请求里不探测、不重封装，整理全部丢后台。这个常量只留给
# 「后台整理」的进程启动/预热使用（wait=0），请求路径不再引用它。
_HG_FASTSTART_CACHE: dict[str, tuple[float, int, str]] = {}

# 直连正在播的时候不做整集拷贝。`-c copy` 要读一整集、写一整集，和正在转发的
# 那一路抢同一块盘；108 是「拷完再播」（起播慢几秒、播起来顺），109/110 改成
# 「边播边拷」，起播那几秒最容易顿——电视看得出，手机看不出。
# 这条对三端是同一条规则：播着就不整理，空闲了再整理。
_HG_DIRECT_LAST = 0.0
_HG_DIRECT_IDLE_SECONDS = 30.0


def _hg_mark_direct_play() -> None:
    global _HG_DIRECT_LAST
    _HG_DIRECT_LAST = time.monotonic()


def _hg_direct_busy() -> bool:
    return (time.monotonic() - _HG_DIRECT_LAST) < _HG_DIRECT_IDLE_SECONDS


async def _hg_probe_direct(relay, url: str, headers: dict,
                          request: Request | None,
                          quiet: bool = False,
                          client=None) -> tuple[int, str]:
    """探测源流能不能「原样直连」：返回 (内核状态码, 处理方式)。

    处理方式是下面三种之一：
      ``""``     头 64KB 里 moov 在 mdat 之前 —— 可以边下边播，原样转发；
      ``remux``  头里没有 moov（索引在文件末尾）—— 无损重封装（`-c copy`）后给；
      ``other``  根本不是视频流（清单 / JSON / 其它）—— 交给转码。

    手机 App 在「索引在末尾」的 MP4 上报「链接失效」，跟它能不能解 HEVC 无关；
    所以直连端遇到 ``remux`` 会在**后台**做一次无损重封装（不转码、不等待），
    没整理好之前照样先把原始流发出去。这里只做判断，不做任何「改走转码」的动作：
    设备解不动就把它那一端勾上，别再让服务端偷偷改主意。状态码顺带记进面板。
    """
    key = f"{relay.series_id}:{relay.episode}"
    now = time.time()
    hit = _HG_FASTSTART_CACHE.get(key)
    if hit and now - hit[0] < 600:
        return hit[1], hit[2]
    hdrs = dict(headers or {})
    hdrs["Range"] = "bytes=0-65535"
    client = client or ext_client(request)
    mode = ""
    status = 0
    try:
        resp = await client.send(client.build_request("GET", url, headers=hdrs),
                                 stream=True)
        try:
            # 只读前 64KB：内核认 Range 会回 206，不认也会 200 全量，所以这里
            # 主动截断，绝不把整集 40MB 拉进内存。
            buf = bytearray()
            async for chunk in resp.aiter_raw():
                if chunk:
                    buf.extend(chunk)
                if len(buf) >= 65536:
                    break
            head = bytes(buf)
            ctype = resp.headers.get("content-type") or ""
            status = int(getattr(resp, "status_code", 0) or 0)
            total = 0
            cr = resp.headers.get("content-range") or ""
            if "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[1])
                except (TypeError, ValueError):
                    total = 0
            if not quiet:
                hgtrans.note_direct(status, ctype, total, "直连前预检", request)
            # 后台问一次「这一集到底是什么编码」：8bit HEVC 手机基本都能硬解，
            # Main10 就不一定 —— 面板上有这一行，才能分清「没给字节」和「给了
            # 但解不了」。放线程里跑，不拖慢这次起播。
            try:
                hgtrans.kick_codec_probe(key, url, hdrs)
            except Exception:  # noqa: BLE001
                pass
            if status not in (200, 206):
                return status, ""
            low = ctype.lower()
            if not low.startswith(("video/", "audio/", "application/octet")):
                # 清单/JSON/HTML：按 .mp4 直连必然被播放器判「链接失效」
                return status, "other"
            moov, mdat = head.find(b"moov"), head.find(b"mdat")
            if moov < 0 or (mdat >= 0 and moov > mdat):
                mode = "remux"
        finally:
            await resp.aclose()
    except Exception as exc:  # noqa: BLE001
        if not quiet:
            hgtrans.note_direct(0, "", 0, f"预检失败 {type(exc).__name__}", request)
        return 0, ""
    _HG_FASTSTART_CACHE[key] = (now, status, mode)
    return status, mode


async def _hg_stream_response(guid: str, request: Request):
    """stream / stream.list 的 data：files + video_streams（播放路径走 /hgmedia/）。"""
    # 播放页大按钮可能直接拿系列/季 guid 取流（不经 play/info）。这些端要折成
    # 第 1 集，否则回传的 media/video guid 与播放页的 play/info 对不上，播放器
    # 认不出选集与续播对象。
    guid = hgi.play_guid_for(_client_of(request).kind, guid)
    relay = hgi.relay_of(guid)
    if relay is None:
        return _hg_fail("红果短剧地址无法识别", status=404)
    # 画质档位所有端一致（全局「画质偏好」）；转不转码由勾选/名单决定。
    _q = _hg_device_quality(request) or relay.quality
    _dl = _hg_delivery(request)
    _tc = _hg_want_transcode(request, hgi.relay_of(relay.guid, _q) or relay)
    try:
        _hg_warm_duration(hgi.relay_of(relay.guid, _q) or relay)
    except Exception:  # noqa: BLE001
        _log.info("红果时长预热失败 guid=%s", relay.guid, exc_info=True)
    data = await hgi.stream(relay.guid, quality=_q, delivery=_dl, transcode=_tc)
    if not data or not data.get("files"):
        return _hg_fail("红果短剧暂无可用播放地址")
    await _hg_fill_media_size(relay.guid, data, request)
    # Web 播放页在 stream/list 之后直接读顶层 play_link 建播放地址（不像 App 会再打
    # POST /stream）。红果这里若缺 play_link，页面拿不到地址就当场退回详情页——
    # 表现为“点播放/选集闪退”，且后面一个请求都不会再发出。
    _link = hgi.media_path(relay.guid, _q, _dl, transcode=_tc)
    if _link:
        # 同 _hg_play_payload：HLS/播放链接要绝对地址，端上才认。
        data["play_link"] = _absolute_media_url(request, _link)
        _wrap = ((data.get("video_streams") or [{}])[0] or {}).get("wrapper", "")
        hgtrans.note_payload(request, _q, _wrap, data["play_link"], transcode=_tc)
        try:
            _hg_warm_mp4(hgi.relay_of(relay.guid, _q) or relay, request)
        except Exception:  # noqa: BLE001
            _log.info("红果取流清单预热失败 guid=%s", relay.guid, exc_info=True)
        if not _tc:
            # 同上：直连端在播放器来取流之前，先把容器整理好。
            try:
                _root = _hg_kernel_root()
                if _root:
                    _hg_bg_tidy(hgi.relay_of(relay.guid, _q) or relay, _root)
            except Exception:  # noqa: BLE001
                _log.info("红果容器预热启动失败 guid=%s", relay.guid, exc_info=True)
    data.setdefault("qualities", [])
    data.setdefault("cloud_storage_info", None)
    return _hg_ok(data)


async def _hg_play_payload(mg: str, request: Request | None = None):
    """红果播放载荷（POST /stream、play/play 共用），严格按官方 nas 契约组织。

    关键：Web 播放器 kZ() 只认 `file_stream` / `video_stream` 两个【对象】
    （内部映射成 files / video_streams），并据此结合 wrapper + codec 选播放模式。
    只回 play_link 时它拿不到 video_stream，模式判定落到 HlsM3u8，拿 MP4 当 m3u8
    解，<video> 立刻报错 → 播放页显示“播放出错”/退回详情页。列表载荷
    （files / video_streams 复数）同理不被识别，必须在这里降成单数对象。
    """
    relay = hgi.relay_of(mg)
    if relay is None:
        _log.warning("红果播放载荷无 relay media_guid=%s", mg)
        return None
    if request is not None:
        # 档位取自全局「画质偏好」：必须在这里覆盖，而不是「token 里有档位才用」
        # ——播放器手里的地址可能是旧链接，也可能刚被 play_media_guid 折叠过
        # （折叠后 token 里没有档位）。
        _q = _hg_device_quality(request)
        if _q and _q != relay.quality:
            relay = hgi.relay_of(mg, _q) or relay
    # 这次到底转不转，在这里算一次，交付后缀/载荷声明/取流分发全用它。
    _tc = _hg_want_transcode(request, relay)
    link = hgi.media_path(relay.guid, relay.quality, _hg_delivery(request),
                          transcode=_tc)
    if not link:
        _log.warning("红果播放载荷无地址 media_guid=%s relay=%s", mg, relay.guid)
        return None
    # 必须是绝对地址：HLS 载荷里的 play_link 由 App 直接交给播放器，播放器
    # 不会拿它去拼服务器 base URL，遇到 `/v/api/...` 这种相对路径当场就报
    # 「播放错误」，一个请求都不会发（后台因此完全看不到转码/取流记录）。
    # 在线源同一条链早就这么做了（_stream_play_link → _absolute_media_url），
    # 红果此前漏了这一步。
    if request is not None:
        link = _absolute_media_url(request, link)
        try:
            _hg_warm_mp4(relay, request)
        except Exception:  # noqa: BLE001
            _log.info("红果整集预热启动失败 guid=%s", relay.guid, exc_info=True)
        if not _tc:
            # 直接发的那条路：载荷下发到播放器真正来取之间还有几秒空档（建解码器、
            # 拉封面），正好用来把容器整理好。等它来取时多半已命中，不用现等。
            try:
                _root = _hg_kernel_root()
                if _root:
                    _hg_bg_tidy(relay, _root)
            except Exception:  # noqa: BLE001
                _log.info("红果容器预热启动失败 guid=%s", relay.guid, exc_info=True)
    try:
        _hg_warm_duration(relay)
    except Exception:  # noqa: BLE001
        _log.info("红果时长预热失败 guid=%s", relay.guid, exc_info=True)
    data = await hgi.stream(relay.guid, quality=relay.quality,
                            delivery=_hg_delivery(request), transcode=_tc)
    files = (data or {}).get("files") or []
    if not files:
        return None
    if request is not None:
        try:
            await _hg_fill_media_size(relay.guid, data, request)
        except Exception:  # noqa: BLE001
            _log.info("红果 size 探测失败 guid=%s", relay.guid, exc_info=True)
        files = data.get("files") or files
    vids = data.get("video_streams") or []
    vstream = dict(vids[0]) if vids else {}
    wrapper = (vstream.get("wrapper") or "MP4").upper()
    vstream.setdefault("media_guid", mg)
    vstream.setdefault("guid", relay.video_guid or "")
    vstream.setdefault("wrapper", wrapper)
    vstream.setdefault("codec_name", "hevc")
    vstream.setdefault("codec_type", "video")
    vstream.setdefault("index", 0)
    vstream.setdefault("progressive", 1)
    # 飞牛播放器的能力判定是「全小写枚举」比对（HEVC: main / main 10，H264: high…）。
    # 内核给的是 "Main"，直接透传会被判成不支持的 profile，播放模式被降级成
    # HlsM3u8（拿 MP4 当 m3u8 解）→ 播放页「播放出错了」并反复重试。这里统一归一。
    if vstream.get("profile"):
        vstream["profile"] = str(vstream["profile"]).strip().lower()
    if vstream.get("codec_name"):
        vstream["codec_name"] = str(vstream["codec_name"]).strip().lower()
    payload = {
        "file_stream": files[0],
        "video_stream": vstream,
        "audio_streams": data.get("audio_streams") or [],
        "subtitle_streams": data.get("subtitle_streams") or [],
        "qualities": data.get("qualities") or [],
        "cloud_storage_info": data.get("cloud_storage_info"),
        "play_link": link,
        # 老客户端（App/TV）读的扁平字段，保留不动
        "media_guid": mg,
        "video_guid": vstream.get("guid") or "",
        "audio_guid": "", "audio_index": -1,
        "subtitle_guid": "", "subtitle_index": -1, "subtitle_link": "",
        "hls_time": 6, "is_subtitle_external": 0, "video_index": 0,
        "wrapper": wrapper, "non_fatal_errno": None, "video_encoder": "",
        "not_supported_resolution": "", "supported_highest_resolution": "",
    }
    _log.info("红果播放载荷 media=%s wrapper=%s link=%s", mg, wrapper, link)
    if request is not None:
        hgtrans.note_payload(request, relay.quality, wrapper, link,
                             transcode=bool(_hg_want_transcode(
                                 request, relay)))
    return payload


async def _hg_play_link_response(mg: str, body: dict, request: Request | None = None):
    """POST /stream 与 play/play 的 data：内核流包成接管层直链，客户端不直连 8788。"""
    if request is not None:
        # 与 play/info、stream/list 保持同一身份：系列/季 guid 折到第 1 集，
        # 播放器拿到的 media_guid/video_guid 才和选集面板用的是同一个对象。
        _folded = hgi.play_media_guid(_client_of(request).kind, mg)
        if _folded:
            mg = _folded
            body["media_guid"] = mg
    payload = await _hg_play_payload(mg, request)
    if payload is None:
        if hgi.relay_of(mg) is None:
            return _hg_fail("红果短剧地址无法识别", status=404)
        return _hg_fail("红果短剧播放地址不可用")
    if body.get("video_guid"):
        payload["video_guid"] = body["video_guid"]
    return _hg_ok(payload)



def _tv_compat_date(v) -> str:
    """TV/盒子端用严格日期解析：'2026' 年份会抛异常导致整页空白，补成完整日期。"""
    s = str(v or "").strip()
    if len(s) == 4 and s.isdigit():
        return f"{s}-01-01"
    return s


def _client_of(request: Request) -> clientmod.Client:
    """从请求解析客户端画像（TV/iOS/Android/Web）。

    认不出 UA 时用「这台设备上次的明确身份」兜底：电视的页面请求带
    com.trim.tv，播放器取流用的网络栈却不带，只按 UA 判会一半说是一半说不是。
    """
    return clientmod.resolve(request)


def _hg_delivery(request: Request | None) -> str:
    """转码之后怎么交给这台设备：`hls`（清单）还是 `mp4`（整集转完）。

    `mp4` 只在手动选中、或**网页端**时用。网页端的播放器是浏览器里的一个
    `<video>`：电视/盒子自带的播放器能解 HLS 清单，浏览器不能（Chrome/Edge
    的原生 video 只吃 MP4，FOX/Chrome 的 HLS 全靠页面自己带 hls.js，飞牛网页
    没带）。给它 .m3u8 的表现就是「无法播放」——清单都不认，更谈不上分片。
    所以网页一律给整集 H.264 MP4：普通 MP4 + Range，任何浏览器都放得动。
    """
    mode = "auto"
    try:
        mode = str((config.get() or {}).get("hongguo_tv_delivery") or "auto")
    except Exception:  # noqa: BLE001
        mode = "auto"
    mode = mode.strip().lower()
    if mode in ("hls", "mp4"):
        return mode
    # auto：网页给整集 MP4，其余端给清单。
    try:
        if request is not None and _client_of(request).kind == clientmod.WEB:
            return "mp4"
    except Exception:  # noqa: BLE001
        pass
    return "hls"


# 取流请求里最多等整集转码多久（秒）。播放器的等待窗口就十几秒，等超了它
# 只会报「无法播放」；等不到就先用 HLS 顶住，转码在后台继续，下次再来取
# 就是现成的 MP4。真正的提前量来自 play/info 与选集页的预热。
_HG_MP4_INLINE = 15.0


async def _hg_ensure_duration(relay, root: str | None = None,
                              timeout: float = 8.0) -> float:
    """这一集的真实时长（秒）；测不出返回 0。

    时长是「秒切下一集 / 播一秒转圈」两个 BUG 的共同开关，所以只有这一个
    取值入口，载荷和清单都用它的结果：

    1. 已经实测过 → 直接用（hgi 里有一小时缓存）；
    2. 实测一次：ffmpeg 读一次源容器头。内核 /stream 给的是**解密后的本地
       MP4 并支持 Range**，`Duration:` 是容器自己报的，比任何元数据都准；
    3. 实测失败才退元数据，且必须过 sane_seconds（单位不明的一律当 0）。

    测到真值就记进 hginject，让播放器载荷里的 item.duration 也是同一个数 ——
    两边口径不一致时，播放器会按自己那份「2 秒」收尾，清单再对也没用。
    """
    if relay is None:
        return 0.0
    known = hgi.known_duration(getattr(relay, "guid", ""))
    if known > 0:
        return known
    root = root if root is not None else _hg_kernel_root()
    if root:
        try:
            headers = await hgi.relay_headers()
            secs = await hgtrans.source_duration(relay.kernel_url(root), headers,
                                                 timeout=timeout)
        except Exception:  # noqa: BLE001
            secs = 0.0
        if secs > 0:
            hgi.note_duration(relay.guid, secs)
            return secs
    try:
        secs = hgtrans.sane_duration(await hgi.duration_of(relay.guid))
    except Exception:  # noqa: BLE001
        secs = 0.0
    return secs


def _hg_warm_duration(relay) -> None:
    """载荷下发时后台探一次时长，别让播放器页面等。

    载荷里的 item.duration 要真值，但一个 ffmpeg 探测不该挡在 play/info 前面
    （播放器对 info 也有超时）。这里丢到后台，等播放器真正来取流时（几百毫秒
    到几秒后）大概率已经测好，清单和载荷就都用同一个数。
    """
    if relay is None or not str(getattr(relay, "guid", "")):
        return
    if hgi.known_duration(relay.guid) > 0:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            await _hg_ensure_duration(relay, timeout=8.0)
        except Exception:  # noqa: BLE001
            _log.info("红果时长预热失败 guid=%s", relay.guid, exc_info=True)

    loop.create_task(_run())


def _hg_prefetch_next(relay, root: str) -> None:
    """这一集转好并交给播放器后，顺手把下一集也转起来。

    短剧是连播的，播完这一集播放器马上要下一集；提前转好，下一集就能立刻
    给 MP4，不用再经历一次「等不到就退 HLS」。只预取一集，失败不管。
    """
    try:
        nxt_ep = (int(getattr(relay, "episode", 0) or 0) or 1) + 1
        nxt = hgi.hg.episode_guid(getattr(relay, "series_id", ""), nxt_ep)
        relay_next = hgi.relay_of(hgi.hg.media_guid(nxt),
                                  getattr(relay, "quality", "") or "")
        if relay_next is None:
            return
        loop = asyncio.get_running_loop()
    except Exception:  # noqa: BLE001
        return

    async def _run() -> None:
        try:
            # 先把下一集的真实时长摸清（几毫秒到一秒），播放器播到片尾自动续
            # 下一集时，载荷和清单就都已经是准数，不用再现场赌一次。
            await _hg_ensure_duration(relay_next, root, timeout=8.0)
            headers = await hgi.relay_headers()
            await hgtrans.ensure_mp4(relay_next, relay_next.kernel_url(root),
                                     headers, wait=0.0)
        except Exception:  # noqa: BLE001
            _log.info("红果下一集预转失败", exc_info=True)

    loop.create_task(_run())


def _hg_bg_tidy(relay, root: str) -> None:
    """后台整理这一集的容器：先探 64KB，索引在末尾才做无损重封装。

    绝不在播放请求里做 —— 直连的语义是「拿到就发」，播放器的等待窗口只有几秒，
    在这里等就是黑屏。整理好后文件留在盘上（1 小时），下次取流直接命中。
    """
    try:
        loop = asyncio.get_running_loop()
    except Exception:  # noqa: BLE001
        return

    async def _run() -> None:
        try:
            if hgtrans.remux_ready(relay) is not None:
                return
            # 正在播就等：拷一集会持续读+写几十 MB，和播着的那一路抢盘，
            # 表现出来就是「一顿一顿」。空闲 30 秒（或这一集已经停下）再动手。
            waited = 0.0
            while _hg_direct_busy() and waited < 300.0:
                await asyncio.sleep(5.0)
                waited += 5.0
            if _hg_direct_busy():
                return
            headers = await hgi.relay_headers()
            url = relay.kernel_url(root)
            _st, _md = await _hg_probe_direct(
                relay, url, headers, None, quiet=True, client=app.state.ext)
            if _md != "remux":
                return
            # wait=0：只把进程拉起来，不在这里等它跑完。
            await hgtrans.ensure_faststart(relay, url, headers, wait=0.0)
        except Exception:  # noqa: BLE001
            _log.info("红果容器后台整理失败", exc_info=True)

    loop.create_task(_run())


def _hg_prefetch_next_direct(relay, root: str) -> None:
    """直连端播起来后，后台把下一集的容器也整理好。

    手机 App 切集只等几秒：下一集如果等到点才探测 + 重封装，播放器早就超时
    黑屏（退出重进才播）。提前做好，切集时 `remux_ready` 直接命中。只拷码流
    不转码，画质零损失，占的是磁盘和一点 IO，不抢核显。
    """
    try:
        nxt_ep = (int(getattr(relay, "episode", 0) or 0) or 1) + 1
        nxt = hgi.hg.episode_guid(getattr(relay, "series_id", ""), nxt_ep)
        relay_next = hgi.relay_of(hgi.hg.media_guid(nxt),
                                  getattr(relay, "quality", "") or "")
        if relay_next is None:
            return
    except Exception:  # noqa: BLE001
        return
    _hg_bg_tidy(relay_next, root)


def _hg_warm_session(relay, request: Request | None) -> None:
    """载荷下发时就先把转码会话起起来，别等播放器来取才开始。

    和取流走的是同一个 `ensure_session`（同 key 直接复用），所以不会多起一路
    ffmpeg，也不会跟正在播的那路抢。作用是提前量：播放器拿到地址后还要几秒
    才真正 GET 媒体，这段时间足够出前几个分片。浏览器播放器（hls.js）的等待
    窗口比电视短，没有这段提前量，第一片还没出来它就自己判失败、报「无法播放」。
    """
    if request is None:
        return
    try:
        if not _hg_want_transcode(request, relay):
            return
    except Exception:  # noqa: BLE001
        return
    root = _hg_kernel_root()
    if not root:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            headers = await hgi.relay_headers()
            await hgtrans.ensure_session(relay, relay.kernel_url(root), headers)
        except Exception:  # noqa: BLE001
            _log.info("红果转码预热失败 guid=%s", getattr(relay, "guid", ""),
                      exc_info=True)

    loop.create_task(_run())


def _hg_warm_mp4(relay, request: Request | None) -> None:
    """载荷下发时就先把整集转起来，别等播放器来取才开始。

    播放器拿到 play_link 后通常还要几秒才真正 GET 媒体（先建解码器、拉封面）。
    这段空档正好用来转码：等它来取时多半已转好，直接给文件，不用在一个请求里
    干等 —— 老盒子在请求上等超过十几秒就会自己判超时、报「播放错误」。

    失败一概吞掉：预热只是提前量，真正的取流路径自己有完整的逐级兜底。
    """
    if _hg_delivery(request) != "mp4":
        return
    if request is None or not hgtrans.enabled_for(request):
        return
    root = _hg_kernel_root()
    if not root:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            headers = await hgi.relay_headers()
            await hgtrans.ensure_mp4(relay, relay.kernel_url(root), headers)
        except Exception:  # noqa: BLE001
            _log.info("红果整集预热失败 guid=%s", getattr(relay, "guid", ""),
                      exc_info=True)

    loop.create_task(_run())


def _hg_device_quality(request: Request | None) -> str:
    """这台设备向内核要哪一档源 = 全局「画质偏好」。

    「TV/盒子画质」那一档已经删了：它当年只是拿来试某台盒子换哪条源不卡，
    现在设备能力差异统一由「服务端转码」的勾选/名单处理，画质偏好对所有端
    一致生效（默认「优先H.264」= 让内核按编码优先挑源，不是让 NAS 转码）。
    """
    if request is None:
        return ""
    try:
        return hgi.default_quality()
    except Exception:  # noqa: BLE001
        return ""


def _hg_want_transcode(request: Request | None, relay) -> bool:
    """这台设备这一次到底要不要 NAS 转码（唯一判定，所有出口都用它）。

    只有两个条件：总开关开着 + 这个端被勾上了。勾了就是「这一端解不动 HEVC」，
    没勾就直连原始流。画质偏好（含「优先H.264」）只决定要哪条源，不参与这里 ——
    以前那条「电视选了 h264 就顺手转码」的规则已删除，它会把能硬解的电视拖进转码。
    """
    if not hgtrans.enabled_total():
        return False
    return hgtrans.enabled_for(request)


def _tv_compat_card(row: dict) -> dict:
    """已废弃的单点规整，保留为兼容包装；新代码请用 client.normalize_card。"""
    return clientmod.normalize_card(
        row, clientmod.Client(kind=clientmod.TV, is_tv=True, strict_card=True))


# ---------------------------------------------------------------- 评分补全
# 榜单/海量库大量条目没有豆瓣分（新片、冷门片源站没带 score），海报卡只显示
# 一个星号没有数字。这里用已有的豆瓣/TMDB 元数据缓存补：命中缓存立即出分；
# 未命中按预算丢后台抓取（两源都只读缓存 + prefetch，绝不阻塞列表线程）。
_RATING_BUDGET = {"t": 0.0, "n": 0}
_RATING_TRIED: dict[str, float] = {}


def _rating_backfill_allowed(key: str) -> bool:
    now = time.monotonic()
    if now - _RATING_BUDGET["t"] >= 15.0:
        _RATING_BUDGET["t"] = now
        _RATING_BUDGET["n"] = 0
    if _RATING_BUDGET["n"] >= 12:
        return False
    _RATING_BUDGET["n"] += 1
    if len(_RATING_TRIED) > 4000:
        _RATING_TRIED.clear()
    _RATING_TRIED[key] = now
    return True


def _rating_of(brief: dict) -> float:
    try:
        import tmdb
        if not tmdb.enabled() or not tmdb.lib_allowed(brief):
            return 0.0
    except Exception:  # noqa: BLE001
        return 0.0
    value = 0.0
    try:
        import douban
        db = douban.lookup(brief) if douban.enabled() else None
    except Exception:  # noqa: BLE001
        db = None
    if isinstance(db, dict):
        try:
            value = float(db.get("vote_average") or 0)
        except (TypeError, ValueError):
            value = 0.0
    if value <= 0:
        try:
            tm = tmdb.lookup(tmdb._clean_title(brief.get("title", "")),
                             str(brief.get("year") or ""),
                             tmdb._is_tv_brief(brief))
        except Exception:  # noqa: BLE001
            tm = None
        if isinstance(tm, dict):
            try:
                value = float(tm.get("vote_average") or 0)
            except (TypeError, ValueError):
                value = 0.0
    if value <= 0:
        key = str(brief.get("guid") or "")
        if key and key not in _RATING_TRIED and _rating_backfill_allowed(key):
            try:
                tmdb.enrich(brief)   # 只读缓存 + 后台 prefetch（豆瓣优先）
            except Exception:  # noqa: BLE001
                pass
    return value


def chart_card(item: dict) -> dict:
    """榜单条目 → 媒体库卡片（不解析播放；点击详情时才搜源）。"""
    def _chart_poster():
        # 已搜源绑定：沿用绑定后的海报；未绑定用纯海报，避免列表期探测
        try:
            bound = store.get_title_by_guid(item["guid"])
            if bound:
                return _brief_poster_badged(bound)
        except Exception:
            pass
        return inj._poster(item.get("cover"))
    cat = item["cat"]
    typ = "Movie" if cat == "movie" else "TV"
    year = item.get("year") or ""
    rating = item.get("rating") or 0
    if not rating:
        # 豆瓣榜单没有分的条目（新片/冷门）：用豆瓣/TMDB 缓存补，缺则后台补。
        rating = _rating_of({
            "guid": item.get("guid", ""),
            "title": item.get("title", ""),
            "year": item.get("year") or "",
            "chart": {"cat": cat, "id": item.get("id") or ""},
        }) or 0
    tags = item.get("tags") or []
    overview = item.get("desc") or ("、".join(tags) if tags else "")
    title = item["title"]
    guid = item["guid"]
    row = {
        "guid": guid,
        # TV/盒子端(Flutter)列表模型要求 video_guid/path/runtime，缺失会整库“加载失败”；
        # 手机端较宽松。video_guid 与播放/详情接口用的 video_guid(guid) 保持一致。
        "video_guid": video_guid(guid),
        "path": "",
        "runtime": 0,
        "lan": "zh-CN",
        "imdb_id": "",
        "trim_id": "",
        "tv_title": "",
        "parent_guid": "",
        "parent_title": "",
        "title": title,
        "type": typ,
        "genres": tags[:3],
        "poster": _chart_poster(),
        "poster_width": 0,
        "poster_height": 0,
        "is_favorite": 0,
        "watched": 0,
        "watched_ts": 0,
        "vote_average": str(rating) if rating else "0",
        "media_stream": {"resolutions": None, "audio_type": None, "color_range_type": None},
        "release_date": year,
        "season_number": 0,
        "episode_number": 0,
        "air_date": year,
        "number_of_seasons": 1 if typ == "TV" else 0,
        "number_of_episodes": 0,
        "local_number_of_seasons": 0,
        "local_number_of_episodes": 0,
        # 未解析前乐观标记可播，保证卡片有播放入口；解析失败时详情页会提示暂无片源
        "can_play": 1,
        "status": "豆瓣热榜",
        "overview": inj._plain_text(overview)[:500],
        "ancestor_guid": CHART_LIB_GUIDS[cat],
        "ancestor_name": chartmod.chart_cat_title(cat),
        "ancestor_category": chartmod.chart_cat_mdb(cat),
        "ts": 0,
        "duration": 0,
        "single_child_guid": "",
        "file_name": "",
    }
    return _vod_directory_card(row)


def prewarm_persist_mode() -> bool:
    """预热方式开关：
    True  = 方案B 持久化（绑定结果落盘，重启直接恢复，少重新搜源）；
    False = 方案A 实时（重启后启动任务现场 resolve，默认）。"""
    return str(config.get().get("prewarm_mode", "realtime")) == "persist"


def _persist_chart_binding(guid: str, bound: dict) -> None:
    """方案B：把榜单绑定结果落盘（仅持久化模式）。失败静默，不影响播放。"""
    try:
        if prewarm_persist_mode() and guid and bound:
            chartbind.bind_store.remember(guid, bound)
    except Exception:
        pass


def _restore_chart_bindings() -> int:
    """方案B：启动时从磁盘恢复榜单绑定到 store（返回恢复条数）。

    过期绑定也恢复进内存（避免冷点），但播放链若发现死链仍会重新 resolve；
    同时后台预热会对失效片刷新。"""
    try:
        if not prewarm_persist_mode():
            return 0
        restored = 0
        for cat, _t, _g in chartmod.CHART_CATEGORIES:
            for it in chart_cache.items(cat):
                guid = it.get("guid")
                if not guid or store.get_title_by_guid(guid):
                    continue
                brief = chartbind.bind_store.get(guid)
                if not brief:
                    continue
                if not _chart_binding_matches(guid, brief):
                    chartbind.bind_store.forget(guid)
                    continue
                b = dict(brief)
                b["guid"] = guid  # 确保挂到榜单卡片 guid
                try:
                    store.remember_merged([b])
                    restored += 1
                except Exception:
                    pass
        return restored
    except Exception:
        return 0


_CHART_VARIANT_SUFFIX_RE = re.compile(
    r"^(?:(?:普通话|国语|粤语|英语|日语|韩语|中字|中英双字|中文字幕|"
    r"hd|高清|超清|蓝光|完整版|未删减|正片)+)$", re.I)
# 资源站常见的“片名+年份/语言版本”后缀，如《美人余2026》《璀璨之城粤语》。
# 仅允许短的年份或语言/清晰度词，避免《突如其来》误匹配《突如其来的假期》。
_FOLDER_VARIANT_SUFFIX_RE = re.compile(
    r"^(?:(?:19|20)\d{2}|普通话|国语|粤语|英语|日语|韩语|中字|中英双字|"
    r"中文字幕|hd|高清|超清|蓝光|完整版|未删减|正片|版)+$", re.I)


_CN_SEASON_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                  "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _season_key(text: str):
    """从规范化片名中取出“第 N 季 / Season N”并返回 (base, key)。

    资源站普遍只写《青春共体》，榜单/媒体库写《青春共体 第一季》；不拆季
    就会把整部剧判成不同片，页面 0 条线路。只拆明确的季后缀，其他片名原样返回。
    """
    t = _norm_title(text)
    m = re.search(r"第([一二两三四五六七八九十0-9]+)季$", t)
    if m:
        raw = m.group(1)
        num = _CN_SEASON_NUM.get(raw)
        if num is None:
            try:
                num = int(raw)
            except ValueError:
                num = raw
        return t[:m.start()], ("cn", num)
    m = re.search(r"season(\d+)$", t)
    if m:
        return t[:m.start()], ("en", int(m.group(1)))
    return t, None


def _bind_search_title(title: str) -> str:
    """绑定搜索用基础片名：搜索《青春共体 第一季》很多源只回 3 条，
    搜索《青春共体》能回全部来源；季号仍由 _pick 严格校验，不会串季。"""
    raw = (title or "").strip()
    m = re.search(r"\s*第[一二两三四五六七八九十0-9]+季\s*$", raw)
    if not m:
        m = re.search(r"\s*season\s*\d+\s*$", raw, re.I)
    if m and raw[:m.start()].strip():
        return raw[:m.start()].strip()
    return raw


def _folder_title_rank(title: str, want_year: str, brief: dict) -> int:
    """二级目录绑定的片名相关度：完全同名优先，其次语言/年份后缀，拒绝包含误绑。"""
    want = _norm_title(title)
    name = _norm_title(brief.get("title", ""))
    if not want or not name:
        return 99
    brief_year = str(brief.get("year") or "")
    if want_year and brief_year and want_year != brief_year:
        return 99
    # [p14y] 资源站常把年份写进片名（《狂飙1998》），而 _norm_title 会剥掉尾部年份，
    # 于是与《狂飙》被判成完全同名而误绑。这里对片名尾部年份再核一次，不符直接拒绝。
    _ym = re.search(r"(?:19|20)\d{2}$", str(brief.get("title") or ""))
    if _ym and want_year and _ym.group(0) != str(want_year):
        # 年份是片名本身的一部分时（《银翼杀手2099》），目标片名也带同样尾数，
        # 应视为同名；只有“目标没有、源片名多出年份”才拒绝，避免《狂飙1998》。
        _target_ym = re.search(r"(?:19|20)\d{2}$", str(title or ""))
        if not (_target_ym and _target_ym.group(0) == _ym.group(0)):
            return 99
    if name == want:
        # [p14y2] 目标未知年份时，片名自带年份的候选只算"变体"，让纯净同名候选优先。
        if _ym and not want_year:
            return 1
        return 0
    # 季名兜底：媒体库《青春共体 第一季》 vs 资源站《青春共体》。
    # 只在基础片名完全相同、年份已通过校验时启用，且明确季号冲突一律拒绝。
    want_base, want_season = _season_key(title)
    name_base, name_season = _season_key(brief.get("title", ""))
    if want_base and want_base == name_base:
        if want_season and name_season is None:
            # 只允许“第一季”回退到无季名基础片；第二季+ 回退会串季，直接拒绝。
            return 3 if want_season[1] == 1 else 99
        if want_season and name_season == want_season:
            return 0
        if not want_season and name_season == ("cn", 1):
            return 4
    if name.startswith(want):
        suffix = name[len(want):]
        if suffix and _FOLDER_VARIANT_SUFFIX_RE.fullmatch(suffix):
            return 1
    return 99


def _merge_brief_lines(base: dict, candidates: list[dict]) -> dict:
    """把同片候选（同名/同年/同季基础名）的线路合并到 base，只增不减。"""
    lines = dict(base.get("lines") or {})
    for b in candidates:
        for key, eps in (b.get("lines") or {}).items():
            cur = lines.get(key)
            if cur is None:
                lines[key] = eps
                continue
            new_direct = sum(1 for e in (eps or [])
                             if isinstance(e, dict) and e.get("direct"))
            cur_direct = sum(1 for e in (cur or [])
                             if isinstance(e, dict) and e.get("direct"))
            if new_direct > cur_direct or (
                    new_direct == cur_direct and len(eps or []) > len(cur or [])):
                lines[key] = eps
    out = dict(base)
    out["lines"] = lines
    return out


def _pick_folder_brief(title: str, want_year: str, briefs: list[dict]) -> dict | None:
    # 同等相关度下优先线路/集数更多的来源，避免先返回的 1 条线来源盖住
    # 另一条同片 10+ 条线路的结果，用户误以为“只有一条/没有资源”。
    ranked = sorted(((_folder_title_rank(title, want_year, b), i, b)
                     for i, b in enumerate(briefs)),
                    key=lambda x: (x[0], -len(x[2].get("lines") or {}), x[1]))
    if not ranked or ranked[0][0] >= 99:
        return None
    # 跨源同名合并时，资源站常把同一部剧拆成《青春共体》与《青春共体 第一季》；
    # 只取一条会丢掉另一条的线路。把所有通过同名/同年/同季校验的候选合并。
    return _merge_brief_lines(ranked[0][2], [b for r, _i, b in ranked if r < 99])


def _chart_title_rank(item: dict, brief: dict) -> int:
    """榜单→资源站片名相关度：完整同名最优先，其次仅允许语言/清晰度后缀。
    不能沿用 242 的任意包含匹配，否则《突如其来》会错绑《突如其来的假期》。"""
    want = _norm_title(item.get("title", ""))
    name = _norm_title(brief.get("title", ""))
    if not want or not name:
        return 99
    want_year = str(item.get("year") or "")
    brief_year = str(brief.get("year") or "")
    if want_year and brief_year and want_year != brief_year:
        return 99
    _ym = re.search(r"(?:19|20)\d{2}$", str(brief.get("title") or ""))
    if _ym and want_year and _ym.group(0) != str(want_year):
        # 《银翼杀手2099》：片名尾数就是标题的一部分，目标也带同尾数时不算年份冲突。
        _target_ym = re.search(r"(?:19|20)\d{2}$", str(item.get("title") or ""))
        if not (_target_ym and _target_ym.group(0) == _ym.group(0)):
            return 99
    if name == want:
        # [p14y2] 目标未知年份时，片名自带年份的候选只算"变体"，让纯净同名候选优先。
        if _ym and not want_year:
            return 1
        return 0
    # 季名兜底，规则与二级目录一致：基础片名 + 年份已校验，季号冲突拒绝。
    want_base, want_season = _season_key(item.get("title", ""))
    name_base, name_season = _season_key(brief.get("title", ""))
    if want_base and want_base == name_base:
        if want_season and name_season is None:
            # 只允许“第一季”回退到无季名基础片；第二季+ 回退会串季，直接拒绝。
            return 3 if want_season[1] == 1 else 99
        if want_season and name_season == want_season:
            return 0
        if not want_season and name_season == ("cn", 1):
            return 4
    if name.startswith(want):
        suffix = name[len(want):]
        if suffix and _CHART_VARIANT_SUFFIX_RE.fullmatch(suffix):
            return 1
    tokens = [_norm_title(t) for t in re.split(r"[\s]+", item.get("title", ""))
              if _norm_title(t)]
    if len(tokens) > 1 and all(tok in name for tok in tokens):
        return 2
    return 99


def _chart_binding_matches(guid: str, brief: dict | None) -> bool:
    item = chart_cache.get_guid(guid)
    if _is_trailer_brief(brief):
        # 历史错误绑定：热门榜的「顾炎武」曾被绑到资源站的「顾炎武预告片」，
        # 点进去只有一条播不了的预告。判为不匹配 → 上层会丢弃并重新解析。
        return False
    return bool(item and brief and _chart_title_rank(item, brief) < 99)


def _drop_chart_binding(guid: str) -> None:
    """废弃已落盘的错误榜单绑定，并同步清理内存播放索引。"""
    try:
        with store._lock:
            store._titles.pop(guid, None)
            store._orig.pop(guid, None)
            store._dirty = True
            store._rebuild_index()
        chartbind.bind_store.forget(guid)
    except Exception:
        pass


# 预告/花絮类候选：热门榜要绑的是正片，绑到一条预告等于“点进去没有资源”。
# 注意不要用裸「预告」——那会误伤《预告犯》这类正片名，所以只认「预告片」或
# 结尾就是「预告」/其它花絮词。
_TRAILER_RE = re.compile(
    r"(?:预告片|预告$|花絮|特辑|片花|幕后|抢先|枪版|trailer|preview)", re.I)


def _is_trailer_brief(b: dict | None) -> bool:
    """该候选是不是预告/花絮（不是正片）。看备注和片名两处。"""
    if not isinstance(b, dict):
        return False
    if _TRAILER_RE.search(str(b.get("remarks") or "")):
        return True
    return bool(_TRAILER_RE.search(str(b.get("title") or "")))


def _best_chart_brief(item: dict, briefs: list[dict]) -> dict | None:
    ranked = sorted(((_chart_title_rank(item, b), i, b)
                     for i, b in enumerate(briefs)
                     if not _is_trailer_brief(b)),
                    key=lambda x: (x[0], -len(x[2].get("lines") or {}), x[1]))
    if not ranked or ranked[0][0] >= 99:
        return None
    return _merge_brief_lines(ranked[0][2], [b for r, _i, b in ranked if r < 99])


# 快速模式未命中后、后台跑全源兜底的 chart guid（去重，避免重复全源搜索压源站）
_CHART_FULL_FALLBACK: set[str] = set()


def _schedule_full_fallback(guid: str) -> None:
    """快速绑定（快源）未命中时，后台静默跑一次完整绑定（含全源兜底）。

    不阻塞当前请求；命中后写入 store，用户刷新/重进二级目录即可看到线路。"""
    if guid in _CHART_FULL_FALLBACK or store.get_title_by_guid(guid):
        return
    _CHART_FULL_FALLBACK.add(guid)

    async def _job():
        try:
            # 常规参数：6s 快源软超时 + 25s 全源兜底；force 绕过短冷却
            await resolve_chart(guid, force=True)
        except Exception:
            pass
        finally:
            _CHART_FULL_FALLBACK.discard(guid)

    asyncio.create_task(_job())


def start_resolve_chart(guid: str, *, prefetch: bool = False,
                        force: bool = False,
                        fast_soft_timeout: float = 6.0,
                        fast_skip_fallback: bool = False) -> asyncio.Future | None:
    """启动榜单 guid 的后台解析（单飞），立即返回在途 Future；不阻塞当前请求。

    prefetch=True 表示“浏览热门库时提前解析”，受并发信号量限流（避免一次翻页
    对十几个片名并发聚合搜索压垮源站）；播放链路上的即时解析(prefetch=False)
    不限流，保证优先级。force=True 忽略近期失败冷却（播放页 phwait 重试时用，
    避免一次瞬时搜不到就被锁 10 分钟、热门片一直占位不恢复）。
    fast_soft_timeout：快源搜索软超时；二级目录等交互入口可传小值（~2s）让快速
    CMS 源尽快命中，避免被个别 7s+ 慢源拖到 App 网关超时。
    fast_skip_fallback：快速模式下快源未中即结束、不做 25s 全源兜底（浏览预取/
    二级目录用），完整兜底留给播放链路的常规解析，避免单飞任务被长兜底占住。"""
    existing = store.get_title_by_guid(guid)
    if existing and not _chart_binding_matches(guid, existing):
        _drop_chart_binding(guid)
        existing = None
    if existing:
        return None
    if not force and _chart_cooldown_left(guid) > 0:
        return None
    fut = _chart_resolving.get(guid)
    if fut is not None:
        return fut
    fut = asyncio.get_event_loop().create_future()
    _chart_resolving[guid] = fut

    async def work():
        _rel = None
        if prefetch:
            try:
                await asyncio.wait_for(_chart_prefetch_sem().acquire(), timeout=30)
                _rel = True
            except Exception:
                _rel = False
            if not _rel:
                # 限流排队超时：放弃这次预取（不置失败，播放时仍会正常解析）
                _chart_resolving.pop(guid, None)
                if not fut.done():
                    fut.set_result(None)
                return
        try:
            item = chart_cache.get_guid(guid)
            if not item:
                fut.set_result(None)
                return
            # 快源优先绑定，避免全源慢搜索超过首次播放等待窗口；只有无可靠匹配时
            # 才全源兜底。两阶段共用同名/变体/年份校验，绝不放宽错片绑定。
            # 带“第 N 季”的榜单名改用基础片名搜索，否则多数源只回 3 条线路。
            _chart_kw = _bind_search_title(item["title"])
            briefs = await asyncio.wait_for(
                _aggregate_briefs(_chart_kw, _CHART_BIND_MAXN,
                                  fast_only=True, soft_timeout=fast_soft_timeout,
                                  include_t4=False),
                timeout=max(8.0, fast_soft_timeout + 2.0))
            best = _best_chart_brief(item, briefs)
            if best is None and not fast_skip_fallback:
                # 全源兜底必须关闭早停：慢源返回的精确同名结果不能被快源的
                # 模糊结果“挤掉”，否则冷门榜单片会长期显示无资源。
                briefs = await asyncio.wait_for(
                    _aggregate_briefs(_chart_kw, _CHART_BIND_MAXN,
                                      **_full_search_kwargs(20)),
                    timeout=25)
                best = _best_chart_brief(item, briefs)
            if best is not None:
                # 关键：把可播放 brief 的身份换成 chart guid，使播放链挂到榜单卡片
                bound = dict(best)
                bound["guid"] = guid
                bound["chart"] = {"title": item["title"], "cat": item["cat"],
                                  "cover": item.get("cover", ""),
                                  "rating": item.get("rating", 0)}
                _chart_resolved[guid] = bound
                store.remember_merged([bound])
                _persist_chart_binding(guid, bound)
                schedule_prewarm_title(guid, 0)
                _PENDING_MEDIA_CHART.pop(media_guid(guid), None)
                _CHART_FAILED_TS.pop(guid, None)
                _CHART_FAIL_LEVEL.pop(guid, None)
                _CHART_NO_SOURCE.pop(guid, None)
            else:
                # 快源未命中（慢源兜底后台进行中）：短冷却 + 非 dead 等级，播放页约
                # 45s 后可再触发；慢源兜底确认全无源才升级为 dead 长冷却。
                _CHART_FAIL_LEVEL[guid] = ""
                _CHART_FAILED_TS[guid] = time.time()
                # 快速模式（浏览预取/二级目录）跳过了同步全源兜底：这里另起后台
                # 完整绑定，不阻塞当前请求；用户稍后重进/刷新即可命中全源结果。
                if fast_skip_fallback:
                    _schedule_full_fallback(guid)
                else:
                    # 本次已跑完 快源 + 全源兜底，仍没有可播正片 → 记下来，
                    # 热门库列表先把这张卡收起来，别让用户点进“没有资源”的片。
                    _CHART_NO_SOURCE[guid] = time.time()
            if not fut.done():
                fut.set_result(best)
        except Exception:
            if not fut.done():
                fut.set_result(None)
        finally:
            _chart_resolving.pop(guid, None)
            if _rel:
                _chart_prefetch_sem().release()

    asyncio.create_task(work())
    return fut


async def resolve_chart(guid: str, *, force: bool = False) -> dict | None:
    """用榜单片名去 CMS 聚合搜索，把最匹配的可播放 brief 挂到该 chart guid。

    单 flight；命中后在内存和 store 都登记，之后整条 season/episode/play 链复用。
    """
    existing = store.get_title_by_guid(guid)
    if existing and not _chart_binding_matches(guid, existing):
        _drop_chart_binding(guid)
        existing = None
    if existing:
        return existing
    fut = start_resolve_chart(guid, force=force)
    if fut is None:
        return store.get_title_by_guid(guid)
    return await fut


# 二级目录按需搜索绑定的在途去重（guid -> Future），避免同片并发重复全网搜索
_FOLDER_BIND_FUT: dict[str, asyncio.Future] = {}


def _folder_title_hint(guid: str) -> str:
    """零网络获取某 guid 的片名：chart 缓存 → catalog 内存反查 → store。"""
    item = chart_cache.get_guid(guid)
    if item and item.get("title"):
        return item["title"]
    cb = catalog.find_brief_by_guid(guid)
    if cb and cb.get("title"):
        return cb["title"]
    b = store.get_title_by_guid(guid)
    if b and b.get("title"):
        return b["title"]
    # [p14] find_brief_by_guid 依赖海量库路由缓存，路由刷新后会 miss；
    # 再兜一层 catalog 身份索引，避免"查不到片名 → 绑定直接放弃 → 永远空"。
    try:
        cid = catalog.identity_of_guid(guid)
        if cid and cid.get("title"):
            return str(cid["title"])
    except Exception:  # noqa: BLE001
        pass
    return ""


# 二级目录快源未命中后的全源兜底在途去重（guid）
_FOLDER_FULL_FB: set[str] = set()


def _inherit_lib_identity(guid: str, bound: dict) -> None:
    """冷片按片名搜源绑定时，继承其来源目录的库身份（chart/catalog 标记）。

    搜索聚合出的 brief 本身不带库归属；不继承的话，海量库冷片绑定后就认不出
    所属媒体库（TMDB 按库识别等会漏掉）。纯本地反查、零网络，只补展示层身份
    字段，不改 guid/线路/播放链。"""
    try:
        meta = chart_cache.get_guid(guid)
        if meta:
            bound["chart"] = {"title": meta.get("title", ""),
                              "cat": meta.get("cat", ""),
                              "cover": meta.get("cover", ""),
                              "rating": meta.get("rating", 0)}
            if meta.get("id"):
                bound["douban_id"] = str(meta["id"])
            return
        cb = catalog.find_brief_by_guid(guid)
        if cb is None:
            cb = catalog.identity_of_guid(guid)
        if cb:
            for k in ("catalog_cat", "catalog_scope", "catalog_source"):
                if cb.get(k) is not None:
                    bound[k] = cb[k]
    except Exception:
        pass


def _merge_prefer_more_lines(bound: dict) -> None:
    """[p19] 二次绑定不降级：同 guid 已存的 brief 若带更全的线路，把旧线路并进新
    brief（同 line key 取集数更多者），避免快源只回 1~2 条线路时把先前聚合到的多
    线路结果整条覆盖掉，播放页「切换线路」变少。只增不减。"""
    try:
        old = store.get_title_by_guid(bound.get("guid") or "")
    except Exception:
        old = None
    if not old:
        return
    old_lines = old.get("lines") or {}
    if not old_lines:
        return
    new_lines = bound.get("lines")
    if not isinstance(new_lines, dict):
        new_lines = {}
        bound["lines"] = new_lines
    for k, eps in old_lines.items():
        cur = new_lines.get(k)
        if cur is None or len(eps or []) > len(cur or []):
            new_lines[k] = eps


def _schedule_folder_full_fallback(guid: str, title: str, want_year: str) -> None:
    """快源未命中时后台跑一次全源搜索并挂到该 guid，不阻塞当前请求。"""
    old = store.get_title_by_guid(guid) or {}
    # 空 lines 的 brief 不能当作“已绑定”：旧逻辑会因此永远跳过兜底，
    # 页面一直 0 条线路，重启清空 store 后才恢复。
    if guid in _FOLDER_FULL_FB or (old.get("lines") or {}):
        return
    _FOLDER_FULL_FB.add(guid)

    async def _job():
        try:
            async with _folder_bind_sem():
                briefs = await asyncio.wait_for(
                    _aggregate_briefs(_bind_search_title(title), _CHART_BIND_MAXN,
                                      **_full_search_kwargs(20)), timeout=30)
            pick = _pick_folder_brief(title, want_year, briefs)
            if pick is not None:
                bound = dict(pick)
                bound["guid"] = guid
                _inherit_lib_identity(guid, bound)
                _merge_prefer_more_lines(bound)
                store.remember_merged([bound])
        except Exception:
            pass
        finally:
            _FOLDER_FULL_FB.discard(guid)

    asyncio.create_task(_job())


_FOLDER_ENRICH: set[str] = set()


def _schedule_folder_enrich(guid: str, title: str, want_year: str) -> None:
    """[p16] 快源命中后的后台补线：全源再聚合一次，线路变多就覆盖绑定。

    首开为了快只用快源（3s 内回来的），慢源(暴风/量子/红牛/电影天堂)常赶不上，
    于是绑定里只有 2~3 条线且会一直留着。这里不阻塞首开，后台补齐；用户下次
    进入或下拉刷新即可看到完整线路。
    """
    if not title or guid in _FOLDER_ENRICH:
        return
    _FOLDER_ENRICH.add(guid)

    async def _job():
        try:
            old = store.get_title_by_guid(guid) or {}
            old_n = len(old.get("lines") or {})
            async with _folder_bind_sem():
                full = await asyncio.wait_for(
                    _aggregate_briefs(_bind_search_title(title), _CHART_BIND_MAXN,
                                      **_full_search_kwargs(25)), timeout=35)
            pick = _pick_folder_brief(title, want_year, full)
            if pick is None:
                return
            bound = dict(pick)
            bound["guid"] = guid
            _inherit_lib_identity(guid, bound)
            _merge_prefer_more_lines(bound)
            new_n = len(bound.get("lines") or {})
            if new_n <= old_n:
                return
            store.remember_merged([bound])
            _log.info("folder enrich: %r %s lines %d -> %d",
                      title, guid, old_n, new_n)
        except Exception:  # noqa: BLE001
            pass
        finally:
            _FOLDER_ENRICH.discard(guid)

    try:
        asyncio.create_task(_job())
    except RuntimeError:
        _FOLDER_ENRICH.discard(guid)


def _start_folder_bind(guid: str, *, force: bool = False) -> asyncio.Future:
    """启动（或复用）某 guid 的二级目录绑定单飞任务，返回其 Future。

    force=True 用于用户下拉刷新：取消旧任务并递增代际，旧任务即使稍后返回也
    不会覆盖新结果；同时避免旧/新两次全源搜索并发把网关压出 502。
    """
    if force:
        old_task = _FOLDER_BIND_TASK.pop(guid, None)
        if old_task is not None and not old_task.done():
            old_task.cancel()
        old_fut = _FOLDER_BIND_FUT.pop(guid, None)
        if old_fut is not None and not old_fut.done():
            old_fut.set_result(None)
        _FOLDER_BIND_GEN[guid] = _FOLDER_BIND_GEN.get(guid, 0) + 1
        try:
            store._titles.pop(guid, None)
            store._orig.pop(guid, None)
            store._rebuild_index()
        except Exception:  # noqa: BLE001
            pass

    existing = store.get_title_by_guid(guid)
    # 只有“真的有线路”才算已绑定。空 lines 的 brief 必须重新搜索，否则会
    # 永久卡在 0 条线路，只有重启清空 store 才能恢复。
    if existing and (existing.get("lines") or {}):
        f = asyncio.get_event_loop().create_future()
        f.set_result(existing)
        return f
    fut = _FOLDER_BIND_FUT.get(guid)
    if fut is not None:
        return fut
    mygen = _FOLDER_BIND_GEN.get(guid, 0) + 1
    _FOLDER_BIND_GEN[guid] = mygen
    fut = asyncio.get_event_loop().create_future()
    _FOLDER_BIND_FUT[guid] = fut

    async def _work():
        _deadline = time.monotonic() + _FOLDER_BIND_WAIT
        acquired = False
        try:
            # 全局有界并发：同一时刻最多 6 个冷片绑定 × 全源扇出。
            await _folder_bind_sem().acquire()
            acquired = True
            title = _folder_title_hint(guid)
            if not title:
                _log.info("folder bind: no title hint, give up: %s", guid)
                return
            # 带“第 N 季”的媒体库名用基础片名搜源，季号由 _pick 严格校验。
            _keyword = _bind_search_title(title)
            # [p14] 快源阶段硬超时不再走外层 except 直接放弃：继续跑全源阶段，
            # 否则"稍有并发 → 快源超时 → 返回空"，正是首次进入看不到线路的主因。
            try:
                briefs = await asyncio.wait_for(
                    _aggregate_briefs(_keyword, _CHART_BIND_MAXN, fast_only=True,
                                      soft_timeout=_FOLDER_FAST_SOFT, include_t4=False,
                                      # 二级目录交互入口：最快源(lzi ~0.46s)给够首屏量即提前
                                      # 返回；同时给足硬超时（覆盖并发争用下的慢返回），
                                      # 避免本来能命中的快源搜索被短超时截断而返回空。
                                      early_min_wait=_FOLDER_EARLY_WAIT,
                                      early_min_results=_FOLDER_EARLY_RESULTS),
                    timeout=_FOLDER_FAST_HARD)
            except asyncio.TimeoutError:
                _log.info("folder bind: fast-phase timeout %s (%.1fs), "
                          "falling back to full search", guid, _FOLDER_FAST_HARD)
                briefs = []
            want_year = str((chart_cache.get_guid(guid) or {}).get("year") or
                            (catalog.find_brief_by_guid(guid) or {}).get("year") or "")
            # 复用榜单匹配规则：允许国语/粤语等语言后缀，拒绝任意包含误绑。
            pick = _pick_folder_brief(title, want_year, briefs)
            # 快源未命中：在总预算的剩余窗口内立即补一次全源（含慢源）。
            # 关键：关闭早停。否则快源先返回的 15+ 条模糊结果会取消仍在途的
            # 慢源，而冷片往往只有慢源才有精确同名结果，最终绑定 0 条线路。
            full_attempted = False
            if pick is None:
                _left = _deadline - time.monotonic()
                if _left > 0.3:
                    full_attempted = True
                    try:
                        full = await asyncio.wait_for(
                            _aggregate_briefs(_keyword, _CHART_BIND_MAXN,
                                              **_full_search_kwargs(_left)),
                            timeout=_left)
                        pick = _pick_folder_brief(title, want_year, full)
                    except Exception:
                        pick = None
            if pick is not None:
                if _FOLDER_BIND_GEN.get(guid) != mygen:
                    return
                bound = dict(pick)
                bound["guid"] = guid
                _inherit_lib_identity(guid, bound)
                _merge_prefer_more_lines(bound)
                store.remember_merged([bound])
                schedule_prewarm_title(guid, 0)
                # 快源命中时才需要后台补全全源；若刚才已经跑过全源兜底，
                # 再补一次只会重复扇出、把网关压慢。
                if not full_attempted:
                    _schedule_folder_enrich(guid, title, want_year)
                if not fut.done():
                    fut.set_result(bound)
            else:
                # 实时预算耗尽仍无：后台静默再跑一次全源（含慢源），命中后落库，
                # 用户重进/客户端自动重拉即有，去重避免压源站。全源搜索受
                # _FOLDER_BIND_SEM 限流，不会与其它冷片绑定一起打爆网关。
                _schedule_folder_full_fallback(guid, title, want_year)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            if acquired:
                _folder_bind_sem().release()
            if _FOLDER_BIND_GEN.get(guid) == mygen:
                _FOLDER_BIND_FUT.pop(guid, None)
                _FOLDER_BIND_TASK.pop(guid, None)
                if not fut.done():
                    fut.set_result(None)

    task = asyncio.create_task(_work())
    _FOLDER_BIND_TASK[guid] = task
    return fut


def prefetch_folder_binding(guid: str) -> None:
    """非阻塞预绑定：folder 详情请求时提前触发，利用详情→列表的时间窗完成搜索。

    已绑定/已在途则直接复用，不重复扇出；调用方无需 await。"""
    try:
        if (store.get_title_by_guid(guid) or {}).get("lines"):
            return
        _start_folder_bind(guid)
    except Exception:
        pass


async def ensure_folder_bound(guid: str, *, force: bool = False) -> dict | None:
    """二级线路墙按需绑定：保证该 guid 在 store 有可播放线路。

    已绑定直接返回；空 lines 的旧记录视为未绑定并重新搜索。force=True 时
    取消旧任务、清掉旧缓存后强制全源重绑（下拉刷新/线路为空的兜底）。
    仅用同名同年匹配，绝不放宽到错片。"""
    existing = store.get_title_by_guid(guid)
    if existing and (existing.get("lines") or {}) and not force:
        return existing
    fut = _start_folder_bind(guid, force=force)
    try:
        await asyncio.wait_for(asyncio.shield(fut), timeout=_FOLDER_BIND_WAIT)
    except Exception:
        pass
    return store.get_title_by_guid(guid)


def chart_guid_by_media(mg: str) -> str:
    """识别请求路径里的 mg 是否属于榜单/热门片。mg 可能【本身就是 chart guid】
    （媒体库直进），也可能是其确定性 media_guid（详情页进入/已绑定），二者都要认。"""
    if mg and chart_cache.is_chart_guid(mg):
        return mg
    og = _PENDING_MEDIA_CHART.get(mg) or store.online_guid_by_media(mg)
    if og and chart_cache.is_chart_guid(og):
        return og
    # 重启后 _PENDING_MEDIA_CHART 已清空、记录也未绑定：mg 是 media_guid(chart_guid)
    # 的确定性哈希，直接在榜单缓存里反查，保证占位自修复通道仍能找到并触发绑定。
    return _chart_guid_scan(mg)


def _chart_guid_scan(mg: str) -> str:
    try:
        for cat, _t, _c in chartmod.CHART_CATEGORIES:
            for it in chart_cache.items(cat):
                g = it.get("guid")
                if g and (media_guid(g) == mg or video_guid(g) == mg):
                    return g
    except Exception:
        return ""
    return ""


def _title_for_media(mg: str) -> str:
    """media/video guid → 片名。优先用已绑定记录；未绑定时在榜单缓存里反查，
    供手切网盘线（不依赖 CMS 绑定）按片名搜索转存。"""
    try:
        b = store.resolve_media_guid(mg)
        t = (b or {}).get("title") or (b or {}).get("ep_title") or ""
        if t:
            return t
        og = chart_guid_by_media(mg)
        if og:
            for cat, _t, _c in chartmod.CHART_CATEGORIES:
                for it in chart_cache.items(cat):
                    if it.get("guid") == og:
                        return str(it.get("title") or "")
    except Exception:
        return ""
    return ""


# 普通库片“补齐全网同名线路”的后台状态（与榜单绑定分开，避免误判失败）：
# og -> 上次尝试时间。成功合并更多线路后线路已在记录内，可短周期复查新源。
_LINE_FILL_TS: dict[str, float] = {}
_LINE_FILL_TTL = 10 * 60
_LINE_FILL_MIN = 6   # 记录内线路数达到该值即视为已较全，不再补
# 补线并发闸门：高负载/批量浏览时避免几十个聚合任务同时抢占事件循环，
# 把海报/播放请求拖到十几秒。限制同时在途的补线任务数。
_LINE_FILL_SEM = asyncio.Semaphore(2)
_LINE_FILL_INFLIGHT = 0


def start_fill_lines(og: str) -> bool:
    """仅做同名同年线路数据聚合，不改变242的竞速/选线/清单/分片策略。
    最多2个后台任务；首次播放仍先用现有线路，聚合完成后重开线路菜单显示全集。"""
    if not og or chart_cache.is_chart_guid(og):
        return False
    now = time.time()
    if now - _LINE_FILL_TS.get(og, 0) < _LINE_FILL_TTL:
        return False
    cur = store.get_title_by_guid(og) or {}
    if len(cur.get("lines") or {}) >= _LINE_FILL_MIN:
        _LINE_FILL_TS[og] = now
        return False
    _LINE_FILL_TS[og] = now

    async def work():
        global _LINE_FILL_INFLIGHT
        async with _LINE_FILL_SEM:
            _LINE_FILL_INFLIGHT += 1
            try:
                await _fill_lines_work(og, cur)
            finally:
                _LINE_FILL_INFLIGHT -= 1

    asyncio.create_task(work())
    return True


async def _fill_lines_work(og: str, cur: dict) -> None:
    """单个补线任务的实际工作（从 start_fill_lines 拆出，便于并发闸门控制）。"""
    try:
        title = cur.get("title") or ""
        want_year = str(cur.get("year") or "")
        want = _norm_title(title)
        if not want:
            return
        async with _folder_bind_sem():
            briefs = await asyncio.wait_for(
                _aggregate_briefs(_bind_search_title(title), maxn=20,
                                  fast_only=True, include_t4=False,
                                  **_full_search_kwargs(12)),
                timeout=20)
        # 选同名同部：规范名【完全相等】；年份强一致——当前记录有年份时只接受
        # 同年候选（候选缺年份也不并入），双方都缺年份才放宽，防止同名不同片串源。
        pick = None
        for b in briefs:
            nb = _norm_title(b.get("title", ""))
            by = str(b.get("year") or "")
            if nb != want:
                continue
            if (want_year or by) and by != want_year:
                continue
            if pick is None or len(b.get("lines") or {}) > \
                    len(pick.get("lines") or {}):
                pick = b
        if not pick:
            return
        merged = dict(cur)
        lines = dict(cur.get("lines") or {})
        added = 0
        for lk, eps in (pick.get("lines") or {}).items():
            if not eps or lk in lines:
                continue
            lines[lk] = eps
            added += 1
        if not added:
            return
        merged["lines"] = lines
        # 保持当前记录身份（og 不变，播放链/历史不断），只扩充线路
        merged["guid"] = og
        store.remember_merged([merged])
        _log.info("补线: 《%s》 +%d 条 (共 %d 条线路)",
                  title, added, len(lines))
        # 补进了更多源后重选本片最快线：
        #  - 此前【没有任何预测】（首探时目录片只有单一源/尚无廉价 m3u8，未形成冠军）
        #  - 或只预测到慢档（≥SLOW_SEC）
        # 都要清掉并在更全的候选里重新预热，否则这类片补线后永远不会再被预热，
        # 首次点击只能现场冷竞速 ~2.4s。
        try:
            ekey = f"{og}|0"
            lat = linepredict.latency(ekey)
            if lat is None or lat >= linepredict.SLOW_SEC:
                if lat is not None:
                    linepredict.invalidate(ekey)
                linepredict.clear_inflight(ekey)
                schedule_prewarm_title(og, 0)
        except Exception:
            pass
    except asyncio.TimeoutError:
        # 高负载下补线超时是常态，降级为 debug，不打 traceback 刷屏/占用 IO
        _log.debug("补线超时 og=%s", og)
    except Exception:
        _log.debug("补线失败 og=%s", og, exc_info=True)


async def resolve_chart_by_media(mg: str) -> dict | None:
    """播放页内用 media_guid 找回榜单片并等待其后台绑定完成。"""
    target = store.resolve_media_guid(mg)
    if target:
        return target
    og = chart_guid_by_media(mg)
    if og:
        await resolve_chart(og)
        _PENDING_MEDIA_CHART.pop(mg, None)
        return store.resolve_media_guid(mg)
    return None


def _instant_play_response(mg: str, body_video_guid: str = ""):
    """榜单源尚未绑定时的瞬时播放返回：先把播放器带进加载页，真正匹配延后到 preset。"""
    play_link = f"{ONLINE_PREFIX}/{mg}/preset.m3u8?index=0"
    return JSONResponse({"code": 0, "msg": "", "data": {
        "audio_guid": "", "audio_index": -1, "hls_time": 6,
        "is_subtitle_external": 0, "media_guid": mg,
        "play_link": play_link, "subtitle_guid": "", "subtitle_index": -1,
        "subtitle_link": "", "video_guid": body_video_guid or vg_for(mg),
        "video_index": 0, "wrapper": "HLS",
        "non_fatal_errno": None, "video_encoder": "",
        "not_supported_resolution": "", "supported_highest_resolution": ""}})


def _instant_stream_payload(mg: str):
    """与 _instant_play_response 配套：只返回最小可播元数据，绝不等待搜源。"""
    f = {
        "guid": mg, "path": "在线/加载中.m3u8", "file_name": "加载中.m3u8",
        "size": 0, "timestamp": 0, "type": 1, "sort_num": 0, "can_play": 1,
        "play_error": "", "create_time": 0, "update_time": 0,
        "parent_fv_guid": "", "file_birth_time": 0, "progress_thumb_hash_dir": "",
    }
    v = {
        "media_guid": mg, "title": "", "guid": vg_for(mg),
        "resolution_type": "1080p", "color_range_type": "SDR",
        "codec_name": "h264", "codec_type": "video", "color_range": "tv",
        "profile": "High", "index": 0, "width": 1920, "height": 1080,
        "coded_width": 0, "coded_height": 0, "display_aspect_ratio": "16:9",
        "pix_fmt": "yuv420p", "level": "40", "color_space": "",
        "color_transfer": "", "color_primaries": "", "duration": 0,
        "dv_profile": 0, "refs": 1, "r_frame_rate": "25 fps",
        "avg_frame_rate": "25 fps", "bits_per_raw_sample": "8", "bps": 0,
        "progressive": 1, "bit_depth": 8, "wrapper": "HLS",
        "create_time": 0, "update_time": 0, "rotation": 0, "ext1": 0,
        "is_bluray": False,
    }
    return {
        "files": [f], "video_streams": [v], "audio_streams": [],
        "subtitle_streams": [], "qualities": [], "cloud_storage_info": None,
    }


def _instant_stream_response(mg: str):
    return JSONResponse({"code": 0, "msg": "",
                         "data": _instant_stream_payload(mg)})


def _no_source_response():
    # 明确属于我们的在线榜单片、但源解析失败/暂无线路：返回本地可识别错误，
    # 不能转发官方（它不认识虚拟 media guid，会报“权限不足/Auth Failed”）。
    return JSONResponse({"code": 4001, "msg": "暂无可用在线片源，请稍后重试或切换其他影片",
                         "data": None}, status_code=200)


def hot_cat_title(cat: str) -> str:
    for c, title, _ in HOT_CATEGORIES:
        if c == cat:
            return title
    return HOT_DEFAULT_TITLE


def hot_cat_category(cat: str) -> str:
    for c, _, mdbcat in HOT_CATEGORIES:
        if c == cat:
            return mdbcat
    return "Mix"


def is_hot_guid(guid: str) -> bool:
    return guid in HOT_GUID_CAT or guid == HOT_LEGACY_GUID


def b64e(u: str) -> str:
    return base64.urlsafe_b64encode(u.encode()).decode().rstrip("=")


def b64d(s: str) -> str:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode()


async def lifespan(app: FastAPI):
    # 上一轮进程留下的转码切片已无主，开机清掉，避免 state 目录越积越大
    try:
        hgtrans.stop_all()
    except Exception:  # noqa: BLE001
        pass
    # 先从磁盘恢复榜单/热门缓存：重启后内存为空，若不 load，热门媒体库的
    # media_guid 无法反查到 chart_guid（chart_guid_by_media/_chart_guid_scan 都依赖
    # 这份缓存），hls_main 拿不到任何线路、只能一直回“加载中”占位；海量媒体库不依赖
    # 榜单缓存故表现为秒播。磁盘恢复是同步本地 IO，先让热门库立即可用，后台再联网刷新。
    try:
        chart_cache.load()
    except Exception as exc:  # noqa: BLE001
        _log.warning("chart cache load on startup failed: %s", exc)
    # 方案B：从磁盘恢复榜单绑定（线路），重启后热门片无需重新全网搜源
    try:
        _n = _restore_chart_bindings()
        if _n:
            _log.info("chart bindings restored on startup: %d", _n)
    except Exception as exc:  # noqa: BLE001
        _log.warning("chart binding restore failed: %s", exc)
    # 方案B：同时恢复冠军线记忆（重启即秒播，不用现建播放清单）
    try:
        if prewarm_persist_mode():
            linepredict.set_persist(True)
    except Exception:  # noqa: BLE001
        pass
    app.state.up = httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds=UPSTREAM_SOCK),
        timeout=httpx.Timeout(120), trust_env=False)
    app.state.ext = httpx.AsyncClient(
        timeout=httpx.Timeout(30), trust_env=False, follow_redirects=True)
    # 海报专用客户端：与预热/播放的 ext 连接池隔离，避免全量预热等后台任务耗尽连接
    # 或污染 keepalive 后海报请求被拖到几十秒。限制并发连接，读超时单独收窄。
    app.state.poster_http = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=8.0, read=15.0, write=10.0, pool=5.0),
        trust_env=False, follow_redirects=True,
        limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))
    app.state.stop_hot = asyncio.Event()
    # 红果转码会话回收：空闲 3 分钟的 ffmpeg 进程由它统一收掉
    app.state.hgtrans_task = asyncio.create_task(hgtrans.janitor())
    app.state.hot_task = asyncio.create_task(_hot_worker(app))
    # 重启后后台预热热门四库首屏（纯 CMS 冠军线），消除冷启动首批片慢/无线路
    app.state.startup_warm = asyncio.create_task(startup_prewarm_hot())
    # 红果库快照开机即用：内核 /latest 单次 6~50 秒，重启后若无持久快照，
    # 第一次打开红果库必然长时间空白。先读磁盘快照，再交给后台预热刷新。
    try:
        hgi.restore_snapshot()
    except Exception:  # noqa: BLE001
        _log.warning("红果库快照恢复失败", exc_info=True)
    # 红果内核就绪后按板块串行预热：冷启动首轮并发取数极易集体读超时，
    # 提前在后台把各板块取进快照，避免用户看到残缺的红果库
    app.state.hg_warm = asyncio.create_task(hgi.warmup())

    # 源健康画像：每 5 分钟把内存统计落盘一次（热路径零 IO）
    async def _health_flush_loop():
        while True:
            await asyncio.sleep(300)
            try:
                await asyncio.to_thread(sourcehealth.flush)
            except Exception:
                pass
    app.state.health_task = asyncio.create_task(_health_flush_loop())


    # 后台只读检查 GitHub 更新（仅提示，绝不自动安装）
    app.state.stop_update = asyncio.Event()
    app.state.update_task = asyncio.create_task(
        updater.periodic_loop(app.state.stop_update))

    # 订阅按各自周期有界刷新：单次≤5、并发≤2、连续失败3次暂停；
    # 失败保留旧源，不在起播/搜索关键路径执行。
    async def _refresh_subscription(url: str):
        class _Req:
            async def json(self):
                return {"url": url}
        resp = await ext_import_subscription(_Req())
        if resp.get("code") != 0:
            raise RuntimeError(resp.get("msg") or "订阅刷新失败")
    import subscriptions as _subs
    app.state.subscription_task = _subs.start_scheduler(_refresh_subscription)

    # 「插件与工作流」兼容层定时调度：独立 asyncio 单协程循环，不占默认线程池、
    # 不参与播放/搜索/海报链路；启动失败只 warning，绝不影响主程序。
    try:
        from mpcompat import scheduler as _mp_scheduler
        _mp_scheduler.ensure_started()
    except Exception as exc:  # noqa: BLE001
        _log.warning("mpcompat scheduler start failed: %s", exc)

    # 不再创建 Android resident/autostart 任务。

    try:
        yield
    finally:
        app.state.stop_hot.set()
        try:
            from mpcompat import scheduler as _mp_scheduler
            await _mp_scheduler.shutdown()
        except Exception:  # noqa: BLE001
            pass
        app.state.hot_task.cancel()
        try:
            app.state.hg_warm.cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            await app.state.hot_task
        except (asyncio.CancelledError, Exception):
            pass
        try:
            app.state.health_task.cancel()
        except Exception:
            pass
        try:
            await asyncio.to_thread(sourcehealth.flush)
        except Exception:
            pass
        try:
            app.state.stop_update.set()
            app.state.update_task.cancel()
            await app.state.update_task
        except (asyncio.CancelledError, Exception):
            pass
        if t4_media is not None:
            await t4_media.metadata.close()
        await app.state.up.aclose()
        await app.state.ext.aclose()
        try:
            await asyncio.to_thread(store.close)
        except Exception:
            pass


async def _hot_worker(app: FastAPI):
    """榜单 + 海量库路由后台刷新。启动先读旧缓存，稍等再刷新；之后按配置轮询。"""
    await asyncio.sleep(4)
    while not app.state.stop_hot.is_set():
        cfg = config.get()
        charts_on = cfg.get("hot_library_enabled", True)
        catalog_on = cfg.get("catalog_library_enabled", True)
        interval = max(1800, int(cfg.get("hot_refresh_interval", 6 * 3600)))
        if charts_on and chart_cache.stale(interval):
            try:
                await asyncio.wait_for(chart_cache.refresh(force=True),
                                       timeout=chartmod.REFRESH_TIMEOUT)
            except asyncio.TimeoutError:
                _log.warning("chart refresh timed out; keeping previous cache")
            except Exception as exc:
                _log.warning("chart refresh failed, keeping previous cache: %s", exc)
        if catalog_on and catalog.routes_stale():
            try:
                await asyncio.wait_for(
                    catalog.refresh_routes(config.enabled_sources()),
                    timeout=90)
            except Exception as exc:
                _log.warning("catalog routes failed: %s", exc)
        try:
            await asyncio.wait_for(app.state.stop_hot.wait(), timeout=300)
        except asyncio.TimeoutError:
            pass


import hongguo as hongguo_mod
import hginject as hgi

app = FastAPI(lifespan=lifespan)

import logging
_log = logging.getLogger("fnmedia")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
# 关闭 httpx/httpcore 每条请求一行的 INFO 噪音（建库/资源站轮询会刷爆日志）；
# 保留我们自己在 uvicorn/fnmedia logger 中打印的访问日志。
for _noisy in ("httpx", "httpcore", "httpcore.http11", "httpcore.connection",
               "httpcore._sync.connection", "httpcore._async.connection"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


def _diagnostic_query(request: Request) -> str:
    return urllib.parse.urlencode([
        (k, "<redacted>" if k.lower() in (
            "playlink", "play-link", "token", "authorization") else v)
        for k, v in request.query_params.multi_items()])


@app.middleware("http")
async def _access(request: Request, call_next):
    started = time.monotonic()
    # 在线播放历史按飞牛账号分区（issue #5）：为本次请求设置当前用户上下文。
    # fnusers 带 30s 缓存，识别失败/无 token 落到全局分区，行为同旧版。
    # /v/api/v1/media/range 也必须识别账号：它在这里计算 iOS 续播 start，
    # 漏掉该前缀会读空的全局历史并额外启动一路从 0 秒下载的 ffmpeg。
    _hist_tokens = None
    try:
        if request.url.path.startswith(("/v/api/v1/play/", "/v/api/v1/item/",
                                        "/v/api/v1/play", "/v/api/v1/media/",
                                        "/v/media/online", "/v/api/ext/skip-marks")):
            _u = fnusers.resolve(request)
            if _u.get("known"):
                _hist_tokens = histmod.set_current_user(
                    _u.get("guid"), bool(_u.get("is_admin")))
    except Exception:
        _hist_tokens = None
    try:
        resp = await call_next(request)
    finally:
        if _hist_tokens is not None:
            histmod.reset_current_user(_hist_tokens)
    p = request.url.path
    if "/api/" in p or p.startswith(ONLINE_PREFIX) or p.startswith("/v/media"):
        query = _diagnostic_query(request)
        _log.info("%s %s -> %s client=%s elapsed_ms=%d", request.method,
                  (p + ("?" + query if query else ""))[:120],
                  resp.status_code, _client_of(request).label,
                  int((time.monotonic() - started) * 1000))
    _live_record(request, resp.status_code, p, resp)
    return resp


# 实时诊断：需要展示的播放链路路径 -> 阶段标签
_LIVE_STAGES = [
    ("/v/api/v1/mediadb/list", "library", "local"),
    ("/v/api/v1/mdb/", "library", "local"),
    ("/v/api/v1/mediadb/sum", "library", "mixed"),
    ("/v/api/v1/item/list", "browse", "local"),
    ("/v/api/v1/search/list", "search", "mixed"),
    ("/v/api/v1/item/", "detail", "mixed"),
    ("/v/api/v1/season/list", "season", "local"),
    ("/v/api/v1/episode/list", "episode", "local"),
    ("/v/api/v1/stream/list", "streams", "local"),
    ("/v/api/v1/play/info", "play", "local"),
    ("/v/api/v1/stream", "play", "local"),
    ("/v/api/v1/play/play", "play", "local"),
    ("/v/api/v1/media/range/", "media", "local"),
    ("/v/api/v1/favorite/list", "favorite", "mixed"),
    ("/v/api/v1/play/list", "history", "mixed"),
]
# 即使走了官方透传，也属于“本地与官方合并”的路径（不能简单判为纯透传）
_LIVE_MERGE_PATHS = {"/v/api/v1/mediadb/list", "/v/api/v1/mediadb/sum",
                     "/v/api/v1/search/list",
                     "/v/api/v1/favorite/list", "/v/api/v1/play/list"}


def _live_stage(p: str):
    for pref, stage, origin in _LIVE_STAGES:
        if p.startswith(pref):
            return stage, origin
    # 红果接管层：/hgmedia 是 TV/网页真正取流的入口，/hgtrans 是转码切片。
    # 这两条此前没进诊断，所以「TV 报播放错误」时后台一片空白——分不清是
    # 播放器没发请求（客户端拒了载荷），还是发了请求但被我们 404/回退。
    if p.startswith(hgi.MEDIA_PREFIX):
        if p.endswith(".m3u8"):
            return "hls", "local"
        if p.endswith(".ts"):
            return "seg", "local"
        return "media", "local"
    if p.startswith((hgtrans.SEG_PREFIX + "/", hgtrans.SEG_PREFIX_LEGACY + "/")):
        return "seg", "local"
    if p.startswith(ONLINE_PREFIX):
        if p.endswith(".m3u8"):
            return "hls", "local"
        if p.endswith("/seg"):
            return "seg", "local"
        if p.endswith("/direct"):
            return "direct", "local"
        return "media", "local"
    return None, None


def _live_title_for(path: str, query_params) -> str:
    """尽力从播放 URL 的 mg 反查片名，仅用于实时展示。"""
    try:
        if path.startswith(ONLINE_PREFIX):
            mg = path[len(ONLINE_PREFIX) + 1:].split("/", 1)[0]
            tgt = store.resolve_media_guid(mg)
            if tgt:
                return (tgt.get("ep_title") or tgt.get("title") or "")[:40]
        if path.startswith(hgi.MEDIA_PREFIX):
            # 红果 token 自解释，直接标出「第几集」：诊断面板按片名聚合会话，
            # 有名字才能把「TV 这两条请求属于同一次起播」连起来看。
            rly = hgi.parse_media_path(path)
            if rly is not None:
                return (f"红果 第{rly.episode}集" if rly.episode else "红果")
        if path.startswith("/v/api/v1/media/range/"):
            mg = path.rsplit("/", 1)[-1]
            tgt = store.resolve_media_guid(mg)
            if tgt:
                return (tgt.get("ep_title") or tgt.get("title") or "")[:40]
    except Exception:
        pass
    return ""


def _hg_live_note(request: Request, status: int, path: str, resp=None) -> str:
    """红果接管层这一次回了什么：清单几条分片 / 直通原始流 / 302 去哪 / 原因。"""
    note = ""
    ct = str(getattr(resp, "media_type", "") or "").lower()
    try:
        rly = hgi.parse_media_path(path) if path.startswith(hgi.MEDIA_PREFIX) else None
        if rly is not None and getattr(rly, "quality", ""):
            note = f"token档 {rly.quality}｜"
    except Exception:  # noqa: BLE001
        pass
    try:
        if status in (301, 302, 303, 307, 308):
            loc = str(resp.headers.get("location", "")) if resp is not None else ""
            note += "302 跳转 " + ("." + loc.rsplit(".", 1)[-1][:8] if "." in loc else "")
        elif "mpegurl" in ct or path.endswith(".m3u8"):
            body = bytes(getattr(resp, "body", b"") or b"")
            segs = body.count(b"#EXTINF")
            note += f"清单 {segs} 分片" if segs else "回了非 HLS 内容"
        elif "mp2t" in ct or path.endswith(".ts"):
            note += "转码分片"
        elif "mp4" in ct:
            note += "直通原始流(未转码)"
    except Exception:  # noqa: BLE001
        pass
    try:
        lm = hgtrans.last_media()
        why = str(lm.get("why") or "")[:60]
        if why:
            note = (note + "｜" + why).strip("｜")
    except Exception:  # noqa: BLE001
        pass
    return note


def _live_record(request: Request, status: int, path: str, resp=None) -> None:
    try:
        stage, default_origin = _live_stage(path)
        if not stage:
            return
        touched_up = bool(getattr(request.state, "live_upstream", False))
        origin = getattr(request.state, "live_origin", "") or (
            "mixed" if touched_up and path in _LIVE_MERGE_PATHS
            else ("upstream" if touched_up else default_origin))
        title = _live_title_for(path, request.query_params)
        ip = request.headers.get("x-real-ip") or \
            request.headers.get("x-forwarded-for", "").split(",")[0].strip() or \
            (request.client.host if request.client else "")
        note = ""
        if status >= 400:
            note = {403: "源站鉴权拒绝", 404: "无此片源/线路",
                    500: "服务端错误", 502: "上游抓取失败",
                    503: "暂无可播片源", 504: "上游超时"}.get(status, "请求失败")
        elif path.startswith((hgi.MEDIA_PREFIX, "/v/api/ext/hgtrans/")):
            # 红果接管层：把“这次到底回了什么”写进诊断。TV 报「无法播放」时，
            # 这一列就能区分是清单回不去、分片 404，还是压根没走到这一步。
            note = _hg_live_note(request, status, path, resp)
        elif stage in ("play", "streams", "media"):
            # 播放链路上把 JSON 外层关键字摘要带出来（code/play_link/wrapper/duration），
            # 端上“点播放/选集就退回详情”时，光看 200 分不清是哪一步的载荷被判不可播。
            try:
                head = (getattr(resp, "body", b"") or b"")[:4000].decode("utf-8", "ignore")
                if head:
                    m = re.search(r'"code"\s*:\s*(-?\d+)', head)
                    if m:
                        note = "code=%s" % m.group(1)
                    if '"play_link"' in head:
                        note += " link=1"
                    w = re.search(r'"wrapper"\s*:\s*"([^"]*)"', head)
                    if w:
                        note += " wrap=%s" % (w.group(1) or "-")
                    d = re.search(r'"duration"\s*:\s*(\d+)', head)
                    if d and d.group(1) != "0":
                        note += " dur=%s" % d.group(1)
                    if '"files":[]' in head or '"files": []' in head:
                        note += " files=0"
            except Exception:  # noqa: BLE001
                pass
        livemod.record(request.headers.get("user-agent", ""), ip,
                       request.method, path, _diagnostic_query(request), status,
                       origin, title=title, stage=stage, note=note)
    except Exception:
        pass  # 诊断本身绝不影响正常请求


def up_client(req: Request) -> httpx.AsyncClient:
    return req.app.state.up


def ext_client(req: Request) -> httpx.AsyncClient:
    return req.app.state.ext


def self_client(req: Request | None = None) -> httpx.AsyncClient:
    """本应用自调用客户端：经 unix socket 直达自身，端口无关（全端口兼容）。

    惰性构建并缓存于 app.state；supervise 未接管（无 SELF_SOCK）时回退 ext。
    无 Request 的后台任务可传 None，直接用全局 app。
    """
    st = (req.app if req is not None else app).state
    cli = getattr(st, "self_cli", None)
    if cli is not None and not cli.is_closed:
        return cli
    if not os.path.exists(SELF_SOCK):
        return st.ext
    cli = httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds=SELF_SOCK),
        timeout=httpx.Timeout(30), trust_env=False, follow_redirects=True)
    st.self_cli = cli
    return cli


def _poster_http(req: Request) -> httpx.AsyncClient:
    """海报专用客户端（连接池与预热/播放隔离）；未就绪时回退 ext。"""
    try:
        c = req.app.state.poster_http
        if c is not None and not c.is_closed:
            return c
    except Exception:
        pass
    return req.app.state.ext


def src_client(req: Request) -> httpx.AsyncClient:
    """访问资源站取源（搜索/分类/探测/解析播放地址）的客户端。

    遵循「源代理」开关 source_proxy_mode：off 直连 / on 全走代理 /
    auto 直连失败按主机自动切代理。代理 URL 或模式变化时惰性重建。
    媒体分片/海报等流量仍走直连 ext_client，不增加代理带宽。"""
    px = netutil.source_proxy()
    mode = netutil.proxy_mode()
    st = req.app.state
    cur = getattr(st, "src_proxy_key", None)
    key = (mode, px)
    if not hasattr(st, "src") or cur != key:
        old = getattr(st, "src", None)
        # px=None：交给 netutil 按模式构造（auto 时为自适应客户端）
        st.src = netutil.async_client(timeout=30.0)
        st.src_proxy_key = key
        st.src_proxy_url = px
        if old is not None:
            try:
                asyncio.create_task(old.aclose())
            except Exception:
                pass
    return st.src


# 源站/CDN 偶发抖动（keep-alive 失效、瞬时 5xx/429、读超时）在长视频播放中必然出现。
# 一次失败就给播放器 502 会表现为“播到一半弹出播放出错”。所有外站 GET
# （m3u8、分片、密钥、直链）统一走带退避的重试。
_RETRY_STATUS = {429, 500, 502, 503, 504}
_RETRIABLE_EXC = (httpx.TimeoutException, httpx.TransportError)


async def ext_get_retry(req: Request, url: str, headers: dict | None = None,
                        *, tries: int = 3, timeout: float | None = 20.0):
    """带重试的外站 GET。成功（2xx/3xx 或不可重试状态码）即返回；网络异常或
    可重试状态码指数退避后重试，最后一次把原始响应/异常交给调用方。"""
    client = _self_or(ext_client(req), req, url)
    last_exc: Exception | None = None
    r = None
    for attempt in range(tries):
        try:
            r = await client.get(url, headers=headers or {}, timeout=timeout)
            if r.status_code not in _RETRY_STATUS or attempt == tries - 1:
                return r
            await r.aclose()
        except _RETRIABLE_EXC as exc:
            last_exc = exc
        if attempt < tries - 1:
            await asyncio.sleep(0.25 * (2 ** attempt))
    if last_exc is not None:
        raise last_exc
    return r  # type: ignore[return-value]


# 透传上游响应头时必须丢弃的 hop-by-hop / 会与本代理冲突的头。
_HOP_HEADERS = {"connection", "content-length", "content-encoding",
                "transfer-encoding", "keep-alive", "upgrade", "proxy-authenticate",
                "proxy-authorization", "te", "trailers", "host",
                # server/date 由本服务 uvicorn 自行生成；透传上游会出现重复的
                # server/date 同名头，移动/TV 严格播放器可能判为非法响应（http error）。
                "server", "date"}
# 上游资源站常自带 CORS 头；若再叠加我们的 ACAO，会产生重复 Access-Control-* 头，
# 属于非法响应（同名头出现多次且可能取值冲突）。Web 端通常容忍，但移动/TV 的严格
# 播放器会直接判 “http error”。统一丢弃上游 CORS 头，由本服务单点签发。
_UPSTREAM_CORS_HEADERS = {
    "access-control-allow-origin", "access-control-allow-methods",
    "access-control-allow-headers", "access-control-allow-credentials",
    "access-control-max-age", "access-control-expose-headers",
}


def _safe_response_headers(src, drop: "set[str] | None" = None) -> "dict[str, str]":
    """把上游响应头过滤成可安全回传的 latin-1 头字典。

    关键修复：不少资源站会在 Content-Disposition / Set-Cookie / 自定义头里塞中文
    （如 filename="第一集.ts"）。HTTP 头只允许 latin-1，原值直接交给 Starlette 会抛
    UnicodeEncodeError 导致整个响应 500，播放器拉到该分片/清单即“播放出错”。
    这里：①丢 hop-by-hop 与调用方指定头；②值无法 latin-1 编码的头一律丢弃
    （Content-Disposition 对解码无意义），绝不因一个头毁掉整个播放响应。
    """
    blocked = _HOP_HEADERS | _UPSTREAM_CORS_HEADERS | (drop or set())
    out: dict[str, str] = {}
    for k, v in src.items():
        if k.lower() in blocked:
            continue
        try:
            v.encode("latin-1")
        except (UnicodeEncodeError, AttributeError):
            continue  # 非 latin-1（含中文）头：对播放无价值，丢弃
        out[k] = v
    return out


async def ext_get_stream_retry(req: Request, url: str, headers: dict | None = None,
                               *, tries: int = 3, timeout: float | None = 20.0):
    """与 ext_get_retry 相同的退避/状态语义，但不预读响应体。

    仅供普通 HLS 分片做真实边下边传；调用方必须负责关闭响应。需要 AES 解密、
    PNG 剥壳、网盘 Cookie 或非 identity 编码时，仍可 await aread() 后走整段路径。
    """
    client = _self_or(ext_client(req), req, url)
    last_exc: Exception | None = None
    r = None
    for attempt in range(tries):
        try:
            request = client.build_request("GET", url, headers=headers or {},
                                           timeout=timeout)
            r = await client.send(request, stream=True)
            if r.status_code not in _RETRY_STATUS or attempt == tries - 1:
                return r
            await r.aclose()
        except _RETRIABLE_EXC as exc:
            last_exc = exc
            if r is not None:
                try:
                    await r.aclose()
                except Exception:
                    pass
                r = None
        if attempt < tries - 1:
            await asyncio.sleep(0.25 * (2 ** attempt))
    if last_exc is not None:
        raise last_exc
    return r  # type: ignore[return-value]


async def forward_upstream(request: Request) -> Response:
    """原样透传官方后端（走 unix socket）。"""
    # 实时诊断：标记本请求接触过官方后端
    try:
        request.state.live_upstream = True
    except Exception:
        pass
    client = up_client(request)
    url = "http://localhost" + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    body = await request.body()
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("connection", "content-length", "host")}
    headers["Host"] = "localhost"
    try:
        r = await client.request(request.method, url, headers=headers, content=body)
    except Exception as exc:
        return JSONResponse({"code": -1, "msg": f"upstream {type(exc).__name__}", "data": None},
                            status_code=502)
    resp_headers = _safe_response_headers(r.headers)
    return Response(content=r.content, status_code=r.status_code,
                    headers=resp_headers,
                    media_type=r.headers.get("content-type"))


# 需要逐块流式转发的响应类型（视频/文件/媒体流）。这些绝不能整包缓冲，
# 否则本地播放几 GB 的影片会被一次性读进内存，打满 RAM+swap 拖死整机。
_STREAM_CONTENT_TYPE = (
    "video/", "audio/", "application/octet-stream", "application/x-mpegurl",
    "application/vnd.apple.mpegurl", "image/", "multipart/", "binary",
)


def _is_stream_response(headers) -> bool:
    ct = (headers.get("content-type") or "").lower()
    return any(t in ct for t in _STREAM_CONTENT_TYPE)


async def forward_upstream_streaming(request: Request) -> Response:
    """流式原样透传官方后端：逐块转发、不缓冲整文件，支持 Range 拖动。

    本地库视频/下载等大响应必须走这里。仅在判定为大文件/媒体流时流式，
    普通 JSON 仍走缓冲版 forward_upstream（具名 JSON 路由直接调它，不受影响）。
    """
    try:
        request.state.live_upstream = True
    except Exception:
        pass
    client = up_client(request)
    url = "http://localhost" + request.url.path
    if request.url.query:
        url += "?" + request.url.query
    body = await request.body()
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in ("connection", "content-length", "host")}
    headers["Host"] = "localhost"
    # 大文件读取不能受普通 120s 总超时限制：用极宽 read 超时，连接阶段保持短超时。
    stream_timeout = httpx.Timeout(connect=10.0, read=None, write=120.0, pool=10.0)
    req = client.build_request(request.method, url, headers=headers, content=body,
                               timeout=stream_timeout)
    try:
        up = await client.send(req, stream=True)
    except Exception as exc:
        return JSONResponse({"code": -1, "msg": f"upstream {type(exc).__name__}",
                             "data": None}, status_code=502)

    # 仅当能确定是“小响应”时才整包缓冲（普通 JSON API）；媒体/文件、超大响应、
    # 或大小未知（分块）一律流式，绝不把大文件读进内存。
    _SMALL_MAX = 4 * 1024 * 1024
    ct = (up.headers.get("content-type") or "").lower()
    looks_json = ("json" in ct) or ct.startswith("text/") or ct == ""
    try:
        clen = int(up.headers.get("content-length", "-1"))
    except (TypeError, ValueError):
        clen = -1
    buffer_small = (request.method != "HEAD" and looks_json
                    and 0 <= clen <= _SMALL_MAX)
    if buffer_small:
        try:
            data = await up.aread()
            resp_headers = _safe_response_headers(up.headers)
            return Response(content=data, status_code=up.status_code,
                            headers=resp_headers,
                            media_type=up.headers.get("content-type"))
        finally:
            await up.aclose()

    resp_headers = _safe_response_headers(up.headers)
    # 流式透传需保留 length/range/encoding（aiter_raw 是原始字节，与 encoding 一致），
    # 这几个被默认安全过滤丢弃，这里显式补回；播放器拖动(Range)依赖它们。
    for _k in ("content-length", "content-range", "content-encoding",
               "accept-ranges"):
        _v = up.headers.get(_k)
        if _v is not None:
            try:
                _v.encode("latin-1")
                resp_headers[_k] = _v
            except Exception:
                pass

    async def gen():
        try:
            async for chunk in up.aiter_raw(chunk_size=256 * 1024):
                if chunk:
                    yield chunk
        except Exception:
            # 客户端拖动/中断会触发取消：静默结束，连接由 finally 归还
            pass
        finally:
            await up.aclose()

    return StreamingResponse(gen(), status_code=up.status_code,
                             headers=resp_headers,
                             media_type=up.headers.get("content-type"))


# ------------------------------------------------------------- 在线搜索

async def _aggregate_briefs(keyword: str, maxn: int | None = None,
                            fast_only: bool = False,
                            soft_timeout: float | None = None,
                            *, include_t4: bool = True,
                            refresh: bool = False,
                            early_min_wait: float | None = None,
                            early_min_results: int | None = None) -> list[dict]:
    """聚合搜索所有启用源 → 跨源合并 → 去噪/去无直链 → brief 列表（已入库）。
    fast_only=True 时只查秒回的标准 CMS 直链源（跳过加固/drpy 等慢源），供播放
    失败时快速回源，避免被 redroid 慢源拖到网关超时。

    结果进绑定聚合缓存池（按 片名·fast·t4 区分），TTL 内同片名的多次绑定/回源/
    搜索复用同一份聚合结果，并以单飞去重并发扇出，不重复拉取所有源。"""
    cache_key = f"{keyword}\x00{int(bool(fast_only))}\x00{int(bool(include_t4))}"
    loop = asyncio.get_event_loop()
    _hit = None if refresh else _AGG_CACHE.get(cache_key)
    if _hit:
        # [p15] 有结果走 180s；空/无直链结果只认 20s，过期后允许真正重新扇出
        _ttl = AGG_CACHE_TTL if _hit[1] else _AGG_EMPTY_TTL
        if (time.time() - _hit[0]) < _ttl:
            return [dict(b) for b in _hit[1]]
    # refresh=True 用于绑定搜索的网络重试：必须绕过负缓存与旧在途任务，
    # 否则一次偶发空结果会被当成“无源”持续复用。
    _fut = None if refresh else _AGG_INFLIGHT.get(cache_key)
    if _fut is not None and not _fut.done():
        try:
            return [dict(b) for b in await _fut]
        except Exception:
            pass  # 前次扇出失败则自己重试
    fut = loop.create_future()
    _AGG_INFLIGHT[cache_key] = fut
    try:
        result = await __aggregate_briefs_inner(
            keyword, maxn, fast_only, soft_timeout, include_t4,
            early_min_wait=early_min_wait,
            early_min_results=early_min_results)
        # remember_merged 幂等：命中缓存路径也已入库，这里再确保 store 有这些 brief
        try:
            store.remember_merged(result)
        except Exception:
            pass
        _AGG_CACHE[cache_key] = (time.time(), result)
        if len(_AGG_CACHE) > _AGG_CACHE_MAX:
            for _old in list(_AGG_CACHE)[:_AGG_CACHE_MAX // 2]:
                _AGG_CACHE.pop(_old, None)
        if not fut.done():
            fut.set_result(result)
        return [dict(b) for b in result]
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        _AGG_INFLIGHT.pop(cache_key, None)


async def __aggregate_briefs_inner(keyword, maxn, fast_only, soft_timeout,
                                   include_t4, *, early_min_wait=None,
                                   early_min_results=None) -> list[dict]:
    # 可选特性源不进入全局搜索（公开构建下该开关恒关，等价于不过滤）。
    sources = [s for s in config.enabled_sources()
               if not (features.ADULT and s.get("adult"))
               and (include_t4 or s.get("kind") != "t4")]
    if fast_only:
        sources = [s for s in sources
                   if not s.get("guard") and not s.get("guard_native")
                   and not s.get("spider_src")
                   and not str(s.get("id", "")).startswith(("spider-", "drpy-"))
                   and s.get("api")
                   and s.get("id") != "dduo"]
    titles = await providers.search_all(keyword, sources,
                                        soft_timeout=soft_timeout,
                                        budget=5.0 if any(
                                            s.get("kind") == "t4" for s in sources) else None,
                                        early_min_wait=early_min_wait,
                                        early_min_results=early_min_results)
    if maxn is None:
        maxn = int(config.get().get("max_per_keyword", 12))
    # 跨源同名合并：同 规范化片名+年份 聚成一个条目，每个来源各成一条
    # 播放线路（供播放器「切换线路」）；过滤解说/预告/无直链。
    loose_ids = {s["id"] for s in sources if s.get("loose_filter")}
    # T4 search cards intentionally have no episode list. Never merge them by name.
    remote = [inj.brief_of(t) for t in titles if t.locator.get("kind") == "t4"
              and not catalogmod._is_adult_category(t.type_name)
              and not catalogmod.is_redline(t.title, t.remarks)
              and (t.provider in loose_ids or not config.is_junk(t.title, t.remarks))]
    titles = [t for t in titles if t.locator.get("kind") != "t4"]
    groups: dict[tuple, dict] = {}

    # 预筛可分组标题，并统计每个规范片名的年份（加固/爬虫源常缺年份）。
    # 归并规则：年份缺失的结果并入同规范片名“有年份且出现最多”的组，
    # 避免加固源因缺年份单独成组、导致无法作为该影片的可切换线路。
    cand: list = []
    year_votes: dict[str, dict[str, int]] = {}
    junk_fallback: list = []
    for t in titles:
        try:
            if catalogmod.is_redline(t.title, t.remarks):
                continue
        except Exception:
            pass
        if catalogmod._is_adult_category(t.type_name):
            continue
        if t.provider not in loose_ids and config.is_junk(t.title, t.remarks):
            # 新片/未上线片经常全网只有一条「XX预告片」：先留档，若最后一条
            # 正片都没有，再把它们放回来并标注「仅预告」，避免详情页整页空白。
            junk_fallback.append(t)
            continue
        playable = [e for line in t.sources.values() for e in line
                    if e.direct or e.resolve]
        if not playable:
            continue
        nt = _norm_title(t.title)
        cand.append((t, nt, playable))
        if t.year:
            year_votes.setdefault(nt, {})
            year_votes[nt][t.year] = year_votes[nt].get(t.year, 0) + 1

    if not cand and junk_fallback:
        for t in junk_fallback:
            playable = [e for line in t.sources.values() for e in line
                        if e.direct or e.resolve]
            if not playable:
                continue
            if "预告" not in (t.remarks or "") and "花絮" not in (t.remarks or ""):
                t.remarks = (t.remarks + " · 仅预告").strip(" ·") \
                    if t.remarks else "仅预告"
            nt = _norm_title(t.title)
            cand.append((t, nt, playable))
            if t.year:
                year_votes.setdefault(nt, {})
                year_votes[nt][t.year] = year_votes[nt].get(t.year, 0) + 1

    def _group_key_for(ntitle: str, year: str) -> tuple:
        # 年份是不同版本/同名片的硬边界。缺年份的源只与其他【同样缺年份】的同名
        # 结果合并（独立成组），绝不再乐观并入“有年份且票数最多”的组——否则同名的
        # 老片/短片/不同版本会被并进同一菜单，切线路就播成与海报不符的另一部片。
        return (ntitle, year or "")

    for t, nt, playable in cand:
        key = _group_key_for(nt, t.year)
        g = groups.get(key)
        if g is None:
            g = {"rep": t, "lines": {}}
            groups[key] = g
        for lname, eps in t.sources.items():
            play = [e for e in eps if e.direct or e.resolve]
            if not play:
                continue
            lkey = f"{t.provider}::{lname}"
            # 同 key 保留直链更多（更优）者；否则集数更多者
            cur = g["lines"].get(lkey)
            nd_new = sum(1 for e in play if e.direct)
            nd_cur = sum(1 for e in (cur or []) if e.get("direct"))
            if cur is None or nd_new > nd_cur or \
                    (nd_new == nd_cur and len(play) > len(cur)):
                g["lines"][lkey] = [e.__dict__ for e in play]
    # 排序：热门资源优先高质量源（源质量权重），同权重再按可播直链总数（跨线路）降序；
    # 开启「自动优选」时叠加实测健康度（死亡/高失败率/慢源排后，issue #4）。
    prefer_q = bool(config.get().get("prefer_quality_source", True))
    auto_best = bool(config.get().get("auto_best_source", True))
    overrides = config.get().get("source_priority") or {}
    _now_h = time.time()

    # [p27] 搜索相关度：先按结果片名与搜索词的贴近程度分层，再在层内用原有的
    # 源优先级/健康/线路数排序。否则“正主”常被线路更多的无关同名条目挤到后面
    # （README 实测正主首位命中 0/5 → 5/5）。
    _kw_raw = (keyword or "").strip()
    _kw_norm = _norm_title(_kw_raw)
    _kw_toks = [t for t in re.split(r"[\s·・:：,，.。!！?？/|]+", _kw_raw) if t]

    def _query_rank(title: str) -> int:
        raw = (title or "").strip()
        nt = _norm_title(raw)
        if not _kw_norm:
            return 0
        if raw == _kw_raw:
            return 5                      # 原样同名
        if nt == _kw_norm:
            return 4                      # 规范化同名（去标点/年份差异）
        if nt.startswith(_kw_norm):
            return 3                      # 原名前缀（续集/剧集名）
        if _kw_norm in nt:
            return 2                      # 包含搜索词
        if _kw_toks and all(_norm_title(t) in nt for t in _kw_toks):
            return 1                      # 全词命中
        return 0

    def _group_key(g) -> tuple:
        _qr = _query_rank(g["rep"].title)
        lines_n = sum(len(v) for v in g["lines"].values())
        if not prefer_q:
            base = (0, lines_n)
        else:
            pr = providers.source_priority({"id": g["rep"].provider}, overrides)
            base = (pr, lines_n)
        if auto_best:
            # 用该标题首个线路对应的源 key 取健康权重；不健康源的组整体下沉
            any_line = next(iter(g["lines"].keys()), "")
            sk = sourcehealth.source_key_of(any_line)
            grade, avg_lat, fail = sourcehealth.weight(sk, _now_h) if sk else (1, 5.0, 1.0)
            # 把健康档放在质量权重之后、直链数之前：高质量死源也不会排到健康源前太多
            return (_qr, base[0], -grade, lines_n, -fail, -avg_lat)
        return (_qr,) + base

    ordered = sorted(groups.values(), key=_group_key, reverse=True)[:maxn]
    briefs = []
    for g in ordered:
        brief = inj.brief_of(g["rep"])
        brief["lines"] = g["lines"]
        # 预算海报角标：网盘资源名 + 最优线路健康等级（搜索/媒体库海报通用）
        try:
            _pl, _hg, _ = _brief_line_flags(brief)
            brief["_pan"] = _pl
            brief["_health"] = _hg
        except Exception:  # noqa: BLE001
            pass
        briefs.append(brief)
    return store.remember_merged((remote + briefs)[:maxn])


async def online_search(keyword: str, client: httpx.AsyncClient,
                        fast_only: bool = True) -> list:
    now = time.time()
    cache_key = keyword if not fast_only else keyword + "\x00fast"
    if cache_key in _search_cache:
        _c_ts, _c_items = _search_cache[cache_key]
        # [p15] 空结果只认 20s，与聚合层空缓存保持一致，避免一次全源超时把搜索框
        # 冻住 2 分钟（用户重试/换词前先拿到的还是那份空结果）。
        if now - _c_ts < (CACHE_TTL if _c_items else _AGG_EMPTY_TTL):
            return _c_items
    fut = _search_inflight.get(cache_key)
    if fut is None:
        fut = asyncio.get_event_loop().create_future()
        _search_inflight[cache_key] = fut

        async def work():
            try:
                # 全局搜索框走 fast_only：只查秒回的标准 CMS 直链源（实测 ~2.4s
                # 数十条）。若带上几十个 redroid 真机源（加固/spider/drpy），它们
                # 争抢仅有的 3 台设备、单源可能长时间不返回，而搜索 HTTP 预算很短，
                # 会导致整个在线搜索结果为空。真机源在各自媒体库/详情与播放回源里
                # 仍照常使用，不影响其可见性。
                briefs = await _aggregate_briefs(
                    keyword, fast_only=fast_only,
                    # 软超时略小于搜索路由 6s 硬窗口：到时返回已完成源的部分
                    # 结果，避免 gather 全有或全无导致个别慢源拖空整个在线结果。
                    soft_timeout=3.2 if fast_only else None,
                    # [p28] 软超时 5.2→3.2s：App 搜索耐心约 4s，5.2s 时首屏早就被判
                    # 超时；再叠第一批结果早退，避免用户连续输入时前一次请求把整个
                    # 搜索链路占满、后续键入不再发请求。
                    early_min_wait=0.6 if fast_only else None,
                    early_min_results=10 if fast_only else None)
                items = [_get_t4_browser().media_card(b) if
                         b.get("locator", {}).get("kind") == "t4"
                         else _search_card(b)
                         for b in briefs]
                # 搜索结果首屏：后台轻量预测每条片的最快线，点击即秒播（去重/限并发在内部）
                for b in briefs[:10]:
                    if b.get("locator", {}).get("kind") != "t4":
                        schedule_prewarm_title(b.get("guid", ""), 0)
                _search_cache[cache_key] = (time.time(), items)
                if not fut.done():
                    fut.set_result(items)
            except Exception:
                # 客户端断连会让 fut 被取消，此时再 set_result 会抛 InvalidStateError
                if not fut.done():
                    fut.set_result([])
            finally:
                _search_inflight.pop(cache_key, None)

        asyncio.create_task(work())
    return await fut


def _norm_title(t: str) -> str:
    """跨源同名归并的片名规范化：去空白/标点/常见后缀，便于把不同站的同一部片聚到一起。"""
    t = (t or "").strip().lower()
    # 去掉空格与常见分隔标点
    t = re.sub(r"[\s·・:：,，.。!！?？'’\"\-—_()（）\[\]【】]+", "", t)
    # 去掉年份尾缀（年份单独作为合并键）
    t = re.sub(r"(19|20)\d{2}$", "", t)
    return t


_CJK_RE = re.compile(r"[一-鿿]")
# 拼音输入碎片：含音节分隔符 ' 或 ’（gan、gang't、gang'tie'xia）
_PINYIN_SEP_RE = re.compile(r"['’]")


def _should_online(q: str) -> bool:
    """只对"整词"触发在线搜索：
       - 含中文（输入法上屏后）→ 触发
       - 拼音碎片（含 ' 分隔符，或纯小写短音节 ≤6 字符）→ 不触发
       - 英文整词：含空格的多词，或长度 ≥7 的单词（Inception）→ 触发
    """
    if _CJK_RE.search(q):
        return True
    if _PINYIN_SEP_RE.search(q):
        return False
    if " " in q.strip() and len(q.strip()) >= 4:
        return True
    # 纯单词：拼音音节最长 6（zhuang），用 7 作为英文词门槛
    return len(q) >= 7


# ------------------------------------------------------------- 简拼搜索
# 只对「已抓到的片名」做首字母索引：热门库、分类页缓存、store 历史片。
# 远端 CMS 不理解拼音，强行拿 kn 去搜只会空手而归；这里在本地把
# 「名侦探柯南」压成 mztkn，q=kn 命中后缀、q=mz 命中前缀、mztkn 全匹配。
_PY_QUERY_RE = re.compile(r"^[a-z]{2,12}$")
_py_guard = threading.RLock()
_py_seen: dict[str, tuple[str, str]] = {}
_py_entries: list[tuple[str, str]] = []
_PY_MAX = 30000


def _is_pinyin_query(q: str) -> bool:
    s = (q or "").strip().lower()
    return bool(s) and bool(_PY_QUERY_RE.match(s)) and not _CJK_RE.search(s)


def _pinyin_index_add(brief) -> None:
    if not isinstance(brief, dict):
        return
    guid = brief.get("guid")
    title = (brief.get("title") or brief.get("name") or "").strip()
    if not guid or not title:
        return
    old = _py_seen.get(guid)
    if old and old[0] == title:
        return
    key = pinyinit.initials(title)
    _py_seen[guid] = (title, key)
    if len(key) >= 2 and len(_py_entries) < _PY_MAX:
        _py_entries.append((key, guid))


def _pinyin_refresh() -> None:
    """把新抓到的片名增量并入首字母索引；纯内存，零网络。"""
    with _py_guard:
        try:
            for b in hot_cache.items():
                _pinyin_index_add(b)
        except Exception:
            pass
        try:
            for b in catalog.cached_briefs():
                _pinyin_index_add(b)
        except Exception:
            pass
        try:
            for b in store.all_titles():
                _pinyin_index_add(b)
        except Exception:
            pass
        try:
            for cat in ("movie", "tv", "anime", "variety"):
                for b in chart_cache.items(cat):
                    _pinyin_index_add(b)
        except Exception:
            pass


def _pinyin_brief(guid: str) -> dict | None:
    b = store.get_title_by_guid(guid)
    if b:
        return b
    try:
        b = hot_cache.get_guid(guid)
        if b:
            return b
    except Exception:
        pass
    try:
        b = chart_cache.get_guid(guid)
        if b:
            return b
    except Exception:
        pass
    try:
        return catalog.find_brief_by_guid(guid)
    except Exception:
        return None


def _pinyin_titles_local(q: str, limit: int = 3) -> list[str]:
    """简拼在本机索引里命中哪些**片名**（给「拿中文名补搜」用）。

    上游不认拼音：直接拿 gyrq 去问源站，基本搜不到东西。先把 gyrq 还原成
    《诡异入侵》这样的真名，再用真名去搜在线源，才能把这一部的全部线路补齐。
    """
    q = (q or "").strip().lower()
    if not _is_pinyin_query(q):
        return []
    _pinyin_refresh()
    with _py_guard:
        entries = list(_py_entries)
    ranked: list[tuple[float, int, str]] = []
    seen: set[str] = set()
    for key, guid in entries:
        pos = key.find(q)
        if pos < 0:
            continue
        b = _pinyin_brief(guid)
        if not b:
            continue
        title = (b.get("title") or "").strip()
        clean = re.split(r"[·|]", title, maxsplit=1)[0].strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        if key == q:
            score = 400.0
        elif pos == 0:
            score = 300.0
        else:
            score = 200.0 - min(pos, 40) * 3
        ranked.append((score, len(key), clean))
    ranked.sort(key=lambda x: (-x[0], x[1], x[2]))
    return [t for *_x, t in ranked[:max(1, limit)]]


def _pinyin_search_cards(q: str, limit: int = 12) -> list[dict]:
    q = (q or "").strip().lower()
    if not _is_pinyin_query(q):
        return []
    _pinyin_refresh()
    with _py_guard:
        entries = list(_py_entries)
    ranked: list[tuple[float, int, str, dict, bool]] = []
    seen_title: set[str] = set()
    for key, guid in entries:
        pos = key.find(q)
        if pos < 0:
            continue
        b = _pinyin_brief(guid)
        if not b:
            continue
        loc = (b.get("locator") or {}).get("kind")
        if loc == "hg":
            continue
        is_chart = False
        if not b.get("lines") and loc != "t4":
            # 榜单条目还没绑定播放源：仍是可点的搜索卡，点进详情再搜源。
            try:
                is_chart = chart_cache.get_guid(guid) is not None
            except Exception:
                is_chart = False
            if not is_chart:
                continue
        title = (b.get("title") or "").strip()
        clean = re.split(r"[·|]", title, 1)[0].strip()
        if clean in seen_title:
            continue
        seen_title.add(clean)
        if key == q:
            score = 400.0
        elif pos == 0:
            score = 300.0
        else:
            score = 200.0 - min(pos, 40) * 3
        score -= len(key) * 0.4
        ranked.append((score, len(clean), guid, b, is_chart))
    ranked.sort(key=lambda x: (-x[0], x[1], x[2]))
    out: list[dict] = []
    for _score, _n, _guid, b, is_chart in ranked[:limit]:
        try:
            if is_chart:
                row = chart_card(b)
                row["title"] = inj.ONLINE_TAG + (row.get("title") or "")
                out.append(row)
            elif (b.get("locator") or {}).get("kind") == "t4":
                out.append(_get_t4_browser().media_card(b))
            else:
                out.append(_search_card(b))
        except Exception:
            continue
    return out



# ------------------------------------------------------------- 在线热门媒体库

def _brief_line_flags(brief: dict) -> tuple[str, int | None, set]:
    """扫描 brief 的所有线路，返回 (空标注, 最优健康等级, 空集合)。

    健康等级：在非死线路里取最优（grade 数值越小越优）；全死则返回 3。"""
    grades: list[int] = []
    for lname, _eps in (brief.get("lines") or {}).items():
        src_key = sourcehealth.source_key_of(lname)
        if src_key:
            g = sourcehealth.display_grade(src_key)
            if g is not None:
                grades.append(g)
    # 只在有真实探测样本时显示健康点；全死(3)且无更优时显示红点
    live = [g for g in grades if g != 3] or grades
    grade = min(live) if live else None
    return "", grade, set()


def _brief_poster_badged(brief: dict) -> str:
    """按 brief 生成海报路径。

    海报不再烧录任何角标：合成需后端逐张下载原图并用 Pillow 重编码，海报墙
    几十张图会显著拖慢加载，直接透传原图。"""
    return inj._poster(brief.get("poster") or brief.get("cover") or "")


def _hot_card(brief: dict, cat: str) -> dict:
    row = inj.search_item(brief)
    # 海报墙角标：网盘资源 + 源健康点（烧进海报图，原生库无需改 UI）
    try:
        bp = _brief_poster_badged(brief)
        if bp:
            row["poster"] = bp
    except Exception:  # noqa: BLE001
        pass
    # 媒体库内不再重复显示【在线】前缀，让海报墙更接近原生媒体库体验
    title = (brief.get("title") or "").strip()
    remarks = (brief.get("remarks") or "").strip()
    row["title"] = title + (f" ·{remarks}" if remarks else "")
    row["ancestor_guid"] = HOT_LIB_GUIDS[cat]
    row["ancestor_name"] = hot_cat_title(cat)
    row["ancestor_category"] = hot_cat_category(cat)
    row["video_guid"] = video_guid(brief["guid"])
    return _vod_directory_card(row)


def _hot_cat_items(cat: str) -> list[dict]:
    return [b for b in hot_cache.items() if inj.hot_category(b) == cat]


def _hot_rows_all(body: dict, cat: str) -> list[dict]:
    items = _hot_cat_items(cat)
    # parent_guid 可能用于目录/分组；热门库只有一层，非根 parent 直接为空。
    parent = (body.get("parent_guid") or "").strip()
    if parent:
        return []
    rows = [_hot_card(b, cat) for b in items]
    tags = body.get("tags")
    if isinstance(tags, dict):
        wanted = set(tags.get("type") or [])
        media_wanted = wanted & {"Movie", "TV", "Movie,TV"}
        if "Movie,TV" in media_wanted:
            media_wanted.discard("Movie,TV")
            media_wanted.update({"Movie", "TV"})
        if media_wanted:
            rows = [r for r in rows
                    if r.get("type") in media_wanted or r.get("type") == "Directory"]
        watched = str(tags.get("watched") or "")
        if watched in {"0", "1"}:
            want_watched = watched == "1"
            filtered = []
            for r in rows:
                rec = history.get(r["guid"])
                is_watched = bool(rec and rec.get("duration") and
                                  int(rec.get("ts") or 0) >= int(rec.get("duration") or 0) * 0.95)
                if is_watched == want_watched:
                    filtered.append(r)
            rows = filtered
    elif isinstance(tags, list):
        wanted = set(tags) & {"Movie", "TV"}
        if wanted:
            rows = [r for r in rows
                    if r.get("type") in wanted or r.get("type") == "Directory"]

    rows = [_apply_marks(r) for r in rows]
    if int(body.get("is_favorite") or 0):
        rows = [r for r in rows if r.get("is_favorite")]
    kw = str(body.get("keyword") or body.get("q") or body.get("title") or "").strip().lower()
    if kw:
        rows = [r for r in rows if kw in (r.get("title") or "").lower()]

    col = body.get("sort_column", "create_time")
    order = str(body.get("sort_type", "DESC")).upper()
    reverse = order.lower() != "asc"

    def rank(r: dict):
        g = r["guid"]
        b = hot_cache.get_guid(g) or {}
        h = b.get("hot") or {}
        return (h.get("rank") if reverse else -int(h.get("rank") or 0))

    if col == "sort_title":
        rows.sort(key=lambda r: (r.get("title") or ""), reverse=reverse)
    elif col in ("release_date", "air_date", "year"):
        rows.sort(key=lambda r: (r.get("release_date") or ""), reverse=reverse)
    elif col in ("vote_average", "score"):
        def score(r):
            try:
                return float(r.get("vote_average") or 0)
            except ValueError:
                return 0
        rows.sort(key=lambda r: (score(r), rank(r)), reverse=True)
    # create_time / 默认：保持 collect_hot 已计算好的热门顺序，不在这里二次排序。
    return rows


def _chart_no_source(guid: str) -> bool:
    """热门库里该条目是否该收起：只绑到了预告/花絮，或已确认全网无正片。"""
    if not guid:
        return False
    b = store.get_title_by_guid(guid)
    if b is not None:
        return _is_trailer_brief(b)
    ts = _CHART_NO_SOURCE.get(guid)
    if ts and (time.time() - ts) < _CHART_NO_SOURCE_TTL:
        return True
    return _CHART_FAIL_LEVEL.get(guid) == "dead" and _chart_cooldown_left(guid) > 0


def _chart_rows_all(body: dict, cat: str) -> list[dict]:
    items = chart_cache.items(cat)
    parent = (body.get("parent_guid") or "").strip()
    if parent:
        return []
    # 热门库不展示“点进去没片”的条目：只绑到预告/花絮的，以及已确认全网无正片的。
    # 兜底：过滤后不足 8 条就按原样返回，避免榜单被整页清空。
    try:
        _kept = [it for it in items if not _chart_no_source(it.get("guid") or "")]
        if len(_kept) >= min(8, len(items)):
            items = _kept
    except Exception:
        pass
    rows = [chart_card(it) for it in items]
    tags = body.get("tags")
    if isinstance(tags, dict):
        wanted = set(tags.get("type") or [])
        media_wanted = wanted & {"Movie", "TV", "Movie,TV"}
        if "Movie,TV" in media_wanted:
            media_wanted.discard("Movie,TV")
            media_wanted.update({"Movie", "TV"})
        if media_wanted:
            rows = [r for r in rows
                    if r.get("type") in media_wanted or r.get("type") == "Directory"]
    elif isinstance(tags, list):
        wanted = set(tags) & {"Movie", "TV"}
        if wanted:
            rows = [r for r in rows
                    if r.get("type") in wanted or r.get("type") == "Directory"]
    rows = [_apply_marks(r) for r in rows]
    if int(body.get("is_favorite") or 0):
        rows = [r for r in rows if r.get("is_favorite")]
    kw = str(body.get("keyword") or body.get("q") or body.get("title") or "").strip().lower()
    if kw:
        rows = [r for r in rows if kw in (r.get("title") or "").lower()]

    col = body.get("sort_column", "create_time")
    order = str(body.get("sort_type", "DESC")).upper()
    reverse = order.lower() != "asc"
    # 榜单原始顺序即热度顺序（周榜 rank 在前）。评分/年份/片名排序时保留榜单次序作次级键。
    indexed = list(enumerate(rows))
    if col == "sort_title":
        indexed.sort(key=lambda kv: (kv[1].get("title") or ""), reverse=reverse)
    elif col in ("release_date", "air_date", "year"):
        indexed.sort(key=lambda kv: (kv[1].get("release_date") or ""), reverse=reverse)
    elif col in ("vote_average", "score"):
        def sc(r):
            try:
                return float(r.get("vote_average") or 0)
            except ValueError:
                return 0
        indexed.sort(key=lambda kv: sc(kv[1]), reverse=True)
    return [r for _, r in indexed]


def _catalog_card(brief: dict, cat: str) -> dict:
    row = inj.search_item(brief)
    title = (brief.get("title") or "").strip()
    remarks = (brief.get("remarks") or "").strip()
    row["title"] = title + (f" ·{remarks}" if remarks else "")
    row["ancestor_guid"] = CATALOG_LIB_GUIDS[cat]
    row["ancestor_name"] = catalogmod.catalog_title(cat)
    row["ancestor_category"] = catalogmod.catalog_mdb(cat)
    row["video_guid"] = video_guid(brief["guid"])
    # 海量库条目大多没带评分：用豆瓣/TMDB 缓存补，缺失后台补（下次打开出分）。
    try:
        if float(row.get("vote_average") or 0) <= 0:
            _v = _rating_of(brief)
            if _v > 0:
                row["vote_average"] = str(round(_v, 1))
    except (TypeError, ValueError):
        pass
    return _vod_directory_card(row)


def _catalog_filter(rows: list[dict], body: dict) -> list[dict]:
    tags = body.get("tags")
    if isinstance(tags, dict):
        wanted = set(tags.get("type") or [])
        mw = wanted & {"Movie", "TV", "Movie,TV"}
        if "Movie,TV" in mw:
            mw.discard("Movie,TV"); mw.update({"Movie", "TV"})
        if mw:
            rows = [r for r in rows
                    if r.get("type") in mw or r.get("type") == "Directory"]
    elif isinstance(tags, list):
        wanted = set(tags) & {"Movie", "TV"}
        if wanted:
            rows = [r for r in rows
                    if r.get("type") in wanted or r.get("type") == "Directory"]
    rows = [_apply_marks(r) for r in rows]
    if int(body.get("is_favorite") or 0):
        rows = [r for r in rows if r.get("is_favorite")]
    kw = str(body.get("keyword") or body.get("q") or body.get("title") or "").strip().lower()
    if kw:
        rows = [r for r in rows if kw in (r.get("title") or "").lower()]
    # 海量库由资源站按“最近更新”排序，前端默认排序即保持此顺序；
    # 用户显式按评分/年份/片名排序时在本页内排序（单页内有效）。
    col = body.get("sort_column", "create_time")
    reverse = str(body.get("sort_type", "DESC")).upper() != "ASC"
    if col == "sort_title":
        rows = sorted(rows, key=lambda r: r.get("title") or "", reverse=reverse)
    elif col in ("release_date", "air_date", "year"):
        rows = sorted(rows, key=lambda r: r.get("release_date") or "", reverse=reverse)
    elif col in ("vote_average", "score"):
        def sc(r):
            try:
                return float(r.get("vote_average") or 0)
            except ValueError:
                return 0
        rows = sorted(rows, key=sc, reverse=True)
    return rows


def _page_args(body: dict, total: int) -> tuple[int, int, int]:
    page_size = max(1, min(int(body.get("page_size") or 22), 100))
    page = int(body.get("page") or body.get("p") or body.get("page_index")
               or body.get("pn") or 1)
    page = max(1, page)
    offset = int(body.get("offset") if body.get("offset") is not None else
                 (page - 1) * page_size)
    offset = max(0, min(offset, total))
    return page_size, offset, min(offset + page_size, total)


async def _json_from_upstream(upstream: Response) -> dict | None:
    try:
        data = json.loads(upstream.body)
        return data if isinstance(data, dict) else None
    except Exception:
        return None




@app.get("/v/api/v1/mediadb/list")
async def mediadb_list(request: Request):
    upstream = await forward_upstream(request)
    # 当前账号（用于按账号显隐；识别失败/管理员安全放行）
    viewer = fnusers.resolve(request)
    # 热门四库与海量四库各有独立开关；两类都关时才完全不注入（单源独立库/加固专区
    # 仍应展示，故这里只判断“聚合四库”开关）。
    if not any_virtual_lib_enabled():
        return upstream
    payload = await _json_from_upstream(upstream)
    dbs = payload.get("data") if payload else None
    vlib_guids = (set(CHART_LIB_GUIDS.values()) | set(CATALOG_LIB_GUIDS.values())
                  | {standalone_lib_guid(s["id"]) for s in config.all_sources()}
                  | {d["guid"] for d in customlibs.libs()}
                  | {T4_LIB_GUID, hgi.LIB_GUID})
    # 始终由插件重建虚拟库列表：需要按账号授权 / 手动隐藏 / 自定义顺序过滤，不能直接
    # 透传可能已含“旧虚拟库”的上游响应。先剥掉上游里残留的我们自己的虚拟库，再统一注入。
    if isinstance(dbs, list):
        dbs = [d for d in dbs if d.get("guid") not in vlib_guids]
    if not isinstance(dbs, list):
        if not (payload and payload.get("code") == 0):
            dbs = []  # 官方失败：以我们的虚拟库兜底
        else:
            return upstream
    try:
        inserts = []
        if _t4_sources():
            inserts.append(_get_t4_browser().library())
        # 0) 红果虚拟库：始终只有「红果短剧」一张库卡；六个数据源是这张库内部
        #    包含哪些板块内容的开关（管理台「数据源」点击控制），不新增库、不做分类。
        if _hg_on():
            inserts.append(hgi.library_card("short_play"))
        # 0.5) 用户自建「影视分类」虚拟库（先选分类 + 在线来源，再生成一张库卡）
        for _cl in customlibs.libs():
            inserts.append(customlibs.card(_cl, _cl_posters(_cl)))
        # 1) 豆瓣真实榜单四库（独立开关 hot_library_enabled）
        if charts_enabled():
            for cat, _t, _c in chartmod.CHART_CATEGORIES:
                ps = []
                for it in chart_cache.items(cat):
                    p = inj._poster(it.get("cover") or "")
                    if p:
                        ps.append(p)
                    if len(ps) >= 8:
                        break
                inserts.append({
                    "guid": CHART_LIB_GUIDS[cat],
                    "title": chartmod.chart_cat_title(cat),
                    "poster": ps[0] if ps else "",
                    "posters": ps,
                    "category": chartmod.chart_cat_mdb(cat),
                    "view_type": 0, "poster_type": 0, "refresh_disabled": True,
                })
        # 2) 海量分类片库（资源站深翻）；仅在已建立分类路由时展示。
        # 海报只读本页/密集缓存，绝不在此联网抓取——TV/安卓 App 对该接口超时很敏感，
        # 一次资源站首页请求可能耗时十余秒，导致客户端提示“加载失败/媒体库不存在”。
        # 海量四库独立开关 catalog_library_enabled
        if catalog_enabled() and catalog.routes_stale() and not catalog._refreshing:
            # 用户先到媒体库页：立刻在后台建路由，别等他点进海量库才现抓。
            asyncio.create_task(catalog.refresh_routes(config.enabled_sources()))
        if catalog_enabled() and any(catalog.available(c) for c, _, _ in catalogmod.CATALOG_CATEGORIES):
            for cat, _t, _c in catalogmod.CATALOG_CATEGORIES:
                if not catalog.available(cat):
                    continue
                ps = [inj._poster(p) for p in catalog.cached_page_posters(cat, 8)]
                inserts.append({
                    "guid": CATALOG_LIB_GUIDS[cat],
                    "title": catalogmod.catalog_title(cat),
                    "poster": ps[0] if ps else "",
                    "posters": ps,
                    "category": catalogmod.catalog_mdb(cat),
                    "view_type": 0, "poster_type": 0, "refresh_disabled": True,
                })
        # 3) 单源独立媒体库（用户在管理页为某个源勾选“作为独立媒体库”）
        for s in standalone_sources_active():
            scope = s["id"]
            # 独立库是用户显式启用的长期配置，不能因重启/一次路由探测失败
            # 就隐藏整张卡片。路由未就绪时仍显示库，后台重建后补内容/海报。
            if not catalog.standalone_available(scope) and \
                    catalog.routes_stale() and not catalog._refreshing:
                asyncio.create_task(catalog.refresh_routes(config.enabled_sources()))
            ps: list[str] = []
            # 同样只用缓存海报，不联网；后台预热会逐步填充海报
            try:
                for cat in list(catalogmod.CATALOG_CATEGORIES):
                    if catalog.available(cat, scope):
                        for p in catalog.cached_page_posters(cat, 8, scope):
                            if p not in ps:
                                ps.append(p)
                            if len(ps) >= 8:
                                break
                    if len(ps) >= 8:
                        break
            except Exception:
                pass
            inserts.append({
                "guid": standalone_lib_guid(scope),
                "title": standalone_lib_name(s),
                "poster": ps[0] if ps else "",
                "posters": [inj._poster(p) for p in ps],
                "category": "Mix", "view_type": 0, "poster_type": 0,
                "refresh_disabled": True,
            })
        # 4) TVBox 加固源专区（每个启用且运行时在线的加固源一张库卡片）。
        # 海报只读缓存（后台预热），绝不在此联网——该接口对超时极敏感。

        # —— 统一：为每张虚拟库建立 guid→稳定库键 映射（供显隐/授权/排序）——
        guid2key: dict[str, str] = {T4_LIB_GUID: vlibs.K_T4,
                                    hgi.LIB_GUID: vlibs.K_HONGGUO}
        for cat, g in CHART_LIB_GUIDS.items():
            guid2key[g] = vlibs.make_key(vlibs.K_CHART, cat)
        for cat, g in CATALOG_LIB_GUIDS.items():
            guid2key[g] = vlibs.make_key(vlibs.K_CATALOG, cat)
        for s in standalone_sources_active():
            guid2key[standalone_lib_guid(s["id"])] = vlibs.make_key(vlibs.K_STANDALONE, s["id"])
        for _cl in customlibs.libs():
            guid2key[_cl["guid"]] = vlibs.make_key(vlibs.K_CUSTOM, _cl["id"])

        # 1) 标注库键；2) 过滤“管理员隐藏”与“当前账号无权限”的库
        visible = []
        for d in inserts:
            key = guid2key.get(d["guid"], "")
            d["_vkey"] = key
            if key and not vlibs.account_can_see(viewer, key):
                continue
            visible.append(d)

        # 3) 虚拟库之间按自定义顺序排列（未列出的保持原有次序追加在后）
        ordered_keys = vlibs.lib_order()

        # 库卡图标统一：飞牛客户端按 category 选侧栏小图标（Movie=胶片盘、
        # TV=电视机、Mix=文件夹）。用户要求所有虚拟库统一用胶片盘，这里把
        # 库卡的 category 统一报成 Movie。只改库列表的外观/分组，条目的
        # type 仍按真实内容（Movie/TV/Directory），不影响选集与播放。
        try:
            _uni_icon = bool(config.get().get("lib_icon_unified", True))
        except Exception:  # noqa: BLE001
            _uni_icon = True
        if _uni_icon:
            for d in inserts:
                d["category"] = "Movie"

        def _ko(d):
            k = d.get("_vkey", "")
            try:
                return ordered_keys.index(k)
            except ValueError:
                return 10_000_000

        indexed = [d for d in visible if _ko(d) < 10_000_000]
        tail = [d for d in visible if _ko(d) >= 10_000_000]
        indexed.sort(key=_ko)
        visible = indexed + tail

        # 4) 相对本地库的位置：front=之前；back=之后；after=插到指定本地库之后。
        pinned_set = config.pinned_lib_guids()
        pinned = [d for d in visible if d["guid"] in pinned_set]
        rest = [d for d in visible if d["guid"] not in pinned_set]
        placement = vlibs.lib_placement_default()
        for i, d in enumerate(pinned):
            d["sort_num"] = 20_000_000 - i
        for d in visible:
            d.pop("_vkey", None)
        if placement == "back":
            for i, d in enumerate(rest):
                d["sort_num"] = 0
            dbs.extend(pinned + rest)
        elif placement == "after":
            anchor = vlibs.lib_anchor()
            pos = next((i for i, d in enumerate(dbs) if d.get("guid") == anchor), -1)
            for i, d in enumerate(rest):
                d["sort_num"] = 10_000_000 - i
            block = pinned + rest
            if pos >= 0:
                for d in reversed(block):
                    dbs.insert(pos + 1, d)
            else:
                # 锚点库不存在（被删/改名）→ 兜底放到本地库之后
                dbs.extend(block)
        else:  # front
            for i, d in enumerate(rest):
                d["sort_num"] = 10_000_000 - i
            dbs[0:0] = rest
            dbs[0:0] = pinned
        if not isinstance(payload, dict):
            payload = {"code": 0, "msg": "", "data": []}
        # 官方该接口失败时我们用虚拟库兜底，必须把整体码改为成功，否则 App 直接报错
        if payload.get("code") != 0:
            payload["code"] = 0
            payload["msg"] = ""
        payload["data"] = dbs
        return JSONResponse(payload)
    except Exception as exc:
        _log.warning("inject virtual mediadb failed: %s", exc)
        return upstream


@app.get("/v/api/v1/mdb/{guid}")
async def mdb_detail(guid: str, request: Request):
    """App（Flutter）打开媒体库前会用 /mdb/<guid> 校验库是否存在。"""
    # 子账号无权限 / 被隐藏的虚拟库：伪装成“库不存在”，防止直接用 guid 进入
    if not _viewer_can_open_lib(request, guid):
        return JSONResponse({"code": -6, "msg": "此媒体库不存在", "data": None})

    _hgmdb = hgi.source_of(guid)
    if _hgmdb:
        return JSONResponse({"code": 0, "msg": "", "data": hgi.library_mdb(_hgmdb)})

    if guid == T4_LIB_GUID:
        # 无启用的 T4 源：库视为不存在（-6），且绝不实例化 T4 浏览器（共存契约）。
        if not _t4_sources():
            return JSONResponse({"code": -6, "msg": "T4 library unavailable",
                                 "data": None})
        return JSONResponse({"code": 0, "msg": "", "data": _get_t4_browser().library(detail=True)})
    async def posters_for(items: list[str], n: int = 8) -> list[str]:
        ps = []
        for cover in items:
            p = inj._poster(cover)
            if p:
                ps.append(p)
            if len(ps) >= n:
                break
        return ps

    vguid = None
    # 自建「影视分类」库信息
    _cl = _cl_by_guid(guid)
    if _cl:
        _clps = _cl_posters(_cl, 8)
        return JSONResponse({"code": 0, "msg": "", "data": {
            "guid": guid, "name": _cl["title"], "category": "Mix",
            "dir_list": [], "lan": "zh-CN", "auto_scrap_subtitle": 0,
            "include_adult": False, "subtitle_lan": "zh-CN",
            "poster": _clps[0] if _clps else "", "poster_type": 0,
            "posters": _clps, "view_type": 0, "last_update_time": 0,
            "sort_num": 0, "auto_progress_thumb": 0, "skip_filesize": 0,
            "prefer_local_nfo": 0, "refresh_disabled": True,
        }})
    if guid in CHART_GUID_CAT:
        cat = CHART_GUID_CAT[guid]
        try:
            posters = await posters_for([it.get("cover") or ""
                                         for it in chart_cache.items(cat)])
        except Exception:
            posters = []
        payload = {
            "guid": guid,
            "name": chartmod.chart_cat_title(cat),
            "category": chartmod.chart_cat_mdb(cat),
            "dir_list": [], "lan": "zh-CN", "auto_scrap_subtitle": 0,
            "include_adult": False, "subtitle_lan": "zh-CN",
            "poster": posters[0] if posters else "",
            "poster_type": 0, "posters": posters,
            "view_type": 0, "last_update_time": 0, "sort_num": 0,
            "auto_progress_thumb": 0, "skip_filesize": 0,
            "prefer_local_nfo": 0, "refresh_disabled": True,
        }
        return JSONResponse({"code": 0, "msg": "", "data": payload})

    if guid in CATALOG_GUID_CAT:
        cat = CATALOG_GUID_CAT[guid]
        posters = []
        try:
            if catalog.available(cat):
                posters = [inj._poster(p)
                           for p in catalog.cached_page_posters(cat, 8)]
        except Exception:
            posters = []
        payload = {
            "guid": guid,
            "name": catalogmod.catalog_title(cat),
            "category": catalogmod.catalog_mdb(cat),
            "dir_list": [], "lan": "zh-CN", "auto_scrap_subtitle": 0,
            "include_adult": False, "subtitle_lan": "zh-CN",
            "poster": posters[0] if posters else "",
            "poster_type": 0, "posters": posters,
            "view_type": 0, "last_update_time": 0, "sort_num": 0,
            "auto_progress_thumb": 0, "skip_filesize": 0,
            "prefer_local_nfo": 0, "refresh_disabled": True,
        }
        return JSONResponse({"code": 0, "msg": "", "data": payload})

    # 单源独立媒体库
    sscope = standalone_source_of(guid)
    if sscope and any(s["id"] == sscope for s in standalone_sources_active()):
        src = next((s for s in config.all_sources() if s["id"] == sscope), {})
        posters = []
        try:
            ps: list[str] = []
            for cat in list(catalogmod.CATALOG_CATEGORIES):
                if catalog.available(cat, sscope):
                    for p in catalog.cached_page_posters(cat, 8, sscope):
                        if p not in ps:
                            ps.append(p)
                    if len(ps) >= 8:
                        break
            posters = [inj._poster(p) for p in ps[:8]]
        except Exception:
            posters = []
        payload = {
            "guid": guid, "name": standalone_lib_name(src),
            "category": "Mix",
            "dir_list": [], "lan": "zh-CN", "auto_scrap_subtitle": 0,
            "include_adult": False, "subtitle_lan": "zh-CN",
            "poster": posters[0] if posters else "",
            "poster_type": 0, "posters": posters,
            "view_type": 0, "last_update_time": 0, "sort_num": 0,
            "auto_progress_thumb": 0, "skip_filesize": 0,
            "prefer_local_nfo": 0, "refresh_disabled": True,
        }
        return JSONResponse({"code": 0, "msg": "", "data": payload})

    # TVBox 加固源专区库


    # 兼容旧热门库 guid
    if is_hot_guid(guid):
        cat = HOT_GUID_CAT.get(guid) or ("tv" if guid == HOT_LEGACY_GUID else "movie")
        return JSONResponse({"code": 0, "msg": "", "data": {
            "guid": guid, "name": chartmod.chart_cat_title(cat),
            "category": chartmod.chart_cat_mdb(cat),
            "dir_list": [], "lan": "zh-CN", "auto_scrap_subtitle": 0,
            "include_adult": False, "subtitle_lan": "zh-CN",
            "poster": "", "poster_type": 0, "posters": [],
            "view_type": 0, "last_update_time": 0, "sort_num": 0,
            "auto_progress_thumb": 0, "skip_filesize": 0,
            "prefer_local_nfo": 0, "refresh_disabled": True}})

    return await forward_upstream(request)


@app.get("/v/api/v1/mediadb/sum")
async def mediadb_sum(request: Request):
    upstream = await forward_upstream(request)
    if not any_virtual_lib_enabled():
        return upstream
    payload = await _json_from_upstream(upstream)
    if not payload or not isinstance(payload.get("data"), dict):
        return upstream
    total_added = 0
    if _hg_on():
        # 单库：条目数 = 已开启板块合并后的数量
        try:
            _hg_n = int(await hgi.lib_count_all() or 0)
        except Exception:  # noqa: BLE001
            _hg_n = 0
        if _hg_n:
            payload["data"][hgi.LIB_GUID] = _hg_n
            total_added += _hg_n
        _log.info("mediadb_sum 红果单库计数=%s 已启用板块=%s", _hg_n, hgi.enabled_sources())
    if _t4_sources() and _viewer_can_open_lib(request, T4_LIB_GUID):
        count = len(_t4_sources())
        payload["data"][T4_LIB_GUID] = count
        total_added += count
    if charts_enabled():
        for cat, _t, _c in chartmod.CHART_CATEGORIES:
            n = len(chart_cache.items(cat))
            if n:
                payload["data"][CHART_LIB_GUIDS[cat]] = n
                total_added += n
    if catalog_enabled():
        for cat, _t, _c in catalogmod.CATALOG_CATEGORIES:
            if catalog.available(cat):
                n = catalog.total(cat)
                if n:
                    payload["data"][CATALOG_LIB_GUIDS[cat]] = n
                    total_added += n
    # 自建「影视分类」库：计数沿用其所指向的内建库口径
    for _cl in customlibs.libs():
        _cln = _cl_count(_cl)
        if _cln:
            payload["data"][_cl["guid"]] = _cln
            total_added += _cln
    for s in standalone_sources_active():
        scope = s["id"]
        if catalog.standalone_available(scope):
            pool = list(catalogmod.CATALOG_CATEGORIES)
            if features.ADULT and s.get("adult"):
                pool = pool + [(catalogmod.ADULT_CAT, "", "")]
            n = sum(catalog.total(c, scope) for c, _, _ in pool)
            if n:
                payload["data"][standalone_lib_guid(scope)] = n
                total_added += n
    if total_added:
        payload["data"]["total"] = int(payload["data"].get("total", 0)) + total_added
    return JSONResponse(payload)






_LINE_FOLDER_PREFIX = "fnmedia-line-folder:"
_LINE_ITEM_PREFIX = "fnmedia-line-item:"
_LINE_SEASON_PREFIX = "fnmedia-line-season:"
_LINE_EPISODE_PREFIX = "fnmedia-line-episode:"


def _line_episode_guid(og: str, line: str, index: int, season: int = 1) -> str:
    """固定线路的单集身份。必须与线路卡（fnmedia-line-item:）区分开：
    Web 季页「选集」点的是 /v/tv/episode/<guid>，路由只接受 type=Episode 的
    item 详情；线路卡是 type=TV（整部片），混用会被判定类型不符并弹回首页。"""
    raw = f"{og}|{line}|{max(1, int(season or 1))}|{int(index or 0)}".encode("utf-8")
    return _LINE_EPISODE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _parse_line_episode_guid(guid: str) -> tuple[str, str, int, int] | None:
    if not isinstance(guid, str) or not guid.startswith(_LINE_EPISODE_PREFIX):
        return None
    try:
        token = guid[len(_LINE_EPISODE_PREFIX):]
        token += "=" * (-len(token) % 4)
        parts = base64.urlsafe_b64decode(token.encode()).decode().split("|")
        if len(parts) != 4:
            return None
        return (parts[0], parts[1], int(parts[3] or 0), max(1, int(parts[2] or 1)))
    except Exception:
        return None


def _line_season_guid(og: str, line: str, season: int = 1) -> str:
    raw = f"{og}|{line}|{int(season or 1)}".encode("utf-8")
    return _LINE_SEASON_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _parse_line_season_guid(guid: str) -> tuple[str, str, int] | None:
    if not isinstance(guid, str) or not guid.startswith(_LINE_SEASON_PREFIX):
        return None
    try:
        token = guid[len(_LINE_SEASON_PREFIX):]
        token += "=" * (-len(token) % 4)
        og, line, season = base64.urlsafe_b64decode(token.encode()).decode().split("|", 2)
        return og, line, int(season or 1)
    except Exception:
        return None


def _line_folder_guid(og: str) -> str:
    if isinstance(og, str) and og.startswith(_LINE_FOLDER_PREFIX):
        return og  # 幂等，避免多次包装
    return _LINE_FOLDER_PREFIX + og


def _parse_line_folder_guid(guid: str) -> str | None:
    if isinstance(guid, str) and guid.startswith(_LINE_FOLDER_PREFIX):
        return guid[len(_LINE_FOLDER_PREFIX):]
    return None


def _line_item_guid(og: str, line: str, index: int = 0,
                    season: int | None = None) -> str:
    # 旧三段格式逐字保留；season 可选追加第四段。
    raw_text = f"{og}|{line}|{int(index or 0)}"
    if season is not None:
        raw_text += f"|{max(1, int(season or 1))}"
    raw = raw_text.encode("utf-8")
    return _LINE_ITEM_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _parse_line_item_parts(guid: str) -> tuple[str, str, int, int | None] | None:
    if not isinstance(guid, str) or not guid.startswith(_LINE_ITEM_PREFIX):
        return None
    try:
        token = guid[len(_LINE_ITEM_PREFIX):]
        token += "=" * (-len(token) % 4)
        parts = base64.urlsafe_b64decode(token.encode()).decode().split("|")
        if len(parts) not in (3, 4):
            return None
        return (parts[0], parts[1], int(parts[2] or 0),
                max(1, int(parts[3])) if len(parts) == 4 else None)
    except Exception:
        return None


def _parse_line_item_guid(guid: str) -> tuple[str, str, int] | None:
    parts = _parse_line_item_parts(guid)
    return parts[:3] if parts else None


def _vod_directory_card(row: dict) -> dict:
    """一级影片卡改为文件夹；进入后陈列该片线路海报，不展开季集。"""
    row["type"] = "Directory"
    row["guid"] = _line_folder_guid(row["guid"])
    row["can_play"] = 0
    row["play_item_guid"] = ""
    row["play_error"] = ""
    row["ancestor_category"] = "Mix"
    row["number_of_episodes"] = 0
    row["number_of_seasons"] = 0
    row["local_number_of_episodes"] = 0
    row["local_number_of_seasons"] = 0
    row["season_number"] = 0
    row["episode_number"] = 0
    return row


def _vod_resume_index(brief: dict) -> int:
    if not inj.is_tv(brief):
        return 0
    try:
        ep_guids = store.tv_episode_guids(brief.get("guid", ""), regular_only=True)
        target_eg, _ = history.resume_episode(ep_guids)
        ep = store.get_episode(target_eg) if target_eg else None
        return int((ep or {}).get("index", 0) or 0)
    except Exception:
        return 0


def _search_card(brief: dict) -> dict:
    """搜索结果卡：在线条目直接给「线路目录」卡（先出源、再选源播）。

    卡片必须与详情同型。客户端是照列表卡的 type 选路由的（Directory →
    /v/folder/<guid>，Movie/TV → /v/movie|tv/<guid>）；卡片给 Movie、详情却给
    Directory（或反过来）会被判定类型不符，网页/App 直接退回首页——这就是
    「搜索非红果条目点进去闪退」的成因。

    没有可播线路的条目仍给原生卡片：折成空目录比直接给播放键更难用。
    """
    row = inj.search_item(brief)
    guid = brief.get("guid") or ""
    locator = (brief.get("locator") or {}).get("kind")
    if not guid or locator in ("t4", "hongguo"):
        return row
    try:
        if not _title_has_lines(guid, brief):
            return row
    except Exception:  # noqa: BLE001
        return row
    return _vod_directory_card(row)


def _title_has_lines(guid: str, brief: dict) -> bool:
    """该条目此刻是否至少有一条可播线路。

    决定详情页走「先出源」目录还是原生详情：全死的条目若也折成目录，用户点进去
    是个空壳（比直接给播放键更差），所以只对有源的条目生效。
    """
    if not brief:
        return False
    try:
        idx = _vod_resume_index(brief)
        return bool(store.target_lines({"online_guid": guid, "index": idx}))
    except Exception:  # noqa: BLE001
        return False


def _line_episode_count(og: str, line: str) -> int:
    """固定线路的可播集数：优先按该线路直放集统计（保持各线路独立集数），
    解析线（direct=False，list_episodes 为 0）回退到全局集索引，避免显示 0。"""
    try:
        per_line = len(store.list_episodes(og, line))
        if per_line > 0:
            return per_line
    except Exception:
        pass
    try:
        return len(store.tv_episode_guids(og, regular_only=True))
    except Exception:
        return 0


def _vod_line_card(brief: dict, line: str, index: int, parent: str) -> dict:
    og = brief["guid"]
    provider = line.split("::", 1)[0]
    source = _provider_display(provider)
    title = brief.get("title", "")
    row = inj.detail_item(brief)
    item_guid = _line_item_guid(og, line, index)
    folder_guid = _line_folder_guid(og)
    is_tv = inj.is_tv(brief)
    if is_tv:
        ep_count = _line_episode_count(og, line)
        row.update({
            "type": "TV",
            "number_of_seasons": 1,
            "number_of_episodes": ep_count,
        })
    else:
        row.update({
            "type": "Movie",
            "number_of_seasons": 0,
            "number_of_episodes": 0,
            "local_number_of_episodes": 0,
            "local_number_of_seasons": 0,
        })
    row.update({
        "guid": item_guid,
        "title": f"{source}｜{title}",
        "can_play": 1,
        "play_item_guid": item_guid,
        "parent_guid": folder_guid,
        "parent_title": title,
        "ancestor_guid": folder_guid,
        "ancestor_name": title,
        "ancestor_category": row.get("type"),
        "local_number_of_episodes": 0,
        "local_number_of_seasons": 0,
        "overview": f"来源：{source}\n点击按该线路直接播放，不自动竞速。\n\n"
                    + inj._plain_text(brief.get("overview") or ""),
        # TV/盒子/iOS 列表模型必填（见 inject.search_item 注释）：缺 video_guid/
        # poster/path/runtime 等会整库“加载失败”或卡片不渲染。detail_item 不含这些
        # 列表字段，这里按 search_item 的合规形状补齐，保证二级线路墙在各端可渲染。
        "video_guid": ep_video_guid(episode_guid(og, "", index), line),
        "poster": row.get("posters") or inj._poster(inj._f(brief, "poster")),
        "path": "",
        "lan": "zh-CN",
        "runtime": 0,
        "single_child_guid": "",
        "file_name": "",
        "ts": 0,
        "watched": 0,
        "episode_number": row.get("episode_number") or 0,
    })
    return _apply_marks(row)


def _fixed_media_target(mg: str, request: Request | None = None) -> dict | None:
    """线路卡/季卡 guid -> 固定线路播放目标；不进入任何自动选优。

    line-season guid 解析为该线路该季的第 0 集，使播放页对季节点请求
    stream/list 时也能拿到流容器（否则返回空、右下角集数与选集入口消失）。"""
    _ep_ref = _parse_line_episode_guid(mg)
    if _ep_ref:
        # 单集身份（fnmedia-line-episode:）复用线路卡的取流链路，只是换了外层 guid。
        mg = _line_item_guid(_ep_ref[0], _ep_ref[1], _ep_ref[2])
    parts = _parse_line_item_parts(mg)
    parsed = parts[:3] if parts else None
    fixed_season = parts[3] if parts else 1
    if not parsed:
        season_parsed = _parse_line_season_guid(mg)
        if season_parsed:
            og, line, fixed_season = season_parsed
            parsed = (og, line, 0)
    if not parsed:
        return None
    og, line, index = parsed
    if request is not None:
        try:
            index = int(request.query_params.get("index", index) or index)
        except (TypeError, ValueError):
            pass
    brief = store.get_title_by_guid(og)
    if not brief:
        return None
    target = store.resolve_episode(og, line, index)
    if not target:
        return None
    is_tv = inj.is_tv(brief)
    base_eg = episode_guid(og, "", index) if is_tv else ""
    return dict(target, online_guid=og, title=brief.get("title", ""),
                ep_guid=target.get("ep_guid") or base_eg,
                kind=target.get("kind") or ("episode" if is_tv else "title"),
                _fixed_line=True)


# [p22] 由 item / 季 / 集 guid 反推可播的 media_guid。
# 飞牛 App「选集页中间的播放按钮」只发 item_guid（不带 media_guid），而 play/play、
# stream 原本只认 media_guid → 解析不出目标 → 透传官方 → 官方不认识虚拟 guid →
# 报「文件不存在」。这里补一条反查路径（线路集/季、红果、已绑定集都覆盖）。
def _media_guid_for_item(guid: str, request: Request | None = None) -> str:
    g = str(guid or "")
    if not g:
        return ""
    try:
        if hgi.owns(g):
            ref = hongguo_mod.parse_guid(g)
            if ref is not None:
                # 与 play/info 的折叠保持一致：系列/季在 Web/安卓/TV 上就是第 1 集。
                kind = ""
                if request is not None:
                    kind = _client_of(request).kind
                folded = hgi.play_media_guid(kind, g)
                return folded or hongguo_mod.media_guid(ref.item_guid)
        parsed = _parse_line_item_guid(g)
        if parsed:
            og, line, index = parsed
            idx = int(index or 0)
            if request is not None:
                try:
                    idx = int(request.query_params.get("index", idx) or idx)
                except (TypeError, ValueError):
                    pass
            return ep_media_guid(episode_guid(og, "", idx), line)
        season = _parse_line_season_guid(g)
        if season:
            og, line, _season_no = season
            return ep_media_guid(episode_guid(og, "", 0), line)
        ep = store.get_episode(g)
        if ep:
            return ep_media_guid(g, str(ep.get("line") or ""))
    except Exception:  # noqa: BLE001
        pass
    return ""


# [p23] 官方库（本地媒体）条目没有插件索引：用官方 stream/list 反查 media_guid。
# 否则「选集页中间的播放按钮」（只发 item_guid）在本地剧集上会被官方回 -6。
_OFFICIAL_GUID_RE = re.compile(r"^[0-9a-fA-F]{32}$")


async def _upstream_json(request: Request, method: str, path: str,
                         body: dict | None = None,
                         params: dict | None = None):
    """带 authx 签名直连官方 upstream（仅用于兜底反查/重放）。"""
    try:
        import fnmedia_authx as _authx
        authx, data = _authx.make_authx(method, path, params=params, body=body)
    except Exception as exc:  # noqa: BLE001
        _log.debug("authx sign failed %s: %s", path, exc)
        return None
    try:
        hdrs = {"authx": authx, "Content-Type": "application/json"}
        for _k in ("authorization", "trim-mc-token", "cookie"):
            _v = request.headers.get(_k)
            if _v:
                hdrs[_k] = _v
        cli = request.app.state.up
        base = "http://localhost" + path
        if str(method).upper() == "GET":
            url = base + (("?" + data) if params else "")
            r = await cli.get(url, headers=hdrs)
        else:
            r = await cli.post(base, content=data.encode(), headers=hdrs)
        if r.status_code != 200:
            _log.warning("upstream %s %s -> HTTP %s", method, path, r.status_code)
            return None
        return r.json()
    except Exception as exc:  # noqa: BLE001
        _log.warning("upstream %s %s failed: %s: %s", method, path,
                     type(exc).__name__, exc)
        return None


async def _media_guid_for_official_item(request: Request, item_guid: str) -> str:
    if not _OFFICIAL_GUID_RE.match(item_guid or ""):
        return ""
    j = await _upstream_json(
        request, "GET", f"/v/api/v1/stream/list/{item_guid}",
        params={"guid": item_guid, "before_play": 0, "lan": "zh-CN"})
    try:
        data = (j or {}).get("data") or {}
        for vs in (data.get("video_streams") or []):
            mg = str(vs.get("media_guid") or "")
            if mg:
                return mg
        for f in (data.get("files") or []):
            mg = str(f.get("guid") or "")
            if mg:
                return mg
    except Exception:  # noqa: BLE001
        pass
    return ""


def _vod_folder_detail_data(guid: str) -> dict | None:
    """构造二级线路文件夹的 Directory 详情对象（不含响应包装）。"""
    og = _parse_line_folder_guid(guid)
    if not og:
        return None
    brief = store.get_title_by_guid(og)
    if brief:
        row = inj.detail_item(brief)
    else:
        item = chart_cache.get_guid(og)
        if not item:
            return None
        row = chart_card(item)
    row["guid"] = _line_folder_guid(og)
    row = _vod_directory_card(row)
    # chart_card 的 genres 是豆瓣文字标签（如“律政/连续上榜”），而原生详情与
    # play/info 的 genres 契约是数字类型 ID 列表。冷片首次进入若原样下发，严格
    # 客户端会在绑定完成前就解析失败；绑定后 detail_item 又变回 []，形成“首次
    # 失败、刷新就好”的假象。folder 目录没有官方类型 ID，统一使用合法空列表。
    row["genres"] = [g for g in (row.get("genres") or [])
                     if isinstance(g, int) and not isinstance(g, bool)]
    # Directory 卡同样走列表模型，缺 video_guid/poster/path 等会导致 TV/盒子整库
    # “加载失败”、iOS 不渲染（见 inject.search_item 注释）。detail_item/chart_card
    # 不含这些列表字段，这里按 search_item 合规形状补齐。
    _poster_fallback = row.get("posters") or (
        inj._poster(inj._f(brief, "poster")) if brief else "")
    row.setdefault("video_guid", video_guid(og))
    row.setdefault("poster", _poster_fallback)
    row.setdefault("path", "")
    row.setdefault("lan", "zh-CN")
    row.setdefault("runtime", 0)
    row.setdefault("single_child_guid", "")
    row.setdefault("file_name", "")
    row.setdefault("ts", 0)
    row.setdefault("watched", 0)
    return row


def _vod_folder_detail(guid: str, client) -> JSONResponse | None:
    """仅专用文件夹 guid 返回目录；原影片详情与播放身份保持不变。"""
    row = _vod_folder_detail_data(guid)
    if row is None:
        return None
    # TV 端详情页「播放」按钮以目录卡本身作为播放身份。目录卡默认
    # can_play=0 且 play_item_guid 为空，strict 客户端取不到可播身份，会在
    # play/info + stream/list 均成功之后回查本详情，判定不可播并提示
    # 「视频文件不存在/已被移动」，全程不发起 play/play。
    # 这里只对 TV 端把播放身份指向该片续播集；手机端与网页端仍拿到原来的
    # 目录卡，浏览与选线行为不变。
    if getattr(client, "is_tv", False):
        og = _parse_line_folder_guid(guid)
        brief = store.get_title_by_guid(og) if og else None
        if brief and inj.is_tv(brief):
            try:
                ep_guid = episode_guid(og, "", _vod_resume_index(brief))
            except Exception:
                ep_guid = ""
            if ep_guid:
                row = dict(row)
                row["play_item_guid"] = ep_guid
                row["can_play"] = 1
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(row, client)})


def _vod_folder_play_info(guid: str, client) -> JSONResponse | None:
    """二级线路文件夹的原生 play/info。

    play/info 与 item 详情不是同一模型：前者必须携带 playback 外层字段和嵌套
    item，直接返回 Directory 详情会让客户端在进入线路列表前解析失败。
    """
    og = _parse_line_folder_guid(guid)
    row = _vod_folder_detail_data(guid)
    if not og or row is None:
        return None
    # TV 端兜底：部分严格客户端在目录卡上仍用目录 guid 请求 play/info，
    # 拿到 type=Directory 会判定不可播。这类客户端统一折算成该片续播集的
    # 原生 play/info，后续 stream/list、play/play 全部走集 guid 的既有链路；
    # 手机端与网页端保持原有 Directory 返回不变。
    if getattr(client, "is_tv", False):
        brief = store.get_title_by_guid(og) or {}
        if inj.is_tv(brief):
            ep_guid = ""
            try:
                ep_guid = episode_guid(og, "", _vod_resume_index(brief))
            except Exception:
                ep_guid = ""
            ep = store.get_episode(ep_guid) if ep_guid else None
            if ep is not None:
                ep_info = inj.episode_play_info(ep)
                rec = history.get(ep_guid)
                if rec:
                    ep_info["ts"] = rec.get("ts", 0)
                _ensure_resume_duration(ep_info)
                return JSONResponse({"code": 0, "msg": "", "data":
                                     clientmod.normalize_detail(ep_info, client)})
    info = {
        "grand_guid": "",
        "guid": guid,
        "parent_guid": "",
        "play_config": None,
        "ts": 0,
        "type": "Directory",
        "video_guid": row.get("video_guid") or video_guid(og),
        "audio_guid": "",
        "subtitle_guid": "",
        "media_guid": media_guid(og),
        "item": row,
        "direct_link_audio_index": -1,
    }
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(info, client)})


def _vod_line_detail(guid: str, client) -> JSONResponse | None:
    parsed = _parse_line_item_guid(guid)
    if not parsed:
        return None
    og, line, index = parsed
    brief = store.get_title_by_guid(og)
    if not brief:
        return None
    row = _vod_line_card(brief, line, index, og)
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(row, client)})


def _vod_line_episode_detail(guid: str, client) -> JSONResponse | None:
    """固定线路单集详情：Web 季页「选集」跳到 /v/tv/episode/<guid>，路由只认
    type=Episode 的详情；此前该 guid 复用线路卡（type=TV）会被判类型不符弹回首页。"""
    parsed = _parse_line_episode_guid(guid)
    if not parsed:
        return None
    og, line, index, season_no = parsed
    brief = store.get_title_by_guid(og)
    if not brief or not inj.is_tv(brief):
        return None
    eg = episode_guid(og, "", index)
    ep = store.get_episode(eg) or {}
    row = inj.detail_item(brief)
    ep_title = ep.get("ep_title") or f"第{index + 1:02d}集"
    row.update({
        "guid": guid,
        "type": "Episode",
        "title": ep_title,
        "parent_guid": _line_season_guid(og, line, season_no),
        "parent_title": f"第 {season_no} 季",
        "season_number": season_no,
        "episode_number": index + 1,
        "number_of_seasons": 0,
        "number_of_episodes": 0,
        "local_number_of_seasons": 0,
        "local_number_of_episodes": 0,
        "can_play": 1,
        "play_item_guid": guid,
        "play_error": "",
        "media_guid": ep_media_guid(eg, line),
        "video_guid": ep_video_guid(eg, line),
        "watched": 0,
        "watched_ts": 0,
        "ts": 0,
        "runtime": 0,
        "duration": int(ep.get("duration") or 0),
        "file_name": "",
        "path": "",
        "overview": inj._plain_text(ep.get("overview") or (brief.get("overview") or "")),
    })
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(row, client)})


def _vod_line_episode_play_info(guid: str, client, request: Request = None):
    """线路单集 play/info：复用线路卡载荷，再把身份换回集 guid，避免播放页
    拿到的 item.guid 与地址栏不一致而再次跳回首页。"""
    parsed = _parse_line_episode_guid(guid)
    if not parsed:
        return None
    og, line, index, season_no = parsed
    resp = _vod_play_info(_line_item_guid(og, line, index), client, request)
    if resp is None:
        return None
    try:
        body = json.loads(bytes(resp.body).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return resp
    data = body.get("data") or {}
    item = data.get("item") or {}
    for row in (data, item):
        if not isinstance(row, dict):
            continue
        row["guid"] = guid
        row["type"] = "Episode"
        row["parent_guid"] = _line_season_guid(og, line, season_no)
        row["parent_title"] = f"第 {season_no} 季"
        row["season_number"] = season_no
        row["episode_number"] = index + 1
        row["number_of_seasons"] = 0
        row["play_item_guid"] = guid
    if isinstance(data.get("play_config"), dict):
        data["play_config"]["guid"] = _line_season_guid(og, line, season_no)
    return JSONResponse({"code": body.get("code", 0), "msg": body.get("msg", ""),
                         "data": data})


def _vod_line_season_detail(guid: str, client) -> JSONResponse | None:
    """固定线路季卡详情：返回带真实集数的 Season 节点（点击后由 episode/list 出集）。"""
    parsed = _parse_line_season_guid(guid)
    if not parsed:
        return None
    og, line, season_no = parsed
    brief = store.get_title_by_guid(og)
    if not brief or not inj.is_tv(brief):
        return None
    rows = inj.season_list(brief)
    row = next((r for r in rows
                if int(r.get("season_number") or 1) == int(season_no or 1)), None)
    if row is None and rows:
        row = rows[0]
    if row is None:
        return None
    # 固定线路身份，保证后续 episode/list 沿同一线路取集
    row["guid"] = _line_season_guid(og, line, int(season_no or 1))
    row["parent_guid"] = _line_item_guid(og, line, 0)
    # Web 端季卡必须可播放且带真实集数，否则不渲染选集入口（见 season_list_route）。
    if client.kind == clientmod.WEB:
        row["can_play"] = 1
        if not row.get("number_of_episodes"):
            row["number_of_episodes"] = _line_episode_count(og, line)
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(row, client)})


# 二级目录绑定等待策略（按用户要求：给足加载时间，宁可在加载画面内等待也不提前返回空）。
# 实测客户端对 item/list 的等待可容忍很久（真机长轮询 300s 仍不报错、不显示加载失败），
# 因此把首次绑定等待窗口从 8s 放宽到 25s：冷片进入二级目录时，在客户端「加载中」
# 画面内完成全网搜索绑定，命中即出线路，避免「等不及就先返回空→显示加载失败」。
# 快源未命中即在同一请求内继续全源搜索直到命中或耗尽预算，后台兜底继续。
_FOLDER_BIND_WAIT = 25.0
# [p16] 快源软超时 2.0→3.0s：暴风/量子/红牛/电影天堂常在 2.5~4s 才回，2s 收手会让
# 首屏线路偏少（同一部片全源 6~9 条，首开只看到 2~3 条）。
_FOLDER_FAST_SOFT = 3.0
# 快源搜索的硬超时（wait_for 上限）：[p16] 4.0→5.0s，仍在客户端耐心内。
_FOLDER_FAST_HARD = 5.0
# 详情请求内等待绑定的上限：与列表一致，二者经 _FOLDER_BIND_FUT 单飞共享同一任务。
_FOLDER_DETAIL_BIND_WAIT = 25.0
# 二级目录快源搜索的提前返回参数：最快 CMS 源 ~0.46s 即返回 20 条，达到首屏量
# （15 条）且过 0.4s 最小等待就提前收手；不满足时继续等满软超时，不会因早退而漏片。
_FOLDER_EARLY_WAIT = 0.4
_FOLDER_EARLY_RESULTS = 15


def _season_siblings(brief: dict) -> list[dict]:
    """同系列其他季的已入库条目（只认「第X季/Season N」写法）。

    自己带季名时按基名找其他季；自己是不带季名的整部剧时，用它自己的片名当
    基名找「它+第X季」的条目——搜索结果把「入侵」与「入侵第三季」并成一条后，
    第三季的线路就是靠这里回到目录里的。红果条目有自己的季卡，不参与。
    """
    mine = (brief or {}).get("guid") or ""
    if str(mine).startswith("hg:"):
        return []
    title = str((brief or {}).get("title") or "")
    base, season = _card_season(title)
    if not base:
        base = _norm_title(title)
    if not base:
        return []
    out: list[dict] = []
    try:
        items = list(store._titles.items())
    except Exception:  # noqa: BLE001
        return []
    for guid, other in items:
        if guid == mine or not isinstance(other, dict):
            continue
        if str(guid).startswith("hg:"):
            continue
        other_base, other_season = _card_season(str(other.get("title") or ""))
        if other_base == base and other_season:
            out.append(other)
    out.sort(key=lambda b: _card_season(str(b.get("title") or ""))[1])
    return out


def _season_sibling_rows(brief: dict) -> list[dict]:
    """其余季的线路卡（标题前标「第 N 季」），与当季线路并列陈列。"""
    rows: list[dict] = []
    if not inj.is_tv(brief):
        return rows
    for sibling in _season_siblings(brief):
        guid = sibling.get("guid") or ""
        season_no = _card_season(str(sibling.get("title") or ""))[1]
        if not guid or not season_no:
            continue
        try:
            index = _vod_resume_index(sibling)
            lines = store.target_lines({"online_guid": guid, "index": index})
        except Exception:  # noqa: BLE001
            continue
        best: dict[str, dict] = {}
        for t in lines:
            line = t.get("line")
            if not line:
                continue
            provider = line.split("::", 1)[0]
            old = best.get(provider)
            if old is None:
                best[provider] = t
                continue
            old_direct = bool(old.get("m3u8") or not old.get("resolve"))
            new_direct = bool(t.get("m3u8") or not t.get("resolve"))
            if new_direct and not old_direct:
                best[provider] = t
        for t in best.values():
            row = _vod_line_card(sibling, t["line"], index, guid)
            row["title"] = f"第 {season_no} 季 · {row.get('title') or ''}"
            rows.append(row)
    return rows


async def _vod_line_folder(parent: str, body: dict, client) -> JSONResponse:
    """二级线路海报墙：整片/整剧按线路直接播放，不展示每集。

    文件夹打开必须快速返回：已有绑定立即出线路；未绑定只给极短等待，后台单飞继续
    绑定，下一次轮询/重进即可显示完整线路，避免二级菜单卡 8 秒。
    """
    # 强制刷新指令：body 带 refresh=1/force=1 时取消旧任务、清掉旧缓存，
    # 重新触发全网搜索绑定。用于「刷出空白/加载中」时手动强制刷新出资源。
    _force = str(body.get("refresh") or body.get("force") or "") in ("1", "true", "yes")
    brief = store.get_title_by_guid(parent)
    if _force or not brief or not (brief.get("lines") or {}):
        # 冷片（榜单 chart 或海量分类 catalog，均可能尚未落库），或旧记录是
        # 空 lines 的“假绑定”：进入二级目录即主动按片名搜索并在本次请求内
        # 等待绑定，命中后直接列出可播线路。空 lines 必须重试，不能永久卡 0 条。
        brief = (await ensure_folder_bound(parent, force=True) if _force
                 else await ensure_folder_bound(parent))
        if not brief:
            _CHART_FAILED_TS.pop(parent, None)
            _CHART_FAIL_LEVEL.pop(parent, None)
    title = (brief or chart_cache.get_guid(parent) or
             catalog.find_brief_by_guid(parent) or {}).get("title", "")
    if not brief:
        # 未命中：客户端对 item/list 的等待可容忍很久（实测 300s 仍不报错），
        # 这里返回空列表让客户端继续显示「加载中」并自动重试；后台绑定
        # （单飞 + 全源兜底）命中后，客户端重试/重进即出真实线路。
        # 不塞占位卡——can_play=None 会被 TV 严格模型解析为「无数据/加载失败」。
        return JSONResponse({"code": 0, "msg": "", "data": {
            "mdb_name": title or "线路", "mdb_category": "Movie", "top_dir": "",
            "dir": parent, "total": 0, "list": [], "jump_list": None}})
    # 海量库条目通常只带建库源的一条线路；进二级目录时补一次同名同年聚合，
    # 让「资源站线路」不止一个。首次最多等 4s，剩余交给后台单飞继续补。
    _is_catalog = bool(brief.get("catalog_scope"))
    if not _is_catalog:
        try:
            _is_catalog = catalog.find_brief_by_guid(parent) is not None
        except Exception:
            _is_catalog = False
    if (_is_catalog and len(brief.get("lines") or {}) < _LINE_FILL_MIN
            and start_fill_lines(parent)):
        _deadline = time.monotonic() + 4.0
        while time.monotonic() < _deadline:
            await asyncio.sleep(0.2)
            _nb = store.get_title_by_guid(parent)
            if _nb and len(_nb.get("lines") or {}) > len(brief.get("lines") or {}):
                brief = _nb
                if len(brief.get("lines") or {}) >= 4:
                    break
    index = _vod_resume_index(brief)
    lines = store.target_lines({"online_guid": parent, "index": index})
    if not lines:
        # brief 里有线路名，但当前集没有一条可直放/可解析的地址（建库源失效、
        # 只有解析线却缺 play_from 等）。强制重绑一次，避免用户看到 0 条线路。
        brief = await ensure_folder_bound(parent, force=True) or brief
        index = _vod_resume_index(brief)
        lines = store.target_lines({"online_guid": parent, "index": index})
    # 榜单冷片首开只等快源，通常 2-3 条线路；后台全源补线一般 1s 左右完成。
    # 线路不足 6 条时多等 1.2s，让“切换线路”首屏就尽量完整；不改变播放选线。
    if (lines and len(lines) < _LINE_FILL_MIN and not _is_catalog
            and parent in _FOLDER_ENRICH):
        _deadline = time.monotonic() + 1.2
        while time.monotonic() < _deadline:
            await asyncio.sleep(0.15)
            _nb = store.get_title_by_guid(parent)
            if not _nb:
                continue
            _idx = _vod_resume_index(_nb)
            _new = store.target_lines({"online_guid": parent, "index": _idx})
            if len(_new) > len(lines):
                brief, index, lines = _nb, _idx, _new
                if len(lines) >= _LINE_FILL_MIN:
                    break
    # 同一资源站常有“解析线 + m3u8直放线”两种技术线路。二级海报墙按来源聚合，
    # 每个来源只展示一张卡，优先 m3u8/直放线；解析线仍可进入播放后的线路菜单。
    source_rows: dict[str, dict] = {}
    for t in lines:
        line = t.get("line")
        if not line:
            continue
        provider = line.split("::", 1)[0]
        old = source_rows.get(provider)
        if old is None:
            source_rows[provider] = t
            continue
        old_direct = bool(old.get("m3u8") or not old.get("resolve"))
        new_direct = bool(t.get("m3u8") or not t.get("resolve"))
        if new_direct and not old_direct:
            source_rows[provider] = t
    rows = [_vod_line_card(brief, t["line"], index, parent)
            for t in source_rows.values() if t.get("line")]
    # 同系列多季：搜索结果里已把「第X季」收成一格，这里把其余季的线路一起陈列。
    # 线路卡的 item guid 里编的是那一季自己的 guid，点哪条就按该季该源播。
    rows.extend(_season_sibling_rows(brief))
    rows = clientmod.normalize_cards(rows, client)
    # 电视剧线路墙仍归入 TV，保证客户端加载剧集模型与选集入口。
    mdb_category = "TV" if inj.is_tv(brief) else "Movie"
    return JSONResponse({"code": 0, "msg": "", "data": {
        "mdb_name": f"{brief.get('title', '')} · {len(rows)}条线路",
        "mdb_category": mdb_category, "top_dir": "", "dir": parent,
        "total": len(rows), "list": rows, "jump_list": None}})


# 红果库聚合取数上限（每个板块），需覆盖单板块真实总量（短剧约 850 条），
# 否则 total 显示全量而池子被截断，翻到中后段会空页。
_HG_POOL_LIMIT = 400


def _hg_page_size() -> int:
    """红果库每页条数：以管理台设置为准（hongguo_page_size，默认 10，可改）。"""
    try:
        raw = config.get().get("hongguo_page_size", 10)
        size = int(raw)
    except (TypeError, ValueError):
        size = 10
    return max(1, min(200, size))


def _hg_page_of(body: dict) -> tuple:
    """解析客户端分页参数，返回 (page, size, start)。

    写法与榜单/海量/单源独立库一致：客户端 page_size/limit 优先，管理台
    「每页条数」（hongguo_page_size）只在客户端没传时兜底；同时支持客户端
    直传 offset（飞牛影视端部分列表只用 offset+count）。
    """
    page = 1
    for k in ("page", "page_index", "page_num", "pageNo", "p", "pn"):
        v = body.get(k)
        if isinstance(v, int) and v >= 0:
            page = v if v >= 1 else v + 1
            break
    page = max(1, page)
    size = 0
    for k in ("page_size", "pageSize", "page_count", "limit", "size", "count"):
        v = body.get(k)
        if isinstance(v, int) and v > 0:
            size = v
            break
    if size <= 0:
        size = _hg_page_size()
    size = max(1, min(200, size))
    raw_off = body.get("offset")
    if isinstance(raw_off, int) and raw_off >= 0:
        start = raw_off
    else:
        start = (page - 1) * size
    return page, size, max(0, start)


def _hg_fix_posters(cards: list) -> list:
    """海报字段按飞牛官方契约归一（对照官方 /v/api/v1/item/list 实测）：
    poster 为裸 /online/<token>.jpg 字符串，posters/backdrops 同为字符串；
    客户端会自行拼 /v/api/v1/sys/img 前缀，这里再拼会变成双前缀 404。"""
    for cd in cards or []:
        if not isinstance(cd, dict):
            continue
        for key in ("poster", "posters", "backdrop", "backdrops"):
            v = cd.get(key)
            if isinstance(v, list):
                v = next((x for x in v if isinstance(x, str) and x), "")
            if isinstance(v, str) and v.startswith("/v/api/v1/sys/img/"):
                v = v[len("/v/api/v1/sys/img"):]
            cd[key] = v
    return cards


async def _hg_library_list(request: Request, body: dict, client,
                           source: str = "short_play") -> JSONResponse:
    """红果短剧库内浏览：内容 = 已开启板块（短剧/漫剧/AI短剧/榜单）合并后的列表。"""
    _label = hgi.source_label(source)
    if not _hg_on():
        return JSONResponse({"code": 0, "msg": "", "data": {
            "mdb_name": _label, "mdb_category": "Mix", "top_dir": "",
            "dir": _label, "jump_list": [], "total": 0, "list": []}})
    page, size, start = _hg_page_of(body)
    try:
        # 首屏绝不能等整轮聚合（预算 35s）+ 逐部补集数（15s），否则打开红果库
        # 要 40~60 秒，网关先 504。这里只用现成快照，过期由后台刷新。
        pool = await hgi.lib_pool_fast(limit=_HG_POOL_LIMIT)
    except Exception:  # noqa: BLE001
        _log.warning("红果库浏览失败 source=%s", source, exc_info=True)
        pool = []
    total_all = len(pool)
    rows = pool[start:start + size]
    name = _label if page <= 1 else ""
    try:
        # 集数只吃缓存，缺失的丢后台补（下一屏/下次打开就有）
        await hgi.fill_counts(rows, wait=0)
    except Exception:  # noqa: BLE001
        _log.debug("红果库集数补齐失败", exc_info=True)
    cards = _hg_fix_posters(clientmod.normalize_cards([_apply_marks(r) for r in rows], client))
    try:
        total_n = await hgi.lib_count_all()
    except Exception:  # noqa: BLE001
        total_n = 0
    try:
        hgi.note_count(total_all, source)
    except Exception:  # noqa: BLE001
        pass
    total = int(total_n or 0)
    if total <= 0:
        total = total_all
    total = max(total, total_all)
    return JSONResponse({"code": 0, "msg": "", "data": {
        "mdb_name": name, "mdb_category": "Mix", "top_dir": "",
        "dir": _label, "jump_list": [], "total": total,
        "list": cards}})


@app.post("/v/api/v1/item/list")
async def item_list(request: Request):
    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
    except Exception:
        body = {}
    aguid = body.get("ancestor_guid")
    client = _client_of(request)

    # 子账号无权限 / 被隐藏的虚拟库：直接透传官方（官方不认识该 guid → 库不存在）
    parent = body.get("parent_guid") or aguid
    return await _item_list_impl(request, body, aguid, client, parent)


def _lib_key_of_guid(guid):
    """虚拟库 guid → 稳定库键（含单源独立库），非虚拟库返回 None。"""
    if not guid:
        return None
    try:
        k = vlibs.key_of_guid(guid)
        if k:
            return k
    except Exception:  # noqa: BLE001
        pass
    try:
        for s0 in config.all_sources():
            if standalone_lib_guid(s0["id"]) == guid:
                return vlibs.make_key(vlibs.K_STANDALONE, s0["id"])
    except Exception:  # noqa: BLE001
        pass
    return None


async def _item_list_impl(request: Request, body: dict, aguid, client, parent):
    # 同步状态打点：影视端打开虚拟库 = 一次真实同步，供管理台「最近同步 / 状态」显示
    try:
        _k = _lib_key_of_guid(aguid) or _lib_key_of_guid(parent)
        if _k:
            libsync.mark_access(_k)
    except Exception:  # noqa: BLE001
        pass
    # 子账号无权限 / 被隐藏的虚拟库：直接透传官方（官方不认识该 guid → 库不存在）
    if any(g and not _viewer_can_open_lib(request, g) for g in (aguid, parent)):
        return await forward_upstream(request)
    # 自建「影视分类」库：重映射到内建榜单/海量库，仅在返回体上换标题
    _cl = _cl_by_guid(aguid) or _cl_by_guid(parent)
    if _cl and _cl["target_guid"]:
        _clbody = dict(body)
        _clbody["ancestor_guid"] = _cl["target_guid"]
        if _clbody.get("parent_guid"):
            _clbody["parent_guid"] = _cl["target_guid"]
        _clresp = await _item_list_impl(request, _clbody, _cl["target_guid"], client,
                                        _clbody.get("parent_guid") or _cl["target_guid"])
        return _cl_relabel(_clresp, _cl)
    _hglsrc = hgi.source_of(aguid) or hgi.source_of(parent)
    if _hglsrc:
        return await _hg_library_list(request, body, client, _hglsrc)
    if aguid == T4_LIB_GUID or parent == T4_LIB_GUID or _t4_node(parent):
        node = _t4_node(parent)
        # 库根直进但没有任何启用的 T4 源（如唯一源被删除）：返回空列表 200，不实例化
        # 任何 T4 运行时；子节点若存在仍按其源处理。
        if node is None and not _t4_sources():
            return JSONResponse({"code": 0, "msg": "", "data": {
                "mdb_name": T4_LIB_TITLE, "mdb_category": "Mix", "top_dir": "",
                "dir": T4_LIB_TITLE, "jump_list": [], "total": 0, "list": []}})
        started = time.monotonic()
        try:
            if node and node["kind"] == "title":
                await asyncio.wait_for(_get_t4_service().ensure_detail(
                    ext_client(request), node["target_guid"]), timeout=35)
            data = await asyncio.wait_for(
                _get_t4_browser().listing(ext_client(request), parent or T4_LIB_GUID, body),
                timeout=35)
        except asyncio.TimeoutError:
            _log.warning(
                "T4 browse timeout source=%s node=%s kind=%s page=%s elapsed_ms=%d",
                (node or {}).get("source_id", ""), parent,
                (node or {}).get("kind", "root"), body.get("page", 1),
                int((time.monotonic() - started) * 1000))
            return JSONResponse({"code": -1, "msg": "T4 浏览超时，请稍后重新进入",
                                 "data": None}, status_code=504)
        except t4.T4Error as exc:
            _log.warning("T4 browse failed: %s", exc)
            return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                                status_code=502)
        data["list"] = clientmod.normalize_cards(
            [_apply_marks(row) for row in data["list"]], client)
        return JSONResponse({"code": 0, "msg": "", "data": data})

    # —— TVBox 加固源专区库 ——

    # —— 🛡加固影视：OK影视 式目录树（源→分类→无限海报墙），只读后台缓存，即时返回 ——


    # —— TVBox 式二级线路海报墙：一级影片文件夹，二级固定线路 VOD 卡 ——
    folder_og = _parse_line_folder_guid(parent)
    if folder_og:
        return await _vod_line_folder(folder_og, body, client)

    # —— 单源独立媒体库：该源四类交错成一条最近更新流 ——
    sscope = standalone_source_of(aguid) if aguid else None
    if sscope is not None and \
            any(s["id"] == sscope for s in standalone_sources_active()):
        src = next((s for s in config.all_sources() if s["id"] == sscope), {})
        lib_name = standalone_lib_name(src)
        if not catalog.standalone_available(sscope):
            if catalog.routes_stale() and not catalog._refreshing:
                asyncio.create_task(
                    catalog.refresh_routes(config.enabled_sources()))
            return JSONResponse({"code": 0, "msg": "", "data": {
                "mdb_name": lib_name, "mdb_category": "Mix", "top_dir": "",
                "dir": "", "total": 0, "list": [], "jump_list": None}})
        page = max(1, int(body.get("page") or body.get("page_index") or 1))
        page_size = max(1, min(int(body.get("page_size") or 22), 100))
        offset = int(body["offset"]) if body.get("offset") is not None \
            else (page - 1) * page_size
        briefs, total = await catalog.standalone_window(sscope, offset, page_size)
        rows = []
        for b in briefs:
            row = inj.search_item(b)
            row["title"] = (b.get("title") or "") + (
                f" ·{b['remarks']}" if b.get("remarks") else "")
            row["ancestor_guid"] = aguid
            row["ancestor_name"] = lib_name
            row["ancestor_category"] = "Mix"
            row["video_guid"] = video_guid(b["guid"])
            _apply_marks(row)
            rows.append(_vod_directory_card(row))
        rows = clientmod.normalize_cards(rows, client)
        if offset == 0:
            warm_catalog_briefs(briefs[:18])
        return JSONResponse({"code": 0, "msg": "", "data": {
            "mdb_name": lib_name, "mdb_category": "Mix", "top_dir": "",
            "dir": "", "total": total, "list": rows, "jump_list": None}})

    # —— 海量分类片库：按资源站分类深翻，前端无限滚动逐页请求 ——
    ccat = CATALOG_GUID_CAT.get(aguid)
    if ccat is not None:
        mdb_name = catalogmod.catalog_title(ccat)
        mdb_cat = catalogmod.catalog_mdb(ccat)
        if not catalog_enabled() or not catalog.available(ccat):
            return JSONResponse({"code": 0, "msg": "", "data": {
                "mdb_name": mdb_name, "mdb_category": mdb_cat, "top_dir": "",
                "dir": "", "total": 0, "list": [], "jump_list": None}})
        # 路由表过期则后台重建（不阻塞）
        if catalog.routes_stale() and not catalog._refreshing:
            asyncio.create_task(catalog.refresh_routes(config.enabled_sources()))
        page = int(body.get("page") or body.get("p") or body.get("page_index")
                   or body.get("pn") or 1)
        page = max(1, page)
        page_size = int(body.get("page_size") or 22)
        page_size = max(1, min(page_size, 100))
        offset = int(body["offset"]) if body.get("offset") is not None \
            else (page - 1) * page_size
        total = catalog.total(ccat)
        offset = max(0, min(offset, total))
        briefs = await catalog.get_window(ccat, offset, page_size)
        rows = _catalog_filter([_catalog_card(b, ccat) for b in briefs], body)
        rows = clientmod.normalize_cards(rows, client)
        if offset == 0:
            warm_catalog_briefs(briefs[:18])
        return JSONResponse({"code": 0, "msg": "", "data": {
            "mdb_name": mdb_name, "mdb_category": mdb_cat, "top_dir": "",
            "dir": "", "total": total, "list": rows,
            "jump_list": None}})

    cat = CHART_GUID_CAT.get(aguid)
    if cat is None:
        # 兼容旧的“最近更新”热门库 guid（单库/剧集库）→ 榜单剧集库
        cat = "tv" if aguid in (HOT_LEGACY_GUID, HOT_LIB_GUIDS.get("tv")) else \
            HOT_GUID_CAT.get(aguid)
    if cat is None:
        return await forward_upstream(request)
    mdb_name = chartmod.chart_cat_title(cat)
    mdb_cat = chartmod.chart_cat_mdb(cat)
    if not charts_enabled():
        return JSONResponse({"code": 0, "msg": "", "data": {
            "mdb_name": mdb_name, "mdb_category": mdb_cat, "top_dir": "",
            "dir": "", "total": 0, "list": [], "jump_list": None,
        }})
    # 榜单只读、秒开；缓存过期时后台补刷（stale-while-revalidate），不阻塞本次响应。
    interval = max(1800, int(config.get().get("hot_refresh_interval", 6 * 3600)))
    try:
        if chart_cache.stale(interval) and not chart_cache._refreshing:
            asyncio.create_task(chart_cache.refresh(force=True))
    except Exception:
        pass
    all_rows = _chart_rows_all(body, cat)
    page_size, start, end = _page_args(body, len(all_rows))
    out_rows = all_rows[start:end]
    out_rows = clientmod.normalize_cards(out_rows, client)
    # 浏览热门库本页卡片时，后台提前搜源绑定（不阻塞列表）。这样用户点进某部片时
    # 多数已绑定，preset/main 不必现场等 9~25s 的榜单匹配，实现热门库也“秒播”。
    # 仅预解析首页前若干张（通常就是屏幕可见区），避免一次性压垮聚合源。
    # 浏览热门库【每一页】都后台搜源绑定（不阻塞列表），按展示顺序处理、显示一页
    # 匹配一页：用户翻到第 2/3 页点进去时也大多已绑定，preset/main 不必现场等。
    # 仅本页前若干张（≈屏幕可见区）、去重 + 冷却限流，避免翻页压垮聚合源。
    try:
        # 只后台绑定当前屏幕可见的前6张，避免一页18张并发聚合拖慢二次进入；
        # 绑定是单飞且不阻塞海报墙，二级文件夹可直接复用结果。
        # 注意：列表里给客户端的是「线路文件夹」guid(fnmedia-line-folder:xxx)，
        # 必须剥回榜单 guid，否则 is_chart_guid 判定失败、预绑定从来没跑过。
        _pre = []
        for _r in out_rows[:6]:
            _g = _r.get("guid") or ""
            _g = _parse_line_folder_guid(_g) or _g
            if _g:
                _pre.append(_g)
        for g in _pre:
            if chart_cache.is_chart_guid(g) and not store.get_title_by_guid(g) \
                    and g not in _chart_resolving \
                    and g not in _CHART_SLOW_RUNNING \
                    and _chart_cooldown_left(g) <= 0:
                # 浏览期预绑定走快速通道：2s 软超时、跳过全源兜底，使二级文件夹
                # 单飞复用的是“快任务”，不会被 25s 兜底占住而拖到 App 网关超时。
                start_resolve_chart(g, prefetch=True,
                                    fast_soft_timeout=_FOLDER_FAST_SOFT,
                                    fast_skip_fallback=True)
    except Exception:
        pass
    _payload = {"code": 0, "msg": "", "data": {
        "mdb_name": mdb_name,
        "mdb_category": mdb_cat,
        "top_dir": "",
        "dir": "",
        "total": len(all_rows),
        "list": out_rows,
        "jump_list": None,
    }}
    return JSONResponse(_payload)


_LONE_EP_RE = re.compile(r"(?:更新至|全|共)?\s*第?\s*(\d{1,4})\s*集")
_SEASON_TAIL_RE = re.compile(r"第\s*[0-9一二三四五六七八九十百]+\s*季\s*$")


def _plain_card_title(card: dict) -> str:
    """卡片标题去掉自家【】前缀，只留片名+备注，便于做集数判断。"""
    return re.sub(r"^【[^】]*】", "", str(card.get("title") or "")).strip()


def _lone_episode_card(card: dict) -> bool:
    """「一整部剧却只有一条播放地址」的条目。

    现场表现：搜出来一条《……第三季》，点进去只有 1 分 17 秒、没有选集——因为
    源站对短剧常常一集一条记录，条目本身却顶着整部剧的名字。这种条目放进搜索
    结果就是坑：用户以为点开能看整部，实际只有一集。
    判据（任一）：
      - 标题/备注里写明集数（更新至 N 集 / 全 N 集 / 第 N 集）而卡片只有 1 集；
      - 标题以「第 X 季」结尾而卡片只有 1 集（一整季不可能只有一条流）。
    单集电影（没有任何连载标记）不受影响。
    """
    try:
        if int(card.get("number_of_episodes") or 0) > 1:
            return False
    except Exception:  # noqa: BLE001
        pass
    text = _plain_card_title(card)
    if not text:
        return False
    m = _LONE_EP_RE.search(text)
    if m:
        try:
            if int(m.group(1)) >= 2 or "更新" in text:
                return True
        except Exception:  # noqa: BLE001
            pass
    return bool(_SEASON_TAIL_RE.search(text))


def _collapse_hg_cards(cards: list[dict], keyword: str) -> list[dict]:
    """把搜索结果里红果同一部剧的多季收成一条，其余结果原样保留（顺序不变）。

    红果把每一季当独立剧上架：搜「诡异入侵」会回「…」「…第二季」「…第三季」
    三条。详情页本来就按内核的季关系列出全部季（三张季卡），列表层没必要让
    同一部剧占三格。用户明确搜「第X季」时不合并，否则会把想找的那一季藏掉
    （规则在 hginject._collapse_seasons）。
    """
    if not cards:
        return cards
    hg_cards = [c for c in cards if str(c.get("guid") or "").startswith("hg:")]
    if len(hg_cards) < 2:
        return cards
    try:
        kept = {id(c) for c in hgi._collapse_seasons(hg_cards, keyword)}
    except Exception:  # noqa: BLE001
        return cards
    return [c for c in cards
            if not str(c.get("guid") or "").startswith("hg:") or id(c) in kept]


_CARD_PREFIX_RE = re.compile(r"^【[^】]*】\s*")
# 卡片标题尾部的季标记（合并后只显示整部剧名）
_CARD_SEASON_TAIL_RE = re.compile(
    r"\s*(?:第\s*[一二两三四五六七八九十0-9]+\s*季|season\s*\d+)\s*$", re.I)


def _season_card_title(card: dict) -> str:
    """卡片标题去掉「【在线】」前缀与尾部「 ·已完结」之类的状态，只留片名。"""
    text = _CARD_PREFIX_RE.sub("", str(card.get("title") or ""))
    return re.split(r"\s*·", text)[0].strip()


def _card_season(title: str) -> tuple[str, int]:
    """「入侵第二季」→("入侵", 2)；没有「第X季/Season N」标记时返回 ("", 0)。

    复用列表/目录一直在用的 _season_key（规范化基础名 + ("cn"|"en", 季号)），
    保证搜索合并与二级目录绑定用的是同一套季判定。
    """
    base, key = _season_key(title)
    if not key:
        return "", 0
    return base, max(1, int(key[1]))


def _card_group_key(card: dict) -> tuple[str, int]:
    """卡片所属“同一部剧”的组键：(规范化基名, 季号)。

    带「第X季/Season N」的按基名归组（「入侵第二季」→("入侵",2)）；
    不带季名的整部剧用它自己的片名当基名、季号记 0，这样「入侵」与
    「入侵第三季」也能归到同一组（0 最小，合并时留整部剧那条）。
    """
    text = _season_card_title(card)
    base, season = _card_season(text)
    if base:
        return base, season
    return _norm_title(text), 0


def _order_by_relevance(cards: list[dict], keyword: str = "") -> list[dict]:
    """把与搜索词真正相关的卡片排到前面，完全无关的模糊命中压到末尾。

    源站对关键词常做联想式模糊搜索：搜「诡异入侵」会回「血族第一季」「鬼入侵」
    这类同名不沾边的条目，默认还会排在红果/精确结果前面。这里只做稳定分区，
    不丢任何结果（无关的仍在末尾，翻下去还能看到）。
    """
    if not cards:
        return cards
    kw = _norm_title(keyword or "")
    if not kw:
        return cards
    toks = [_norm_title(t) for t in
            re.split(r"[\s·・:：,，.。!！?？/|]+", keyword or "") if _norm_title(t)]

    def _rel(card: dict) -> bool:
        raw = _CARD_PREFIX_RE.sub("", str(card.get("title") or "")).strip()
        nt = _norm_title(raw)
        if not nt:
            return False
        if nt == kw or nt.startswith(kw) or kw in nt:
            return True
        return bool(toks) and all(t in nt for t in toks)

    rel = [c for c in cards if _rel(c)]
    if not rel or len(rel) == len(cards):
        return cards
    return rel + [c for c in cards if not _rel(c)]


def _collapse_online_seasons(cards: list[dict], keyword: str = "") -> list[dict]:
    """搜索结果里同一部剧只占一格（红果优先，其次在线按季收）。

    两种重复都在这里收掉：
      1. CMS 站把每一季当独立条目上架（「入侵第一季/第二季/第三季」）；
      2. 同一部红果短剧又被资源站重发一条（红果「诡异入侵，当值者异闻录」
         与在线「…第三季 ·全集」并列，在线那条还带【在线】标签）。
    规则：同一组里有红果卡就只留红果卡（季号最小的那张，其余季由红果详情页的
    季卡呈现）；没有红果卡时留季号最小的一条（无季名的整部剧优先）。
    只认「第X季/Season N」这种明确写法，不动「入侵异次元2」这类系列续作；
    用户明确搜某一季时不合并。
    """
    if not cards:
        return cards
    if _card_season(keyword)[1]:
        return cards
    groups: dict[str, list[dict]] = {}
    for card in cards:
        guid = str(card.get("guid") or "")
        if not guid:
            continue
        base, _season = _card_group_key(card)
        if not base:
            continue
        groups.setdefault(base, []).append(card)
    drop: set[int] = set()
    for rows in groups.values():
        if len(rows) < 2:
            continue
        hg_rows = [c for c in rows
                   if str(c.get("guid") or "").startswith("hg:")]
        if hg_rows:
            # 红果优先：留红果（季号最小那条），同剧的在线副本一起收起，
            # 免得搜索结果里同一部短剧既有一条红果、又有几条【在线】。
            hg_rows.sort(key=lambda c: _card_group_key(c)[1])
            keep = hg_rows[0]
        else:
            rows.sort(key=lambda c: _card_group_key(c)[1])
            keep = rows[0]
            # 卡片标题显示整部剧名（「入侵」），进目录后每季各出一排线路
            base_title = _CARD_SEASON_TAIL_RE.sub(
                "", _season_card_title(keep)).strip()
            if base_title:
                prefix = _CARD_PREFIX_RE.match(str(keep.get("title") or ""))
                keep["title"] = f"{prefix.group(0) if prefix else ''}{base_title}"
        for card in rows:
            if card is not keep:
                drop.add(id(card))
    if not drop:
        return cards
    return [c for c in cards if id(c) not in drop]


@app.get("/v/api/v1/search/list")
async def search_list(request: Request):
    local = await forward_upstream(request)
    q = request.query_params.get("q", "").strip()
    try:
        import json
        data = json.loads(local.body)
    except Exception:
        return local
    if not isinstance(data, dict):
        return local
    items = data.get("data")
    if not isinstance(items, list):
        items = []
    online = []
    # 子账号权限：未获“在线片源”授权的账号只搜本地，不注入在线结果
    _viewer = fnusers.resolve(request)
    _allowed = vlibs.account_online_allowed(_viewer)
    # 简拼：kn / mz / fx / fxzd。在线 CMS 不认拼音，先查本地榜单/分类/store
    # 首字母索引；红果再查本地简拼索引（见过即命中），没有才问内核。
    # 红果这一路与在线搜索并行发起：内核冷查询单页要 5~7 秒，串行会把整个
    # 搜索框拖到 10 秒以上；并行后只付一次最长耗时。
    _py: list[dict] = []
    _py_task = None
    if q and _allowed and _is_pinyin_query(q):
        try:
            _py.extend(_pinyin_search_cards(q))
        except Exception:
            _log.debug("pinyin search failed: %s", q, exc_info=True)
        if _hg_on():
            _py_task = asyncio.ensure_future(hgi.search_initials(q, limit=12))
    if q and _should_online(q) and _allowed:
        try:
            online = await asyncio.wait_for(online_search(q, src_client(request)),
                                            timeout=6.0)
        except asyncio.TimeoutError:
            # 偶发慢源/直连抖动会撞上 6s 外窗，旧实现直接当“零结果”并造成
            # 后续播放绑定也失败。只在超时时快速重试一次；正常空结果不重试。
            _log.info("online search timeout, retry once: %s", q)
            try:
                online = await asyncio.wait_for(
                    online_search(q, src_client(request)), timeout=4.0)
            except Exception:
                online = []
        except Exception:
            online = []
    if _py_task is not None:
        try:
            # 预算 9s：内核单页冷查询 5~7 秒，4s 必然超时；超时只丢红果这一路，
            # 本地简拼与在线结果照常返回。
            _py.extend(await asyncio.wait_for(_py_task, timeout=9.0))
        except Exception:
            _log.debug("红果简拼搜索失败，保持其他结果: %s", q, exc_info=True)
        finally:
            if not _py_task.done():
                _py_task.cancel()
    # 简拼还原成真名再补搜一轮：上游不认拼音，光拿 gyrq 问源站等于没问。
    # 本机索引把 gyrq 还原成《诡异入侵…》之后，用真名去搜在线源和短剧，
    # 「这一部」的全部线路和同名短剧才会一起出来。最多 3 个真名，并发跑，
    # 总耗时与一次普通搜索相同。
    if q and _allowed and _is_pinyin_query(q):
        _expand: list[str] = []
        try:
            _seen_e: set[str] = set()
            for _t in (_pinyin_titles_local(q, 3) + hgi.pinyin_titles(q, 3)):
                _t = (_t or "").strip()
                if _t and _t not in _seen_e and len(_expand) < 3:
                    _seen_e.add(_t)
                    _expand.append(_t)
        except Exception:  # noqa: BLE001
            _log.debug("简拼还原片名失败: %s", q, exc_info=True)
        if _expand:
            async def _one_expand(_t: str) -> list:
                try:
                    return await asyncio.wait_for(
                        online_search(_t, src_client(request)), timeout=6.0)
                except Exception:  # noqa: BLE001
                    return []
            _parts = []
            try:
                # 外层再压一道 4 秒：简拼搜索本来该是「快」的，补搜只是加分项，
                # 慢源拖不走整个搜索框。
                _parts = await asyncio.wait_for(
                    asyncio.gather(*[_one_expand(_t) for _t in _expand]),
                    timeout=4.0)
            except Exception:  # noqa: BLE001
                _parts = []
            _flat = [c for _part in _parts for c in _part]
            if _flat:
                # 补搜只做补充：绝不抢红果/原在线结果的前排。曾经把它前置，
                # 结果源站的「一集一条」短剧条目顶在第一条，点进去只有 1 分 17 秒。
                online = online + _flat
            # 红果这一路：本地简拼索引里没有红果卡时，用真名问一次（同名短剧）。
            if _hg_on() and not any(
                    str(c.get("guid") or "").startswith("hg:") for c in _py):
                try:
                    online = await asyncio.wait_for(
                        hgi.merge_search(_expand[0], online), timeout=3.5)
                except Exception:  # noqa: BLE001
                    _log.debug("红果真名补搜失败: %s", _expand[0], exc_info=True)
    if _py:
        def _plain_title(card: dict) -> str:
            return re.sub(r"^【[^】]*】", "", str(card.get("title") or "")).strip()
        _seen_g = {str(c.get("guid") or "") for c in online}
        _seen_t = {_plain_title(c) for c in online}
        _uniq: list[dict] = []
        for _c in _py:
            _g = str(_c.get("guid") or "")
            _t = _plain_title(_c)
            if (_g and _g in _seen_g) or (_t and _t in _seen_t):
                continue
            if _g:
                _seen_g.add(_g)
            if _t:
                _seen_t.add(_t)
            _uniq.append(_c)
        online = _uniq + online
    # 在线片库更齐全，默认把在线结果排到前面；可在管理页关闭
    if online:
        # 只有一条流的「整部剧」不进搜索结果（红果卡不受影响，它们是多集结构）
        online = [c for c in online
                  if str(c.get("guid") or "").startswith("hg:")
                  or not _lone_episode_card(c)]
        online = clientmod.normalize_cards(online, _client_of(request))
    if q and _hg_on() and not _is_pinyin_query(q):
        # 红果与在线资源同为“一等虚拟内容”：内核未就绪 / 未安装 Node / 超时
        # 都只在红果侧降级（保留原在线结果），绝不抛错打断搜索。
        try:
            online = await asyncio.wait_for(hgi.merge_search(q, online), timeout=5.0)
        except Exception:
            _log.debug("红果合并搜索失败，保持在线结果原样", exc_info=True)
    # 红果把每一季当独立剧上架，搜索/简拼索引会一次回好几条同名条目；详情页
    # 本来就能按内核季关系列出全部季，列表层不必重复展示（用户据词搜某一季时
    # 不合并，见 hginject._collapse_seasons）。
    if online:
        online = _collapse_hg_cards(online, q)
    # 在线站同样把每一季当独立条目：同一部剧的「第X季」收成一格，季在目录里选
    if online:
        online = _collapse_online_seasons(online, q)
        # 在线结果里常混着与关键词毫无关系的模糊命中（搜「诡异入侵」前 10 条是
        # 「血族」「鬼入侵」这类），把真正相关的顶上来，无关的压到末尾。
        online = _order_by_relevance(online, q)
    if config.get().get("online_first", True):
        data["data"] = online + items
    else:
        data["data"] = items + online
    return JSONResponse(data, status_code=200,
                        headers={"Content-Type": "application/json; charset=utf-8"})


# ------------------------------------------------------------- 详情 / 播放

async def _load_t4_detail(guid: str, request: Request):
    ep = store.get_episode(guid)
    if ep:
        guid = ep["online_guid"]
    if not store.get_title_by_guid(guid):
        meta = store.get_season(guid)
        if meta:
            guid = meta["online_guid"]
    # 无启用的 T4 源时：绝不实例化 T4 服务（CMS 共存契约），直接返回 None 走常规路径
    if not _t4_sources():
        return None
    try:
        await _get_t4_service().ensure_detail(ext_client(request), guid)
    except t4.T4Error as exc:
        _log.warning("T4 detail %s: %s", guid, exc)
        return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                            status_code=502)
    return None


def _t4_media_url(request: Request, mg: str, **params) -> str:
    # Native STRM players consume this URL without the browser's origin resolution.
    scheme = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    if scheme not in ("http", "https"):
        scheme = request.url.scheme
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    host = host or request.url.netloc
    return urllib.parse.urlunsplit((
        scheme, host, f"{ONLINE_PREFIX}/{mg}/t4",
        urllib.parse.urlencode(params), ""))


async def _t4_play_response(mg: str, target: dict, body: dict, request: Request):
    try:
        result = await _get_t4_service().resolve(ext_client(request), target)
        await _get_t4_media().identify(ext_client(request), result)
        if result.wrapper == "DASH":
            raise t4.T4Error("当前飞牛适配尚未验证 DASH/双轨播放，未改写为 HLS")
    except t4.T4Error as exc:
        _log.warning("T4 play %s: %s", mg, exc)
        return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                            status_code=502)
    # Headers stay server-side; unsigned public results need no extra media hop.
    if result.wrapper == "HLS":
        session = _get_t4_service().create_session(mg, target)
        link = _t4_media_url(request, mg, session=session)
    else:
        link = _t4_media_url(request, mg, line=target["line"]) \
            if result.needs_proxy else result.url
    _log.info("T4 handoff media=%s client=%s wrapper=%s delivery=%s absolute=%s",
              mg, _client_of(request).label, result.wrapper,
              "server" if result.needs_proxy else "direct",
              bool(urllib.parse.urlsplit(link).netloc))
    return JSONResponse({"code": 0, "msg": "", "data": {
        "audio_guid": "", "audio_index": -1, "hls_time": 6,
        "is_subtitle_external": 0, "media_guid": mg, "play_link": link,
        "subtitle_guid": "", "subtitle_index": -1, "subtitle_link": "",
        "video_guid": body.get("video_guid", vg_for(mg)), "video_index": 0,
        "wrapper": result.wrapper, "non_fatal_errno": None, "video_encoder": "",
        "not_supported_resolution": "", "supported_highest_resolution": ""}})


@app.api_route(f"{ONLINE_PREFIX}/{{mg}}/t4", methods=["GET", "HEAD"])
async def t4_range(mg: str, request: Request):
    target = store.resolve_media_guid(mg)
    if not target or not target.get("t4"):
        return Response("not found", status_code=404)
    if request.query_params.get("session"):
        target = _get_t4_service().session_target(mg, request.query_params["session"])
        if target is None:
            return Response("播放会话已过期，请重新播放", status_code=410)
    try:
        target = _t4_selected_target(mg, target, request.query_params, request)
    except t4.T4Error as exc:
        return Response(str(exc), status_code=400)
    try:
        result = await _get_t4_service().resolve(ext_client(request), target)
        await _get_t4_media().identify(ext_client(request), result)
        if result.wrapper == "DASH":
            raise t4.T4Error("当前飞牛适配尚未验证 DASH/双轨播放")
    except t4.T4Error as exc:
        return Response(str(exc), status_code=502)
    response = await _get_t4_media().deliver(ext_client(request), result.url, result, request)
    if response.status_code >= 400:
        _get_t4_service().invalidate_playback(target)
    return response


@app.api_route("/v/media/t4-resource/{token}", methods=["GET", "HEAD"])
async def t4_resource(token: str, request: Request):
    # T4 媒体运行时尚未创建（未启用/未播放过）：任何资源 token 都视为已过期，不实例化
    if t4_media is None:
        return Response("T4 session expired", status_code=410)
    return await t4_media.resource_response(ext_client(request), token, request)


@app.get("/v/api/v1/item/{guid}")
async def item_detail(guid: str, request: Request):
    guid = _hg_rescue_guid(guid)
    if hgi.owns(guid) or hgi.source_of(guid):
        return await _hg_item_detail(guid, request)
    if _parse_line_episode_guid(guid):
        fixed_ep = _vod_line_episode_detail(guid, _client_of(request))
        if fixed_ep is not None:
            return fixed_ep
    if _parse_line_item_guid(guid):
        fixed_detail = _vod_line_detail(guid, _client_of(request))
        if fixed_detail is not None:
            return fixed_detail
    if _parse_line_season_guid(guid):
        season_detail = _vod_line_season_detail(guid, _client_of(request))
        if season_detail is not None:
            return season_detail
    if _parse_line_folder_guid(guid):
        # 详情请求与安卓的 item/list 几乎并发（间隔仅 ~0.3s）。这里只【非阻塞触发】
        # 绑定任务（经 _FOLDER_BIND_FUT 单飞），绝不 await——否则详情响应被搜索拖慢
        # 0.9~5s，而安卓要等详情返回才渲染页面，用户会先看到整页“无数据”。
        # 详情秒回渲染页面骨架，真正的线路数据由并发的 item/list 在等待窗口内等出。
        _folder_og = _parse_line_folder_guid(guid)
        if _folder_og and not store.get_title_by_guid(_folder_og):
            prefetch_folder_binding(_folder_og)
        folder_detail = _vod_folder_detail(guid, _client_of(request))
        if folder_detail is not None:
            return folder_detail
    if guid == T4_LIB_GUID or _t4_node(guid):
        if not _viewer_can_open_lib(request, guid):
            return JSONResponse({"code": -6, "msg": "此媒体库不存在", "data": None})
        # 直进 T4 库 guid 却无启用的 T4 源：库不存在，绝不实例化 T4 运行时（共存契约）
        if guid == T4_LIB_GUID and not _t4_sources():
            return JSONResponse({"code": -6, "msg": "T4 library unavailable",
                                 "data": None})
        if guid == T4_LIB_GUID:
            data = inj._base_item(guid=guid, type="MediaDB", title=T4_LIB_TITLE,
                                  ancestor_guid="", ancestor_name="", ancestor_category="",
                                  can_play=0, play_item_guid="", play_error="", logic_type=0)
        else:
            node = _t4_node(guid)
            try:
                _get_t4_browser().source(node["source_id"])
            except t4.T4Error as exc:
                return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                                    status_code=502)
            data = _get_t4_browser().card(guid)
        return JSONResponse({"code": 0, "msg": "", "data":
                             clientmod.normalize_detail(data, _client_of(request))})
    error = await _load_t4_detail(guid, request)
    if error is not None:
        return error
    client = _client_of(request)
    # 单源独立媒体库根节点
    sscope = standalone_source_of(guid)
    if sscope is not None and \
            any(s["id"] == sscope for s in standalone_sources_active()):
        src = next((s for s in config.all_sources() if s["id"] == sscope), {})
        _pool = list(catalogmod.CATALOG_CATEGORIES)
        if features.ADULT and src.get("adult"):
            _pool = _pool + [(catalogmod.ADULT_CAT, "", "")]
        n = sum(catalog.total(c, sscope) for c, _, _ in _pool)
        data = inj._base_item(
            guid=guid, type="MediaDB", title=standalone_lib_name(src),
            can_play=1, number_of_episodes=n, local_number_of_episodes=n,
            ancestor_guid="", ancestor_name="", ancestor_category="",
            poster="", logic_type=0)
        data["play_item_guid"] = ""
        data["play_error"] = ""
        return JSONResponse({"code": 0, "msg": "", "data": data})
    # TVBox 加固源专区库根节点
    # 自建「影视分类」库根节点
    _cl = _cl_by_guid(guid)
    if _cl:
        _cln = _cl_count(_cl)
        data = inj._base_item(
            guid=guid, type="MediaDB", title=_cl["title"],
            can_play=1, number_of_episodes=_cln, local_number_of_episodes=_cln,
            ancestor_guid="", ancestor_name="", ancestor_category="",
            poster="", logic_type=0)
        data["play_item_guid"] = ""
        data["play_error"] = ""
        return JSONResponse({"code": 0, "msg": "", "data": data})
    # 海量库根节点
    if guid in CATALOG_GUID_CAT:
        ccat = CATALOG_GUID_CAT[guid]
        n = catalog.total(ccat)
        data = inj._base_item(
            guid=guid, type="MediaDB", title=catalogmod.catalog_title(ccat),
            can_play=1, number_of_episodes=n, local_number_of_episodes=n,
            ancestor_guid="", ancestor_name="", ancestor_category="",
            poster="", logic_type=0)
        data["play_item_guid"] = ""
        data["play_error"] = ""
        return JSONResponse({"code": 0, "msg": "", "data": data})
    # 榜单虚拟媒体库根节点（进入媒体库时前端会请求 item/<库guid>）。
    # 必须在透传前拦截，否则官方后端返回 -6，页面提示「此媒体库不存在」。
    if guid in CHART_GUID_CAT or is_hot_guid(guid):
        cat = CHART_GUID_CAT.get(guid) or \
            HOT_GUID_CAT.get(guid) or ("tv" if guid == HOT_LEGACY_GUID else "movie")
        n = len(chart_cache.items(cat))
        data = inj._base_item(
            guid=guid, type="MediaDB", title=chartmod.chart_cat_title(cat),
            can_play=1, number_of_episodes=n, local_number_of_episodes=n,
            ancestor_guid="", ancestor_name="", ancestor_category="",
            poster="", logic_type=0)
        data["play_item_guid"] = ""
        data["play_error"] = ""
        return JSONResponse({"code": 0, "msg": "", "data": data})
    # 榜单条目：按需用片名搜源解析；成功后复用标准详情，失败返回“暂无片源”。
    if chart_cache.is_chart_guid(guid):
        meta = chart_cache.get_guid(guid) or {}
        bound = store.get_title_by_guid(guid)
        # 旧版本可能把「XX预告片」绑成了这部片的片源：进详情时先复核，不合格就丢掉重解。
        if bound is not None and not _chart_binding_matches(guid, bound):
            _drop_chart_binding(guid)
            bound = None
        # 只有“快源+全源均无源(dead)”才在冷却内跳过；快源未命中/匹配中仍尝试，
        # 保证热门片进详情页时后台尽快完成绑定。
        if bound is None and _chart_cooldown_left(guid) <= 0:
            # 详情接口也不能把用户卡在海报墙：后台搜源 + 极短窗口，超时先返回
            # 可播骨架（play/info/stream/preset 会在播放页内继续等待同一任务）。
            fut = start_resolve_chart(guid)
            _PENDING_MEDIA_CHART[media_guid(guid)] = guid
            if fut is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(fut), timeout=0.12)
                except asyncio.TimeoutError:
                    pass
            bound = store.get_title_by_guid(guid)
        if bound is not None:
            data = inj.detail_item(bound)
            _apply_marks(data)
            # 用榜单的优质海报/评分/简介覆盖资源站元数据；若 TMDB 已提供真实
            # 横版 backdrop，则不再用竖版榜单海报覆盖横幅（海报 posters 仍优先榜单）。
            _has_tmdb_backdrop = False
            try:
                import tmdb
                _tm0 = tmdb.enrich(bound) if tmdb.enabled() else None
                _has_tmdb_backdrop = bool(_tm0 and _tm0.get("backdrop"))
            except Exception:
                pass
            if meta.get("cover"):
                for k in (("posters",) if _has_tmdb_backdrop
                          else ("backdrops", "posters")):
                    if data.get(k):
                        data[k] = inj._poster(meta["cover"])
            if meta.get("rating"):
                data["vote_average"] = str(meta["rating"])
            if meta.get("desc") and not data.get("overview"):
                data["overview"] = inj._plain_text(meta["desc"])
            return JSONResponse({"code": 0, "msg": "",
                                 "data": clientmod.normalize_detail(data, client)})
        cat = meta.get("cat", "tv")
        # 只有“快源+全源均无源(dead)”才对详情标记失败；快源未命中仍可进播放页占位。
        failed = _CHART_FAIL_LEVEL.get(guid) == "dead" \
            and _chart_cooldown_left(guid) > 0
        data = inj._base_item(
            guid=guid,
            type="Movie" if cat == "movie" else "TV",
            title=meta.get("title", ""), can_play=0 if failed else 1,
            ancestor_guid=CHART_LIB_GUIDS.get(cat, ""),
            ancestor_name=chartmod.chart_cat_title(cat),
            ancestor_category=chartmod.chart_cat_mdb(cat),
            poster=meta.get("cover", ""), logic_type=0)
        # 匹配中：标记可播，让前端能立刻进入播放页；真正失败在播放页内给出提示。
        data["play_item_guid"] = guid if not failed else ""
        if failed:
            data["play_error"] = "暂无在线片源"
            data["overview"] = (inj._plain_text(meta.get("desc")) or
                                "暂未在内置资源站找到可播片源，可过段时间再试，或用顶部搜索同名资源。")
        else:
            data["play_error"] = ""
            data["overview"] = inj._plain_text(meta.get("desc")) or data.get("overview", "")
        data["vote_average"] = str(meta.get("rating") or "0")
        data["release_date"] = meta.get("year") or ""
        data["air_date"] = meta.get("year") or ""
        _apply_marks(data)
        return JSONResponse({"code": 0, "msg": "",
                             "data": clientmod.normalize_detail(data, client)})
    # 伪造的 Season / Episode 节点
    if store.get_episode(guid):
        ep = store.get_episode(guid)
        data = inj.episode_item(ep)
        _apply_marks(data)
        return JSONResponse({"code": 0, "msg": "",
                             "data": clientmod.normalize_detail(data, client)})
    season = store.get_season(guid)
    if season:
        tv = season["online_guid"]
        brief = store.get_title_by_guid(tv)
        data = inj.season_item(brief, dict(season, guid=guid))
        return JSONResponse({"code": 0, "msg": "",
                             "data": clientmod.normalize_detail(data, client)})
    brief = store.get_title_by_guid(guid)
    if not brief:
        return await forward_upstream(request)
    data = inj.detail_item(brief)
    _apply_marks(data)
    return JSONResponse({"code": 0, "msg": "",
                         "data": clientmod.normalize_detail(data, client)})


@app.get("/v/api/v1/season/list/{guid}")
async def season_list_route(guid: str, request: Request):
    return await _season_list_impl(guid, request)


@app.get("/v/api/v1/item/season/list")
async def season_list_query_route(request: Request):
    """query 形式取季（?guid=xxx），播放器内选集面板可能先问季再问集。"""
    guid = (request.query_params.get("guid")
            or request.query_params.get("item_guid")
            or request.query_params.get("tv_guid") or "")
    if not guid:
        return await forward_upstream(request)
    return await _season_list_impl(guid, request)


async def _season_list_impl(guid: str, request: Request):
    guid = _hg_rescue_guid(guid)
    if hgi.owns(guid):
        return await _hg_season_list(guid, request)
    # TVBox 二级线路文件夹（fnmedia-line-folder:...）：它是「按线路聚合」的目录，
    # 不是原生季。官方后端不认识该 guid，透传会 invalid sign → 客户端「加载失败」。
    # 本地返回单个合成季卡（原生 CMS 包装形状），让客户端继续用 episode/list 渲染集。
    if _parse_line_folder_guid(guid):
        _og = _parse_line_folder_guid(guid)
        _brief = store.get_title_by_guid(_og)
        _title = (_brief or chart_cache.get_guid(_og) or
                  catalog.find_brief_by_guid(_og) or {}).get("title", "")
        _sg = _line_season_guid(_og, "", 1)
        rows = [inj._base_item(
            guid=_sg, type="Season", title="第1季",
            parent_guid=_line_item_guid(_og, "", 0) if _brief else guid,
            parent_title=_title, tv_title=_title,
            ancestor_guid=_line_folder_guid(_og), ancestor_name=_title,
            ancestor_category="TV" if (_brief and inj.is_tv(_brief)) else "Movie",
            season_number=1,
            number_of_episodes=_line_episode_count(_og, "") if _brief else 0,
            can_play=None, poster="")]
        _c = _client_of(request)
        # 飞牛 Web 只在季卡 can_play=1 且集数非 0 时才继续请求 episode/list 渲染选集，
        # can_play=null 会被当成“合成包装季”直接隐藏选集入口（安卓/TV 读原生 CMS 形状，
        # null 一样能播）。与普通季卡分支保持同一规则：仅 Web 补可播放 + 真实集数，
        # 纯展示层差异，不动选线/播放策略。
        if _c.kind == clientmod.WEB and _brief:
            rows[0]["can_play"] = 1
            if not rows[0].get("number_of_episodes"):
                rows[0]["number_of_episodes"] = _line_episode_count(_og, "")
        return JSONResponse({"code": 0, "msg": "",
                             "data": clientmod.normalize_cards(rows, _c)})
    error = await _load_t4_detail(guid, request)
    if error is not None:
        return error
    parsed_line = _parse_line_item_guid(guid) or _parse_line_season_guid(guid)
    fixed_line = parsed_line[1] if parsed_line else None
    fixed_season = parsed_line[2] if parsed_line else 1
    if parsed_line:
        guid = parsed_line[0]
    else:
        # 基础季 guid（season_guid(og, 1)）：Web 播放页会拿 play/info 里的父级季
        # guid 回查 season/list 来渲染选集。虚拟季 guid 官方后端不认识（透传只会
        # invalid sign），此前直接转发导致播放页取不到季/集而闪退回列表。
        _season_meta = store.get_season(guid)
        if _season_meta:
            guid = _season_meta.get("online_guid") or guid
            fixed_season = _season_meta.get("season") or fixed_season
    brief = store.get_title_by_guid(guid)
    if not brief or not inj.is_tv(brief):
        return await forward_upstream(request)
    client = _client_of(request)
    rows = inj.season_list(brief)
    if fixed_line:
        for row in rows:
            try:
                sn = int(row.get("season_number") or fixed_season or 1)
            except (TypeError, ValueError):
                sn = 1
            row["guid"] = _line_season_guid(guid, fixed_line, sn)
            row["parent_guid"] = _line_item_guid(guid, fixed_line, 0)
    # 飞牛 Web 对 can_play=null / 集数 0 的“合成包装季”不渲染选集入口（拉完
    # season/list 后不再请求 episode/list），表现为剧集不显示、无法切集；而 App/TV
    # 依赖原生 CMS 包装形状（null/0，由其自行统计），给真实集数反而隐藏集列表。
    # 故仅对 Web 端把季卡补成可播放 + 真实集数，纯展示层差异，不改任何播放/选线策略。
    if client.kind == clientmod.WEB:
        for row in rows:
            row["can_play"] = 1
            if not row.get("number_of_episodes"):
                if fixed_line:
                    row["number_of_episodes"] = _line_episode_count(guid, fixed_line)
                else:
                    try:
                        row["number_of_episodes"] = len(
                            store.tv_episode_guids(guid, regular_only=True))
                    except Exception:
                        pass
    return JSONResponse({"code": 0, "msg": "",
                         "data": clientmod.normalize_cards(rows, client)})


@app.get("/v/api/v1/episode/list/{guid}")
async def episode_list_route(guid: str, request: Request):
    return await _episode_list_impl(guid, request)


async def _episode_list_impl(guid: str, request: Request):
    guid = _hg_rescue_guid(guid)
    if hgi.owns(guid):
        return await _hg_episode_list(guid, request)
    # guid 可能是伪造的 season guid、固定线路卡/线路季 guid，也可能是 tv guid
    parsed_item = _parse_line_item_parts(guid)
    parsed_season = _parse_line_season_guid(guid)
    parsed_line = (parsed_item[:3] if parsed_item else parsed_season)
    fixed_line = parsed_line[1] if parsed_line else None
    fixed_season = (parsed_item[3] if parsed_item and parsed_item[3]
                    else parsed_season[2] if parsed_season else None)
    if parsed_line:
        guid = parsed_line[0]
    season = store.get_season(guid)
    tv = season["online_guid"] if season else None
    if not tv:
        brief = store.get_title_by_guid(guid)
        if brief and inj.is_tv(brief):
            tv = guid
    if not tv:
        _log.info("集列表未命中本地库，透传 guid=%s path=%s", guid, request.url.path)
        return await forward_upstream(request)
    error = await _load_t4_detail(tv, request)
    if error is not None:
        return error
    client = _client_of(request)
    season_number = season["season"] if season else fixed_season
    rows = inj.episode_list(store.get_title_by_guid(tv), season_number)
    if fixed_line:
        line_season = _line_season_guid(tv, fixed_line, season_number or 1)
        for _i, row in enumerate(rows):
            ep_g = row.get("guid")
            if not ep_g:
                continue
            # 集身份必须按列表顺序唯一编码：episode_number 在部分线路里缺失/重复，
            # 用它算 index 会让整页每集都指向同一 guid，点任何一集都落到同一目标。
            ep_index = _i
            row["guid"] = _line_episode_guid(tv, fixed_line, ep_index,
                                             season_number or 1)
            row["episode_number"] = ep_index + 1
            row["season_number"] = season_number or 1
            row["media_guid"] = ep_media_guid(ep_g, fixed_line)
            row["video_guid"] = ep_video_guid(ep_g, fixed_line)
            row["parent_guid"] = line_season
            row["type"] = "Episode"
    return JSONResponse({"code": 0, "msg": "",
                         "data": clientmod.normalize_cards(rows, client)})


@app.get("/v/api/v1/item/episode/list")
async def episode_list_query_route(request: Request):
    """query 形式取集（?guid=xxx）：安卓/TV 播放器内的「选集」面板走这条。

    此前只对红果做了兼容，普通线路剧集一律透传官方后端；而播放器传进来的是
    本地虚拟 guid（剧集/季），官方不认识，于是面板打得开、里面一集都没有。
    现在统一走本地实现，本地没这条记录时才透传。
    """
    guid = (request.query_params.get("guid")
            or request.query_params.get("item_guid")
            or request.query_params.get("series_guid") or ""
            or request.query_params.get("season_guid") or "")
    if not guid:
        return await forward_upstream(request)
    return await _episode_list_impl(guid, request)


@app.get("/v/api/v1/item/{guid}/episodes")
async def episode_list_rest_route(guid: str, request: Request):
    """REST 形式的选集列表，同样按本地剧集处理（认不出才透传）。"""
    return await _episode_list_impl(guid, request)


@app.get("/v/api/v1/stream/list")
async def stream_list_query(request: Request):
    """Android 客户端会先用 query 形式取流清单（?guid= 或 ?media_guid=）。"""
    guid = (request.query_params.get("guid")
            or request.query_params.get("item_guid") or "")
    guid = _hg_rescue_guid(guid)
    if guid and hgi.owns(guid):
        return await _stream_list_impl(guid, request)
    media = _hg_rescue_guid(request.query_params.get("media_guid") or "")
    if media.startswith("hg:"):
        parts = media.split(":")
        item = f"hg:s{parts[2]}:{parts[3]}" if len(parts) >= 4 else ""
        if not item or not hgi.owns(item):
            return _hg_fail("红果短剧播放地址无法识别", status=404)
        return await _stream_list_impl(item, request)
    return await forward_upstream(request)


@app.get("/v/api/v1/stream/list/{guid}")
async def stream_list(guid: str, request: Request):
    return await _stream_list_impl(guid, request)


@app.post("/v/api/v1/stream/list")
async def stream_list_post(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    guid = str(body.get("guid") or body.get("item_guid") or "")
    guid = _hg_rescue_guid(guid)
    if not guid:
        return await forward_upstream(request)
    return await _stream_list_impl(guid, request)


def _relay_job_media_end(j: dict) -> float:
    """只返回实际Cluster索引到的时间，绝不用资料duration虚构覆盖范围。"""
    end = float(j.get("media_end") or 0)
    if (j.get("proc") is not None and j["proc"].returncode == 0
            and not j.get("index_finalized") and _relay_has_media(j)):
        _mkv_update_index(j)
        end = float(j.get("media_end") or 0)
    return end


def _relay_covering_job(target: dict, resume: int) -> dict | None:
    """仅复用已索引覆盖新续播点的同集同线任务，不凭空承诺未下载区域。"""
    if resume <= 0:
        return None
    base_key = _relay_key(dict(target, _relay_start=0))
    candidates = []
    for j in _RELAY_JOBS.values():
        if j.get("base_key") != base_key:
            continue
        start = int(j.get("start") or 0)
        if start > resume:
            continue
        active_index = bool(j.get("cues"))
        completed_index = (j.get("proc") is not None
                           and j["proc"].returncode == 0 and _relay_has_media(j))
        end = _relay_job_media_end(j)
        if (active_index or completed_index) and start <= resume <= end:
            candidates.append((start, end, j))
    if not candidates:
        return None
    # 优先离续播点最近的较早任务，减少播放器的向后seek距离。
    return max(candidates, key=lambda row: (row[0], row[1]))[2]


def _ios_relay_job_for(target: dict, request: Request = None) -> tuple[dict, int, str]:
    """返回实际job、resume和资源key；别名与full回退共享同一URL代际。"""
    resume = int(target.get("_relay_start") or 0)
    if not resume and request is not None:
        resume = _ios_resume_seconds(target, request)
    resume_key = _relay_key(dict(target, _relay_start=resume))
    full_key = _RELAY_RESUME_FALLBACK.get(resume_key)
    if full_key:
        return _RELAY_JOBS.get(full_key) or {}, 0, full_key
    alias = _RELAY_REUSE_ALIAS.get(resume_key)
    if alias:
        actual_key, actual_start = alias
        actual_full = _RELAY_RESUME_FALLBACK.get(actual_key)
        if actual_full:
            return _RELAY_JOBS.get(actual_full) or {}, 0, actual_full
        return _RELAY_JOBS.get(actual_key) or {}, actual_start, actual_key
    exact = _RELAY_JOBS.get(resume_key)
    if exact is not None:
        return exact, resume, resume_key
    covering = _relay_covering_job(target, resume)
    if covering is not None:
        actual_start = int(covering.get("start") or 0)
        _RELAY_REUSE_ALIAS[resume_key] = (covering["key"], actual_start)
        return covering, actual_start, covering["key"]
    return {}, resume, resume_key


def _ios_relay_url_identity(target: dict, request: Request = None) -> tuple[int, str]:
    """把fncache资源代际放进URL；job尚未创建时预留，创建后保持不变。"""
    j, resume, key = _ios_relay_job_for(target, request)
    generation = str(j.get("generation") or "")
    if not generation:
        generation = _RELAY_RESERVED_GENERATION.get(key) or os.urandom(8).hex()
        _RELAY_RESERVED_GENERATION[key] = generation
    return resume, generation


def _relay_timeline_start(j: dict) -> float:
    """零基MKV的实际源起点；输入-ss可能落在请求点之前的关键帧。"""
    if not j or not j.get("zero_based"):
        return 0.0
    try:
        return max(0.0, float(j.get("timeline_start", j.get("start")) or 0))
    except (TypeError, ValueError, OverflowError):
        return max(0.0, float(j.get("start") or 0))


def _ios_relay_duration(target: dict | None, brief: dict,
                        request: Request = None) -> int:
    """返回实际MKV时间轴时长；零基续播片段只包含全片的剩余部分。"""
    timeline_start = 0.0
    if target:
        try:
            j, resume, _key = _ios_relay_job_for(target, request)
            timeline_start = (_relay_timeline_start(j) if j.get("zero_based")
                              else (float(resume) if not j else 0.0))
            if target.get("t4"):
                timeline_start = 0  # T4仍播放自己的全时间轴HLS会话。
            if (j.get("duration_source") != "brief"
                    and float(j.get("duration") or 0) > 0):
                return int(round(max(0.0, float(j["duration"]) - timeline_start)))
            playlist_duration = _relay_duration_fallback(target)
            if playlist_duration > 0:
                return int(round(max(0.0, playlist_duration - timeline_start)))
        except Exception:  # noqa: BLE001
            pass
    runtime = (brief or {}).get("runtime")
    try:
        base = int(float(runtime) * 60) if runtime else 0
        return int(round(max(0.0, base - timeline_start)))
    except (TypeError, ValueError):
        return 0


def _ios_zero_timeline_play_info(info: dict, target: dict,
                                 request: Request) -> dict:
    """把全片历史进度转换为实际零基MKV的播放位置与剩余时间轴。"""
    if not info or _client_of(request).kind != clientmod.IOS or not target:
        return info
    try:
        if not _guess_wrapper(target)[1] or target.get("t4"):
            # T4 play/play使用自己的HLS会话，不经过MKV relay，保持全片历史语义。
            return info
        j, resume, _key = _ios_relay_job_for(target, request)
        start = (_relay_timeline_start(j) if j.get("zero_based")
                 else (float(resume) if not j else 0.0))
        item = info.get("item") if isinstance(info.get("item"), dict) else {}
        global_ts = int(float(info.get("ts") or item.get("watched_ts")
                              or item.get("ts") or 0))
        relative_ts = max(0, int(round(global_ts - start)))
        info["ts"] = relative_ts
        if item:
            item["ts"] = relative_ts
            item["watched_ts"] = relative_ts
            duration = _ios_relay_duration(
                target, {"runtime": item.get("runtime")}, request)
            if duration > 0:
                item["duration"] = duration
                item["runtime"] = max(1, int(duration / 60))
    except Exception:
        _log.info("iOS zero-based play/info mapping failed", exc_info=True)
    return info


def _apply_ios_relay_metadata(sl: dict, brief: dict, target: dict = None,
                              request: Request = None):
    """把 HLS 虚拟流统一描述为 relay 实际交付的 MKV 文件。

    duration 优先取当前 line/index 的真实媒体清单或 relay 探测结果，size 仅用于
    客户端判可播和稳定 Range 估算，绝不参与时间轴换算。两个 stream 入口必须共用
    同一 duration/size 规则。
    """
    duration = _ios_relay_duration(target, brief, request)
    relay_job, resume, _key = (_ios_relay_job_for(target, request)
                               if target else ({}, 0, ""))
    videos = sl.get("video_streams") or []
    for v in videos:
        v["wrapper"] = "MKV"
        if duration:
            v["duration"] = duration
        if not v.get("duration"):
            v["duration"] = 5400
    estimated_duration = (videos[0].get("duration") if videos else 0) or 5400
    # 零基duration已经是remaining，不能再减一次resume；旧绝对时间轴job才需要扣start。
    estimated_size = int(relay_job.get("size_est") or 0)
    if not estimated_size:
        size_duration = (estimated_duration
                         if not (target and target.get("t4")) and
                         (not relay_job or relay_job.get("zero_based"))
                         else max(0, estimated_duration - resume))
        estimated_size = int(size_duration * 4_000_000 / 8)
    for f in sl.get("files") or []:
        file_name = (brief.get("title") or "video").replace("/", "_") + ".mkv"
        parent = str(f.get("path") or "在线/video.m3u8").rsplit("/", 1)[0]
        f["file_name"] = file_name
        # iOS 按 file_stream.path 建缓存/识别实际交付格式；不能只改展示文件名，
        # 否则 wrapper/file_name 都是 MKV，path 却仍把播放器导向 HLS。
        f["path"] = parent + "/" + file_name
        if not f.get("size"):
            f["size"] = estimated_size


async def _stream_list_impl(guid: str, request: Request):
    guid = _hg_norm_guid(_hg_rescue_guid(guid))
    if hgi.owns(guid):
        return await _hg_stream_response(guid, request)
    error = await _load_t4_detail(guid, request)
    if error is not None:
        return error
    # TVBox 固定线路卡：按 guid 中携带的影片/线路/集序号返回流容器。
    fixed = _fixed_media_target(guid, request)
    if fixed is not None:
        brief = store.get_title_by_guid(fixed["online_guid"]) or {}
        ep_guids = store.tv_episode_guids(fixed["online_guid"], regular_only=True) \
            if inj.is_tv(brief) else []
        ep = store.get_episode(ep_guids[fixed["index"]]) if ep_guids and fixed["index"] < len(ep_guids) else None
        if ep is not None:
            sl = inj.episode_stream_list(ep)
        else:
            sl = inj.stream_list(brief)
        target = fixed
        # 所有固定线路的流容器都必须与 _vod_play_info 使用同一组带线路
        # media/video guid。否则播放器匹配不到当前流时可能把其它质量项
        # 误标为当前线路。
        _p_og = fixed.get("online_guid", "")
        _p_idx = int(fixed.get("index", 0) or 0)
        _p_line = fixed.get("line", "")
        _p_eg = fixed.get("ep_guid") or episode_guid(_p_og, "", _p_idx)
        _p_mg = ep_media_guid(_p_eg, _p_line)
        _p_vg = ep_video_guid(_p_eg, _p_line)
        for _f in sl.get("files") or []:
            _f["guid"] = _p_mg
        for _v in sl.get("video_streams") or []:
            _v["guid"] = _p_vg
            _v["media_guid"] = _p_mg
    else:
        ep = store.get_episode(guid)
        target = None
    if fixed is not None:
        pass
    elif ep:
        sl = inj.episode_stream_list(ep)
        target = store.get_episode_target(guid)
    else:
        brief = store.get_title_by_guid(guid)
        if not brief and chart_cache.is_chart_guid(guid):
            # 仅“快源+全源均无源(dead)”冷却内才透传官方后端；匹配中/快源未命中
            # 一律返回占位骨架，保证能进播放页并随后台绑定自动恢复。
            if _CHART_FAIL_LEVEL.get(guid) == "dead" \
                    and _chart_cooldown_left(guid) > 0:
                return await forward_upstream(request)
            # 打开详情/线路菜单也不能同步等搜源：启动后台匹配并立即返回占位线路，
            # 真正播放时 play/info/preset 会等待同一单飞任务。
            start_resolve_chart(guid)
            _PENDING_MEDIA_CHART[media_guid(guid)] = guid
            return JSONResponse({"code": 0, "msg": "",
                                 "data": _instant_stream_payload(media_guid(guid))})
        if not brief:
            return await forward_upstream(request)
        sl = inj.stream_list(brief)
        if inj.is_tv(brief):
            # 标题播放键实际播放智能续播集，线路菜单也以该集为准
            egs = store.tv_episode_guids(guid, regular_only=True)
            if egs:
                resume_guid, _ = history.resume_episode(egs)
                target = store.get_episode_target(resume_guid)
        else:
            target = store.resolve_media_guid(media_guid(guid))
    quals = _qualities(target) if target else []
    if target and target.get("t4"):
        # Menus never start a media probe. Reuse an exact episode/line result.
        playback = _get_t4_service().cached_playback(target)
        metadata = _get_t4_media().metadata.cached(playback) if playback else None
        t4_metadata.apply(sl, playback.wrapper if playback else "", metadata)
    if quals:
        sl["video_streams"][0]["resolution_type"] = quals[0]["resolution"]
        sl["video_streams"][0]["bps"] = quals[0]["bitrate"]
        sl["qualities"] = quals
        sl["cloud_storage_info"] = None
    # 打开详情/线路菜单即后台预热默认线路播放列表（单飞，真正取 main 时并入）。
    if target:
        try:
            _mg = (sl.get("video_streams") or [{}])[0].get("media_guid")
            if _mg:
                _warm_playlist(_mg, target, request)
        except Exception:
            pass
    if target is not None:
        # 固定线路卡的入参 guid 是页面条目 fnmedia-line-item:...，不是播放
        # 媒体 guid。play_link 必须与 files/video_streams/play/info 使用同一个
        # 带线路 media guid，否则 iOS 在 stream 后因身份不匹配而不请求媒体地址。
        _link_mg = guid
        if fixed is not None:
            _link_mg = ((sl.get("video_streams") or [{}])[0].get("media_guid")
                        or guid)
        sl["play_link"] = _stream_play_link(target, _link_mg, request)
        if _client_of(request).kind == clientmod.IOS and _guess_wrapper(target)[1]:
            # iOS fncache relay：stream/list 与 stream POST 共用同一 MKV 元数据。
            _tb = store.get_title_by_guid(target.get("online_guid", "")) or {}
            _apply_ios_relay_metadata(sl, _tb, target, request)
            try:
                asyncio.create_task(_ensure_relay_job(target, request))
            except Exception:  # noqa: BLE001
                pass
    return JSONResponse({"code": 0, "msg": "", "data": sl})


# ------------------------------------------------------- 收藏 / 已看（本地接管）

def _online_card_meta(guid: str) -> dict | None:
    """把一个在线 guid 解析成可用于收藏夹展示的元信息（不做网络请求）。"""
    brief = store.get_title_by_guid(guid)
    if brief:
        return {
            "title": inj._f(brief, "title"),
            "type": inj.fnos_type(brief),
            "poster": inj._f(brief, "poster"),
            "year": inj._f(brief, "year"),
            "remarks": inj._f(brief, "remarks"),
        }
    ep = store.get_episode(guid)
    if ep:
        return {"title": ep.get("ep_title") or "episode", "type": "Episode",
                "poster": "", "year": ""}
    meta = chart_cache.get_guid(guid) or {}
    if meta:
        return {"title": meta.get("title", ""),
                "type": "Movie" if meta.get("cat") == "movie" else "TV",
                "poster": meta.get("cover", ""), "year": meta.get("year", ""),
                "remarks": ""}
    return None


def _normalize_history_guid(guid: str) -> str:
    """把带线路身份的复合 guid 归一化为基础影片/集 guid，保证历史、收藏、已看
    都按原片身份记录，不按资源站拆分；非复合 guid 原样返回。"""
    if not isinstance(guid, str):
        return guid or ""
    parsed = _parse_line_item_guid(guid)
    if parsed:
        og, _line, index = parsed
        brief = store.get_title_by_guid(og)
        if brief and inj.is_tv(brief):
            return episode_guid(og, "", index)
        return og
    season = _parse_line_season_guid(guid)
    if season:
        return season_guid(season[0], season[2])
    return guid


def _is_online_item_guid(guid: str) -> bool:
    if not guid:
        return False
    if _parse_line_item_guid(guid) or _parse_line_season_guid(guid):
        return True
    if (guid in CATALOG_GUID_CAT or guid in CHART_GUID_CAT or is_hot_guid(guid)
            or standalone_source_of(guid) is not None):
        return False  # 媒体库根节点不可收藏
    if store.get_title_by_guid(guid) or store.get_episode(guid):
        return True
    if chart_cache.is_chart_guid(guid):
        return True
    return False


def _apply_marks(row: dict) -> dict:
    g = row.get("guid", "")
    if marks.is_favorite(g):
        row["is_favorite"] = 1
    if marks.is_watched(g):
        row["watched"] = 1
        row["is_watched"] = 1
        ts = marks.watched_ts(g)
        if ts:
            row["watched_ts"] = int(ts)
    return row


def _mark_extra(guid: str) -> dict:
    meta = _online_card_meta(guid) or {}
    return {
        "title": meta.get("title", ""), "type": meta.get("type", ""),
        "poster": meta.get("poster", ""), "year": meta.get("year", ""),
        "remarks": meta.get("remarks", ""),
    }


@app.put("/v/api/v1/item/favorite")
async def item_favorite_add(request: Request):
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    guid = (body.get("guid") or body.get("item_guid") or "").strip()
    if not _is_online_item_guid(guid):
        return await forward_upstream(request)
    base = _normalize_history_guid(guid)
    marks.add_favorite(base, _mark_extra(base))
    return JSONResponse({"code": 0, "msg": "", "data": {"guid": base}})


@app.delete("/v/api/v1/item/favorite")
async def item_favorite_del(request: Request):
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    guid = (body.get("guid") or body.get("item_guid") or "").strip()
    if not _is_online_item_guid(guid):
        return await forward_upstream(request)
    marks.remove_favorite(_normalize_history_guid(guid))
    return JSONResponse({"code": 0, "msg": "", "data": {"guid": guid}})


@app.post("/v/api/v1/item/watched")
async def item_watched_set(request: Request):
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    guid = (body.get("guid") or body.get("item_guid") or "").strip()
    # 允许显式取消（watched=0/is_watched=0）
    want = body.get("watched", body.get("is_watched", 1))
    try:
        want = int(want)
    except (TypeError, ValueError):
        want = 1
    if not _is_online_item_guid(guid):
        return await forward_upstream(request)
    base = _normalize_history_guid(guid)
    if want == 0:
        marks.remove_watched(base)
    else:
        marks.set_watched(base, _mark_extra(base))
    return JSONResponse({"code": 0, "msg": "", "data": {"guid": base}})


@app.delete("/v/api/v1/item/watched")
async def item_watched_del(request: Request):
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    guid = (body.get("guid") or body.get("item_guid") or "").strip()
    if not _is_online_item_guid(guid):
        return await forward_upstream(request)
    marks.remove_watched(_normalize_history_guid(guid))
    return JSONResponse({"code": 0, "msg": "", "data": {"guid": guid}})


def _favorite_card(rec: dict) -> dict | None:
    guid = rec.get("guid", "")
    brief = store.get_title_by_guid(guid)
    if brief:
        row = inj.search_item(brief)
        row["title"] = inj._f(brief, "title") + (
            f" ·{inj._f(brief, 'remarks')}" if inj._f(brief, "remarks") else "")
    elif chart_cache.is_chart_guid(guid):
        meta = chart_cache.get_guid(guid) or {}
        if not meta:
            return None
        row = chart_card(meta)
    else:
        return None  # 剧集子节点 / 已失效条目暂不在收藏夹展示
    _apply_marks(row)
    return row


@app.post("/v/api/v1/favorite/list")
async def favorite_list(request: Request):
    """收藏夹：合并官方本地收藏与本插件在线收藏，统一分页。"""
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    local = await forward_upstream(request)
    try:
        ldata = json.loads(local.body)
    except Exception:
        return local
    if not isinstance(ldata, dict):
        return local
    ldata.setdefault("data", {})
    if not isinstance(ldata["data"], dict):
        return local

    ftype = str(body.get("type") or "all")
    cards: list[dict] = []
    for rec in marks.favorite_records():
        row = _favorite_card(rec)
        if not row:
            continue
        if ftype in ("movie", "tv", "video", "other", "live"):
            t = (row.get("type") or "").lower()
            ok = (ftype == "movie" and t == "movie") or \
                 (ftype == "tv" and t in ("tv", "mix")) or \
                 (ftype in ("video", "other") and t not in ("movie", "tv", "mix"))
            if not ok:
                continue
        cards.append(row)

    official = (ldata["data"].get("list") or [])
    cards = clientmod.normalize_cards(cards, _client_of(request))
    merged = cards + list(official)
    page = max(1, int(body.get("page") or 1))
    page_size = max(1, int(body.get("page_size") or len(merged) or 50))
    start = (page - 1) * page_size
    ldata["data"]["total"] = len(merged)
    ldata["data"]["list"] = merged[start:start + page_size]
    ldata["code"] = 0
    ldata["msg"] = ""
    return JSONResponse(ldata)


def _ensure_resume_duration(info: dict) -> dict:
    """防止飞牛起播定位把有效 ts 钳成 0。

    飞牛 Web 起播用 ``e.ts > item.duration ? item.duration : e.ts`` 定位；
    在线片 item.duration 默认为 0（真实时长在 streamData 就绪后才覆盖），
    会把任何 ts>0 钳成 0，导致从头播放。这里在 duration=0 且有 ts 时给一个
    仅用于起播定位的兜底值，真实 video_stream.duration 随后仍会覆盖它。
    """
    try:
        ts = int(float(info.get("ts") or 0))
        item = info.get("item")
        if isinstance(item, dict) and ts > 0:
            dur = int(float(item.get("duration") or 0))
            if dur <= ts:
                # 留出余量，避免边界相等仍被判定 ts > duration
                item["duration"] = ts + 60
            # Web 读外层 ts；App/TV（Flutter）严格模型读 item.ts / item.watched_ts。
            # 三处续播点必须一致，否则移动端拿到 item.ts=0 会从头播放。
            item["ts"] = ts
            item["watched_ts"] = ts
            _dur = int(float(item.get("duration") or 0))
            if _dur > 0:
                item["runtime"] = max(1, int(_dur / 60))
    except (TypeError, ValueError):
        pass
    return info


def _online_play_info(guid: str, request: Request) -> dict | None:
    """对已绑定的在线标题（brief）构造原生播放 info。

    返回 None 表示该 guid 不属于在线标题（调用方应继续走榜单/上游分支）。
    与资源浏览页 open 深链共用，保证 /video 用的 guid 与播放器一致。
    """
    # 与 play/info 路由一致：先看该 guid 是否已是某个（动态解析出的）可播集
    ep = store.get_episode(guid)
    if ep:
        info = inj.episode_play_info(ep)
        rec0 = history.get(guid)
        if rec0:
            info["ts"] = rec0.get("ts", 0)
        return _ensure_resume_duration(info)
    brief = store.get_title_by_guid(guid)
    # store 缓存淘汰兜底：用历史快照重建（续播不再依赖易失的搜索缓存）
    snap_rec = history.get(guid)
    if not brief and snap_rec:
        brief, snap_ep = _history_from_snapshot(snap_rec)
        if brief is not None:
            info = (inj.episode_play_info(snap_ep) if snap_ep
                    else inj.play_info(brief))
            info["ts"] = snap_rec.get("ts", 0)
            return _ensure_resume_duration(info)
    if not brief:
        return None
    rec = history.get(guid)
    # 播放器常以影片级 online_guid 请求，但进度记在各集 guid 下。先找该剧名下
    # 最近交互的集级记录，用它的快照恢复到具体集与 ts（覆盖 store 剧集结构缺失
    # 或只有影片级旧记录的情况）。T4 剧集有独立的 resume 语义，跳过此兜底。
    if brief.get("locator", {}).get("kind") != "t4":
        latest_ep_rec = history.latest_episode_record(guid)
        # 最近一集已看完时不能优先停在其结尾；必须落入下面的
        # resume_episode，由全集历史统一选择下一集并从 0 秒起播。
        if latest_ep_rec and not history._finished(latest_ep_rec):
            _sb, _se = _history_from_snapshot(latest_ep_rec)
            if _se is not None:
                info = inj.episode_play_info(_se)
                info["ts"] = latest_ep_rec.get("ts", 0)
                return _ensure_resume_duration(info)
    if inj.is_tv(brief):
        ep_guids = store.tv_episode_guids(guid, regular_only=True)
        if ep_guids:
            # T4 远程剧集采用“回看最近交互”语义；普通 CMS 保持按集序续播
            t4_rewatch = brief.get("locator", {}).get("kind") == "t4"
            target_eg, resume_ts = history.resume_episode(
                ep_guids, latest_interaction=t4_rewatch)
            if target_eg:
                ep = store.get_episode(target_eg)
                if ep:
                    info = inj.episode_play_info(ep)
                    info["ts"] = resume_ts
                    return _ensure_resume_duration(info)
    info = inj.play_info(brief)
    if rec:
        info["ts"] = rec.get("ts", 0)
    return _ensure_resume_duration(info)


def _vod_play_info_from_snapshot(og: str, line: str, index: int,
                                 client, request: Request = None,
                                 season: int = 1) -> JSONResponse | None:
    """store 淘汰后，用历史快照为固定线路卡重建 play/info。

    快照按基础集 guid 存了当前集线路；这里尊重请求里显式的 line/index，
    只借快照里的 brief 元数据与 ts，不回注 store，避免污染完整缓存。
    """
    try:
        fixed_season = 1
        eg = episode_guid(og, "", index)
        # 显式集与历史记录必须严格对应：其他集/影片级快照只能补元数据，
        # 绝不能把它的 ts 套到本集，否则手动下一集会从上一集结尾起播。
        same_ep_rec = history.get(eg)
        rec = same_ep_rec or history.get(og) or history.latest_episode_record(og)
        if not rec:
            return None
        brief, snap_ep = _history_from_snapshot(rec)
        if not brief or not snap_ep:
            return None
        snap_ep = dict(snap_ep)
        snap_ep["index"] = index
        snap_ep["episode_number"] = index + 1
        snap_ep["ep_title"] = f"第{index + 1}集"
        snap_ep["ep_guid"] = eg
        snap_ep["season"] = snap_ep.get("season") or 1
        snap_ep["season_guid"] = season_guid(og, int(snap_ep.get("season") or 1))
        # 能从快照重建出 snap_ep（带集序号）即按剧集 Episode 处理；不能依赖
        # is_tv(brief)，因为快照只含当前集线路，_ep_count 会把连载剧误判成电影。
        if snap_ep.get("index") is not None:
            info = inj.episode_play_info(snap_ep)
            info["type"] = "Episode"
            info["guid"] = eg
            info["media_guid"] = ep_media_guid(eg, line)
            info["video_guid"] = ep_video_guid(eg, line)
            witem = info.get("item") or {}
            witem["guid"] = _line_item_guid(og, line, index)
            witem["parent_guid"] = _line_season_guid(
                og, line, int(snap_ep.get("season") or 1))
            witem["media_guid"] = ep_media_guid(eg, line)
            witem["video_guid"] = ep_video_guid(eg, line)
            info["ts"] = int((same_ep_rec or {}).get("ts", 0) or 0)
        else:
            info = inj.play_info(brief)
            info["media_guid"] = ep_media_guid(og, line)
            info["video_guid"] = ep_video_guid(og, line)
            info["ts"] = rec.get("ts", 0)
        _ensure_resume_duration(info)
        if request is not None:
            target = store.resolve_episode(og, line, index)
            if target is None and snap_ep:
                target = dict(snap_ep, online_guid=og, ep_guid=eg,
                              line=line, index=index, kind="episode")
            _ios_zero_timeline_play_info(info, target, request)
        return JSONResponse({"code": 0, "msg": "", "data":
                             clientmod.normalize_detail(info, client)})
    except Exception:
        _log.info("fixed-line snapshot fallback failed", exc_info=True)
        return None


def _vod_play_info(guid: str, client, request: Request = None) -> JSONResponse | None:
    parts = _parse_line_item_parts(guid)
    if not parts:
        return None
    og, line, index, fixed_season = parts
    fixed_season = fixed_season or 1
    brief = store.get_title_by_guid(og)
    if not brief:
        return _vod_play_info_from_snapshot(
            og, line, index, client, request, fixed_season)
    # 必须尊重请求中显式编码的集 index：线路卡已用 _vod_resume_index 生成默认
    # 续播卡，而 episode/list 的每一集与原生自动连播的“下一集”都有明确 guid。
    # 不能再拿 latest_episode_record 覆盖它，否则手动选集和连播都会退回最近观看集。
    target = store.resolve_episode(og, line, index)
    if not target:
        return _vod_play_info_from_snapshot(
            og, line, index, client, request, fixed_season)
    is_tv = inj.is_tv(brief)
    eg = episode_guid(og, "", index)
    base_guid = eg if is_tv else og
    if is_tv:
        ep = store.get_episode(eg)
        if not ep:
            return _vod_play_info_from_snapshot(
                og, line, index, client, request, fixed_season)
        # 飞牛 Web 只在 play/info 为 Episode 形状（type=Episode、parent 指向季、
        # 带 season/episode 序号）时渲染「选集」入口；TV/detail 形状会被当成独立影片而
        # 不显示选集。故 Web 多集内容复用 episode_play_info 的原生形状（与播放历史入口
        # 完全一致，该入口实测有选集），仅把 media/video guid 换成带线路版本锁定本线路。
        # App/TV 仍走下方 TV 模型，保持其原生选集/右下角集数契约不变。
        if client.kind == clientmod.WEB:
            info = inj.episode_play_info(ep)
            info["media_guid"] = ep_media_guid(eg, line)
            info["video_guid"] = ep_video_guid(eg, line)
            # Episode item 默认用基础 ep guid（不带线路），Web 点选集时会透传官方后端
            # 而失败；改成带固定线路身份的 line-item/line-season guid 与其带线路 media
            # guid，使选集链全程锁定本线路（复用已验证的 episode_list_route 固定线路链）。
            _witem = info.get("item") or {}
            _witem["guid"] = _line_item_guid(og, line, index)
            _witem["parent_guid"] = _line_season_guid(og, line, int(ep.get("season") or 1))
            _witem["media_guid"] = ep_media_guid(eg, line)
            _witem["video_guid"] = ep_video_guid(eg, line)
            # 显式选集只继承同一集的进度；og 是整部剧的旧记录，不能回退。
            _rec = history.get(eg)
            if _rec:
                info["ts"] = _rec.get("ts", 0)
            _ensure_resume_duration(info)
            return JSONResponse({"code": 0, "msg": "", "data":
                                 clientmod.normalize_detail(info, client)})
        info = inj.episode_play_info(ep)
    else:
        info = inj.play_info(brief)
    info["guid"] = base_guid
    # TVBox/VOD：点击即播当前续播集，但保留TV模型以显示选集入口。
    info["type"] = "TV" if is_tv else "Movie"
    info["media_guid"] = ep_media_guid(eg, line)
    info["video_guid"] = ep_video_guid(eg, line)
    item = inj.detail_item(brief)
    # 按具体线路统计集数，解析线为 0 时回退全局集索引（见 _line_episode_count）
    ep_count = _line_episode_count(og, line) if is_tv else 0
    source_label = _provider_display(line.split('::', 1)[0])
    item.update({
        "guid": base_guid,
        "type": "TV" if is_tv else "Movie",
        "can_play": 1,
        "play_item_guid": base_guid,
        "parent_guid": og,
        "parent_title": brief.get("title", ""),
        "number_of_episodes": ep_count,
        "number_of_seasons": 1 if is_tv else 0,
        "local_number_of_episodes": 0,
        "local_number_of_seasons": 0,
        "overview": f"来源：{source_label}\n"
                    f"指定线路直接播放，不自动竞速。\n\n{inj._plain_text(brief.get('overview') or '')}",
    })
    info["item"] = item
    rec = history.get(base_guid)
    if rec:
        info["ts"] = rec.get("ts", 0)
    _ensure_resume_duration(info)
    # App/TV（Flutter 严格模型）起播定位读 item.watched_ts / runtime，而 Web 读
    # 外层 ts。TV 模型若只给外层 ts、item.watched_ts=0/runtime=0，移动端会从头播。
    # 这里把同一份续播点与时长同步到移动端字段，单位与 Web 保持秒/分钟一致。
    _resume_ts = int(info.get("ts") or 0)
    if _resume_ts > 0:
        item["watched_ts"] = _resume_ts
        item["ts"] = _resume_ts
        _item_dur = int(float(item.get("duration") or 0))
        if _item_dur > 0:
            item["runtime"] = max(1, int(_item_dur / 60))
    if request is not None:
        _ios_zero_timeline_play_info(info, target, request)
        # 社区新版：播放页一打开就启动当前线单飞；函数自身限制为 iOS/HLS。
        _ios_prepare_playlist(ep_media_guid(eg, line), target, request)
    return JSONResponse({"code": 0, "msg": "", "data":
                         clientmod.normalize_detail(info, client)})


@app.post("/v/api/v1/play/info")
async def play_info(request: Request):
    import json
    body = json.loads(await request.body() or b"{}")
    guid = _hg_norm_guid(_hg_rescue_guid(str(body.get("item_guid", "") or "")))
    body["item_guid"] = guid
    if hgi.owns(guid):
        return await _hg_play_info(guid, request)
    client = _client_of(request)
    # TVBox 二级线路文件夹（fnmedia-line-folder:...）：play/info 对该目录 guid
    # 官方后端不认识（透传 invalid sign → 客户端「加载失败」）。本地返回原生
    # play/info 外层结构（含嵌套 item），不能只返回 item 详情对象。
    if _parse_line_folder_guid(guid):
        _fd = _vod_folder_play_info(guid, client)
        if _fd is not None:
            return _fd
    if _parse_line_episode_guid(guid):
        fixed_ep_info = _vod_line_episode_play_info(guid, client, request)
        if fixed_ep_info is not None:
            return fixed_ep_info
    if _parse_line_item_guid(guid):
        fixed_info = _vod_play_info(guid, client, request)
        if fixed_info is not None:
            return fixed_info
    _season_parts = _parse_line_season_guid(guid)
    if _season_parts:
        # 线路季卡（含二级目录合成季）被点「播放」时按该线路续播集出原生
        # play/info；否则 guid 会透传官方后端并返回 code=-2（item 不存在），
        # Web 播放页拿不到数据直接闪退回详情。
        _og, _line, _sn = _season_parts
        _s_brief = store.get_title_by_guid(_og) or {}
        if _s_brief:
            if not _line:
                try:
                    _line = store.best_line(_og) or _line
                except Exception:
                    pass
            _idx = _vod_resume_index(_s_brief) if inj.is_tv(_s_brief) else 0
            fixed_info = _vod_play_info(
                _line_item_guid(_og, _line, _idx), client, request)
            if fixed_info is not None:
                return fixed_info
    error = await _load_t4_detail(guid, request)
    if error is not None:
        return error


    def _prewarm_from_info(info: dict):
        """仅 iOS 当前线按需预热；Web/TV 仍保持 v0.2.42 的详情页零预热。"""
        if client.kind != clientmod.IOS:
            return
        try:
            mg = str(info.get("media_guid") or "")
            target = _pick_episode(mg, request) if mg else None
            if target:
                _ios_zero_timeline_play_info(info, target, request)
                _ios_prepare_playlist(mg, target, request)
                # iOS 走 MKV relay：详情页即启动 ffmpeg remux，把转封装等待前移到
                # 用户浏览详情阶段，掩盖首次 Range 的起播延迟（单飞，不重复启动）。
                if _guess_wrapper(target)[1]:
                    asyncio.create_task(_ensure_relay_job(target, request))
        except Exception:
            _log.debug("iOS play/info relay prewarm failed", exc_info=True)

    ep = store.get_episode(guid)
    rec = history.get(guid)
    if ep:
        info = inj.episode_play_info(ep)
        if rec:
            info["ts"] = rec.get("ts", 0)
        _prewarm_from_info(info)
        _ensure_resume_duration(info)
        return JSONResponse({"code": 0, "msg": "",
                             "data": clientmod.normalize_detail(info, client)})
    brief = store.get_title_by_guid(guid)
    if brief and chart_cache.is_chart_guid(guid) \
            and not _chart_binding_matches(guid, brief):
        _drop_chart_binding(guid)
        brief = None
    if not brief and chart_cache.is_chart_guid(guid):
        # 网页端必须先拿到 play/info 才会跳转播放页。这里不能长时间等待全网搜源，
        # 否则用户会停在海报墙；先触发解析并给极短窗口，超时立即返回可播骨架，
        # 后续进入播放页后的 stream/play 接口再等待同一个单飞任务完成。
        fut = start_resolve_chart(guid)
        if fut is not None:
            try:
                await asyncio.wait_for(asyncio.shield(fut), timeout=0.12)
            except asyncio.TimeoutError:
                pass
        brief = store.get_title_by_guid(guid)
        if brief is None:
            meta = chart_cache.get_guid(guid) or {}
            cat = meta.get("cat", "tv")
            typ = "Movie" if cat == "movie" else "TV"
            _PENDING_MEDIA_CHART[media_guid(guid)] = guid
            if len(_PENDING_MEDIA_CHART) > 1000:
                for _k in list(_PENDING_MEDIA_CHART)[:500]:
                    _PENDING_MEDIA_CHART.pop(_k, None)
            info = {
                "grand_guid": "", "guid": guid, "parent_guid": "",
                "play_config": None, "ts": 0, "type": typ,
                "video_guid": video_guid(guid),
                "audio_guid": "", "subtitle_guid": "",
                "media_guid": media_guid(guid),
                "item": {
                    "guid": guid, "type": typ, "title": meta.get("title", ""),
                    "can_play": 1, "play_error": "",
                    "season_number": 0 if typ == "Movie" else 1,
                    "episode_number": 0, "parent_guid": "",
                    "posters": inj._poster(meta.get("cover", "")) if meta.get("cover") else "",
                    "backdrops": inj._poster(meta.get("cover", "")) if meta.get("cover") else "",
                    "number_of_episodes": 1, "number_of_seasons": 1 if typ == "TV" else 0,
                },
                "direct_link_audio_index": -1,
            }
            return JSONResponse({"code": 0, "msg": "",
                                 "data": clientmod.normalize_detail(info, client)})
    if not brief:
        return await forward_upstream(request)
    info = _online_play_info(guid, request)
    if info is None:
        return await forward_upstream(request)
    _prewarm_from_info(info)
    return JSONResponse({"code": 0, "msg": "",
                         "data": clientmod.normalize_detail(info, client)})


@app.post("/v/api/v1/play/setConfigByItem")
async def play_set_config_by_item(request: Request):
    """飞牛原生跳片头/片尾配置；同时接受通用 opening/middle/ending 标记。

    body 直接是配置对象（不是 {data:{...}} 包装），与官方 Web 调用一致。
    线路季 guid 先归一化为基础季身份，保证换线后仍共享同一份标记。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    guid = _normalize_history_guid(str(body.get("guid") or body.get("parent_guid") or ""))
    if not guid:
        return JSONResponse({"code": 400, "msg": "缺少 guid", "data": None},
                            status_code=400)
    import skip_marks as _sm
    try:
        _sm.set_mark(guid, body)
    except ValueError as exc:
        return JSONResponse({"code": 400, "msg": str(exc), "data": None},
                            status_code=400)
    return JSONResponse({"code": 0, "msg": "", "data": {
        "guid": guid, "play_config": _sm.play_config(guid)}})


@app.get("/v/api/ext/skip-marks")
async def ext_skip_marks_get(request: Request):
    import skip_marks as _sm
    guid = _normalize_history_guid(request.query_params.get("guid") or "")
    if not guid:
        return JSONResponse({"code": 400, "msg": "缺少 guid", "data": None},
                            status_code=400)
    return JSONResponse({"code": 0, "msg": "", "data": {
        "guid": guid, "mark": _sm.get(guid), "play_config": _sm.play_config(guid)}})


@app.delete("/v/api/ext/skip-marks")
async def ext_skip_marks_delete(request: Request):
    import skip_marks as _sm
    guid = _normalize_history_guid(request.query_params.get("guid") or "")
    if not guid:
        return JSONResponse({"code": 400, "msg": "缺少 guid", "data": None},
                            status_code=400)
    _sm.delete(guid)
    return JSONResponse({"code": 0, "msg": "", "data": True})


def _line_choices(target: dict) -> list[dict]:
    """该播放目标可切换的线路：按资源站去重（同一站直链优先于 share 页），
    当前播放线路排第一；T4 保持稳定菜单顺序，防止切线后序号漂移。"""
    raw = store.target_lines(target)
    if target.get("t4"):
        # Stable menu indices even when a session has selected another line.
        return [{**choice, "label": choice["line"]} for choice in raw]
    cur = target.get("line")
    # 当前线路置顶，其余直链在前、可解析页在后
    raw.sort(key=lambda t: (t["line"] != cur, not t["m3u8"]
                            and not re.search(r"\.mp4(\?|$)", t["url"], re.I),
                            t.get("resolve", False)))
    out, seen_provider, seen_name = [], set(), set()
    for t in raw:
        provider = t["line"].split("::", 1)[0]
        name = _provider_display(provider)
        if provider in seen_provider:
            continue
        # 极端情况下不同 provider 映射到同名，加序号区分
        if name in seen_name:
            k = 2
            while f"{name}{k}" in seen_name:
                k += 1
            name = f"{name}{k}"
        seen_provider.add(provider)
        seen_name.add(name)
        out.append({**t, "label": name})
    # 保持当前线路第一
    out.sort(key=lambda t: t["line"] != cur)
    return out


# 线路码率编码：用 9000 万段的稳定整数，避免与真实码率（通常<3000万）冲突。
# 旧方案按线路在菜单里的【位置序号】编码，每部片线路数不同→同一 bitrate 跨片映射
# 到不同线，客户端记住 bitrate 后在新片高亮/选错。改为按【线路名稳定哈希】：同一条
# 物理线路（如 baofeng::bfzym3u8）在任何片里 bitrate 恒定，跨片记忆不再错位。
_LINE_BR_BASE = 90_000_000
_LINE_BR_STEP = 10_001          # 旧位置编码步长（兼容解码用）
_LINE_BR_HASH_SPAN = 800_000    # 哈希段宽度，避开旧段且 < 9100 万


def _line_hash_code(line: str) -> int:
    """线路名 → 稳定哈希码（同线恒定，跨片一致）。"""
    return int(hashlib.md5(str(line).encode("utf-8")).hexdigest()[:8], 16) % _LINE_BR_HASH_SPAN


def _line_bitrate(line: str, lines: list[str] | None = None) -> int:
    # 按线路名稳定哈希编码：同一条物理线路在任何片里 bitrate 恒定，跨片记忆不错位。
    # lines 参数保留以兼容旧调用签名（新编码不再依赖位置）。
    try:
        return _LINE_BR_BASE + 100_020 + _line_hash_code(line)
    except Exception:
        return _LINE_BR_BASE


def _line_of_bitrate(br, lines: list[str]) -> str | None:
    try:
        b = int(br or 0)
    except (TypeError, ValueError):
        return None
    if not (_LINE_BR_BASE <= b < 91_000_000):
        return None
    # 1) 新哈希编码：按线路名匹配（跨片稳定）
    if b >= _LINE_BR_BASE + 100_020:
        h = b - (_LINE_BR_BASE + 100_020)
        for ln in lines:
            if _line_hash_code(ln) == h:
                return ln
        return None  # 该片无此线路，交由上层回落默认，绝不瞎选
    # 2) 旧位置编码兼容（老客户端/升级前记住的 bitrate）
    idx = (b - _LINE_BR_BASE) // _LINE_BR_STEP
    if 0 <= idx < len(lines):
        return lines[idx]
    return None


def _qualities(target: dict) -> list[dict]:
    """把每条播放线路表达成播放器「清晰度」菜单里的一个可选项。"""
    lines = _line_choices(target)
    # 全局追加网盘线后，只要总选项≥2 就给菜单（含“只有一条 CMS + 网盘”的情况）。
    if len(lines) < 2:
        return []
    out = []
    for t in lines:
        out.append({
            "resolution": t.get("label") or _friendly_line(t["line"]),
            "bitrate": _line_bitrate(t["line"]),
            "progressive": True,
            "is_m3u8": False,  # 置 False 才不会被菜单项置灰
        })
    return out


def _t4_selected_target(mg: str, target: dict, selection, request: Request) -> dict:
    """Use the same episode/line identity for stream, play and native Range."""
    choices = _line_choices(target)
    names = [choice["line"] for choice in choices]
    line = selection.get("line")
    index = selection.get("direct_link_quality_index")
    if not line and index is not None:
        try:
            number = int(index)
        except (TypeError, ValueError):
            raise t4.T4Error("T4 线路序号无效，请重新选择线路") from None
        if not 0 <= number < len(names):
            raise t4.T4Error("T4 线路序号已失效，请重新打开详情")
        line = names[number]
    if not line:
        line = _line_of_bitrate(selection.get("bitrate"), names)
    if not line:
        link = selection.get("playlink") or request.headers.get("Play-Link", "")
        try:
            parsed = urllib.parse.urlsplit(link)
        except ValueError:
            raise t4.T4Error("播放地址格式无效，请重新播放") from None
        # Read only our own media selector, never fetch a client-supplied URL.
        if parsed.path == f"{ONLINE_PREFIX}/{mg}/t4":
            params = urllib.parse.parse_qs(parsed.query)
            line = params.get("line", [None])[0]
            session = params.get("session", [""])[0]
            if not line and session:
                target = _get_t4_service().session_target(mg, session)
                if target is None:
                    raise t4.T4Error("播放会话已过期，请重新播放")
        elif parsed.path.startswith(f"{ONLINE_PREFIX}/"):
            raise t4.T4Error("播放地址与当前分集不一致，请重新选择分集")
        elif link:
            line = _get_t4_service().cached_line_for_url(target, link)
    if not line:
        return target
    if line not in names:
        raise t4.T4Error("T4 线路已失效或缺少该分集，请重新打开详情")
    return next(choice for choice in choices if choice["line"] == line)


@app.post("/v/api/v1/stream")
async def stream_post(request: Request):
    import json
    body = json.loads(await request.body() or b"{}")
    mg = body.get("media_guid", "")
    # [p22] 同样兼容"只带 item_guid"的取流请求
    _item_guid = str(body.get("item_guid") or body.get("guid") or "")
    if not mg and _item_guid:
        _mg_pre = _media_guid_for_item(_item_guid, request)
        if _mg_pre:
            mg = _mg_pre
            body["media_guid"] = mg
    if hgi.owns(mg):
        # POST /stream 与 /stream/list 是两个不同契约：前者要播放载荷
        # （file_stream/video_stream/play_link），后者才是 files/video_streams 列表。
        # 红果此前在 POST /stream 上误用了 list 载荷，播放器拿不到 play_link 而闪退。
        return await _hg_play_link_response(mg, body, request)
    target = _fixed_media_target(mg, request) or store.resolve_media_guid(mg)
    if not target and chart_guid_by_media(mg):
        # 网页播放器会在进入播放页前连续请求 stream；这里必须瞬时返回，不能等待搜源，
        # 否则三个请求串起来仍会把用户留在海报墙。真实匹配推迟到播放器请求 preset。
        start_resolve_chart(chart_guid_by_media(mg))
        return _instant_stream_response(mg)
    if not target:
        # [p23] 官方/本地条目：item_guid → media_guid，再按 /stream 契约重放
        _mg2 = await _media_guid_for_official_item(request, _item_guid)
        if _mg2:
            _item = await _upstream_json(request, "POST", "/v/api/v1/stream",
                                         body=dict(body, media_guid=_mg2))
            if isinstance(_item, dict):
                return JSONResponse(_item)
        return await forward_upstream(request)
    if target.get("t4"):
        started = time.monotonic()
        _log.info("T4 stream start media=%s client=%s",
                  mg, _client_of(request).label)
        menu_target = target
        choices = _line_choices(target)
        try:
            target = _t4_selected_target(mg, target, body, request)
        except t4.T4Error as exc:
            _log.warning("T4 stream failed media=%s client=%s stage=selection",
                         mg, _client_of(request).label)
            return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                                status_code=400)
        try:
            playback = await _get_t4_service().resolve(ext_client(request), target)
            await _get_t4_media().identify(ext_client(request), playback)
            if playback.wrapper == "DASH":
                raise t4.T4Error("当前飞牛适配尚未验证 DASH/双轨播放")
        except t4.T4Error as exc:
            _log.warning("T4 stream failed media=%s client=%s stage=resolve elapsed_ms=%d",
                         mg, _client_of(request).label,
                         int((time.monotonic() - started) * 1000))
            return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                                status_code=502)
        if target.get("kind") == "episode":
            sl = inj.episode_stream_list(target)
        else:
            sl = inj.stream_list(store.get_title_by_guid(target["online_guid"]))
        metadata = await _get_t4_media().metadata.for_playback(
            ext_client(request), playback,
            wait=max(0.0, T4_STREAM_READY_BUDGET - (time.monotonic() - started)))
        t4_metadata.apply(sl, playback.wrapper, metadata)
        f, v = sl["files"][0], sl["video_streams"][0]
        if not f["size"]:
            f["size"] = playback.size
        qualities = _qualities(menu_target)
        names = [choice["line"] for choice in choices]
        if len(choices) > 1:
            # These codes select sources in the official quality menu, not encoders.
            v.update(resolution_type=target.get("label") or target["line"],
                     bps=_line_bitrate(target["line"], names))
        else:
            # Native players also require a ready original-quality entry for one source.
            qualities = [{
                "resolution": v["resolution_type"] or "原画",
                "bitrate": v["bps"],
                "progressive": True,
                "is_m3u8": False,
            }]
        data = {"file_stream": f, "video_stream": v, "audio_streams": sl["audio_streams"],
                "subtitle_streams": [], "qualities": qualities, "cloud_storage_info": None}
        if playback.wrapper != "HLS":
            # trim.media 0.9.8 uses 9001 for remote raw-file/STRM delivery.
            # This is a response contract only; no STRM file or DB row is created.
            raw = [{
                **quality,
                "url": _t4_media_url(request, mg, line=choice["line"]),
            } for choice, quality in zip(choices, qualities)]
            data.update(cloud_storage_info={"cloud_storage_type": 9001},
                        direct_link_qualities=raw)
        _log.info("T4 stream media=%s client=%s wrapper=%s delivery=%s lines=%d "
                  "qualities=%d audio=%d elapsed_ms=%d",
                  mg, _client_of(request).label, playback.wrapper,
                  "server" if playback.needs_proxy else "direct", len(choices),
                  len(qualities), len(sl["audio_streams"]),
                  int((time.monotonic() - started) * 1000))
        return JSONResponse({"code": 0, "msg": "", "data": data})
    playlist_meta = await _ios_stream_playlist_meta(mg, target, request)
    if target.get("kind") == "episode":
        sl = inj.episode_stream_list(target)
    else:
        brief = store.get_title_by_guid(target["online_guid"])
        sl = inj.stream_list(brief)
    f = sl["files"][0]
    v = sl["video_streams"][0]
    if playlist_meta.get("duration"):
        v["duration"] = playlist_meta["duration"]
    # stream 回传的 media/video guid 必须与 play/info（及请求 mg）一致，否则 iOS
    # 检测到流 guid 与 play/info 不匹配就不发起 media/range 取流（一直加载不出画）。
    f["guid"] = mg
    v["media_guid"] = mg
    _eg = target.get("ep_guid")
    # 固定线路电影的 ep_guid 为空，但 play/info 同样使用 episode_guid(og, "", index)
    # 派生带线路 media/video guid。不能只对剧集识别线路 media_guid，否则电影在
    # stream 阶段退化成基础 video_guid，iOS 会因与 play/info 不匹配而停取流。
    _line_eg = _eg or episode_guid(target["online_guid"], "",
                                   int(target.get("index", 0) or 0))
    if mg == ep_media_guid(_line_eg, target["line"]):
        v["guid"] = ep_video_guid(_line_eg, target["line"])
    elif _eg:
        v["guid"] = ep_video_guid(_eg, "")
    else:
        v["guid"] = video_guid(target["online_guid"])
    if _client_of(request).kind == clientmod.IOS and _guess_wrapper(target)[1]:
        # iOS HLS(fncache) 零分片坏路径 → 渐进式 MKV relay。镜像本地契约：
        # wrapper MKV + 非零 duration/size + .mkv path；预热 remux 掩盖起播延迟。
        _b = store.get_title_by_guid(target["online_guid"]) or {}
        _apply_ios_relay_metadata(sl, _b, target, request)
        try:
            asyncio.create_task(_ensure_relay_job(target, request))
        except Exception:  # noqa: BLE001
            pass
    quals = _qualities(target)
    if quals:
        # 高亮必须与【实际播放线路 target.line】一致，不能盲目标第一条，
        # 否则 auto 竞速/冠军线与菜单首项不同时客户端会高亮错误线路。
        cur = next((q for q in quals
                    if _line_of_bitrate(q["bitrate"],
                                        [c["line"] for c in _line_choices(target)])
                    == target.get("line")), None)
        if cur is None:
            cur = next((q for q in quals
                        if q["resolution"] == (target.get("label")
                                               or _friendly_line(target["line"]))),
                       quals[0])
        v["resolution_type"] = cur["resolution"]
        v["bps"] = cur["bitrate"]
    return JSONResponse({"code": 0, "msg": "", "data": {
        "file_stream": f, "video_stream": v,
        "audio_streams": [], "subtitle_streams": [],
        "qualities": quals, "cloud_storage_info": None,
        "play_link": _stream_play_link(target, mg, request)}})


@app.api_route("/v/api/v1/media/range/{mg}", methods=["GET", "HEAD"])
async def media_range(mg: str, request: Request):
    """App（Flutter 原生播放器）不走 /play/play，而是直接 GET /media/range/<mg>。

    官方后端对我们的虚拟 mg 无本地文件记录，会返回 403（App 提示“文件权限不足”）。
    T4 直接流式交付，保留 Range 和线路选择；CMS 引导到既有代理（302）。
    非在线 mg 原样流式透传官方。
    """
    if hgi.owns(mg):
        # 红果：官方后端没有这份媒体，media/range 会回 200 JSON（Auth Failed/无记录），
        # Web 端把这串 JSON 当视频流喂给 <video> 必然解码失败，表现就是点播放/选集
        # 立刻退回详情页。这里直接 302 到接管层地址。
        _relay = hgi.relay_of(mg)
        if _relay is not None:
            # App 原生播放器走的正是这条 /media/range（不是 play/play），所以档位
            # 和「转不转」的结论必须在这里就算出来焊进 token：后缀要让播放器按
            # 正确方式解析（转码→清单 / 直连→MP4），声明和实际不能打架。
            _q = _hg_device_quality(request)
            if _q:
                _relay = hgi.relay_of(mg, _q) or _relay
            _tc = _hg_want_transcode(request, _relay)
            _link = hgi.media_path(_relay.guid, _relay.quality,
                                   _hg_delivery(request), transcode=_tc)
            if _link:
                return RedirectResponse(_link, status_code=302)
    target = _fixed_media_target(mg, request) or store.resolve_media_guid(mg)
    chart_g = "" if target else chart_guid_by_media(mg)
    if not target and chart_g:
        # 无论匹配中、快源未命中还是已确认无源，都【绝不返回 503】（会弹“播放出错”）：
        # 一律 302 到占位 preset，由其后台绑定/轮询自愈；已过 dead 冷却则顺带重试。
        _dead = _CHART_FAIL_LEVEL.get(chart_g) == "dead"
        if not _dead or _chart_cooldown_left(chart_g) <= 0:
            start_resolve_chart(chart_g)
        # iOS 1.13 不跟随 master variant：准备中的榜单片也直接交给 main 的
        # phwait 占位媒体清单，由既有短分片轮询等待绑定完成。
        params = {"index": "0"}
        if _client_of(request).kind == clientmod.IOS:
            params.update({"from": "mr", "phwait": "1"})
        return RedirectResponse(
            f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{urllib.parse.urlencode(params)}",
            status_code=302)
    if not target:
        # 本地真实媒体字节（Flutter 原生播放器 Range 请求）：必须流式透传，
        # 不能整包缓冲几 GB 的影片，否则打满内存/swap 拖死整机。
        return await forward_upstream_streaming(request)
    if target.get("t4"):
        return await t4_range(mg, request)
    # 同样【不在此同步解析】（会卡 App 起播、像点了没反应）：先瞬时 302 到对应代理，
    # 由 preset/main、direct 内部在播放加载阶段解析，并有双向 302 兜底。
    _wrapper, is_hls = _guess_wrapper(target)
    # auto=1：这是“播放器自动起播”（非用户手动切线），main 见到它即按冠军线/竞速
    # 选本片实测最快的源秒播，四端（Web/iOS/Android/TV）行为统一；URL 仍带默认线
    # 名是为了在无更快预测时回落到它。用户从线路菜单手切的请求不带 auto=1，
    # 严格尊重所选线。
    params = {"line": target["line"], "index": target["index"]}
    if not target.get("_fixed_line"):
        params["auto"] = "1"
    q = urllib.parse.urlencode(params)
    if is_hls:
        # 普通库片：后台按片名补齐全网同名 CMS 线路（非阻塞），让线路菜单和热门库
        # 一样完整、名称规范；本次仍用记录内既有线路秒播。
        try:
            _og = target.get("online_guid")
            if _og and not chart_cache.is_chart_guid(_og):
                start_fill_lines(_og)
        except Exception:
            pass
        # 与 play/play 一致：后台立刻【并发预热全部普通 CMS 线路】。App 经 302 到
        # preset 后会串行预取每条变体的 main，这里从 stream（App 最早必经）就并发
        # 建热所有廉价 m3u8 清单，等它串行拉到时逐条命中，避免慢线(2.5~6s/条)串行
        # 累计成“加载半天”。网盘/加固等贵线不预热。
        try:
            _tgts = [t for t in store.target_lines(target)[:_PREWARM_MAX]
                     if not t.get("xsrc")
                     and not any(t.get(k) for k in ("catvod", "drpy", "guard"))
                     and (t.get("m3u8") or
                          re.search(r"\.m3u8(\?|$)", str(t.get("url") or ""), re.I))]
            if _tgts:
                _warm_preset_lines(mg, _tgts, request)
            else:
                _warm_playlist(mg, target, request)
        except Exception:
            pass
        # iOS 1.13 的 HLS(fncache) 是零分片坏路径（issue#98 官方已知）；真机唯一
        # 验证可播的是渐进式文件，故 iOS+HLS 302 到 /relay（ffmpeg remux MKV，
        # 文件式 Range 可 seek）。Web/TV 仍 preset master 选线菜单。
        if _client_of(request).kind == clientmod.IOS:
            # 必须与 play/info、play/play、relay 使用同一套剧集身份解析。
            # 直接用 store 的标题级记录会在换集/媒体重定向后丢失当前集续播点，
            # 额外启动一路从 0 秒下载的 ffmpeg，与正确的 resume 任务争抢带宽。
            resume_target = _pick_episode(mg, request) or target
            resume_target = dict(
                resume_target,
                _relay_start=_ios_resume_seconds(resume_target, request))
            resume, generation = _ios_relay_url_identity(resume_target, request)
            # start与generation共同固定fncache资源；重建后旧偏移不能进入新MKV。
            params["start"] = resume
            params["g"] = generation
            q = urllib.parse.urlencode(params)
            # media_range是fncache携带App会话令牌的请求；在此绑定会话→(mg,代际)，
            # 使退出时play/record能凭同一令牌取回权威续播坐标（relay字节请求不带令牌）。
            _bind_ios_relay_session(mg, generation, request)
            return RedirectResponse(f"{ONLINE_PREFIX}/{mg}/relay?{q}",
                                    status_code=302)
        return RedirectResponse(f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{q}",
                                status_code=302)
    return RedirectResponse(f"{ONLINE_PREFIX}/{mg}/direct?{q}", status_code=302)


_RELAY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "relay")
_RELAY_JOBS: dict = {}
# 失败的 resume key → full key。映射在进程生命周期内固定；即使 full 文件因空闲
# 被清理，后续同URL也只能重建full，绝不能重新spawn suffix导致字节资源切换。
_RELAY_RESUME_FALLBACK: dict[str, str] = {}
# requested start对应的较早覆盖任务：进程生命周期内固定，防止旧URL换资源。
_RELAY_REUSE_ALIAS: dict[str, tuple[str, int]] = {}
# 尚无job时由play_link预留代际，创建job时消费；重建必须换新URL使fncache废弃旧偏移。
_RELAY_RESERVED_GENERATION: dict[str, str] = {}
# 同一relay URL已公布的HTTP总字节数只可增加，不能因完成或TTL重建而缩小。
_RELAY_PUBLISHED_TOTAL: dict[str, int] = {}
_RELAY_LOCK = asyncio.Lock()
_RELAY_MAX_JOBS = 3  # 软上限：优先淘汰已完成任务，不能因此杀掉仍在生成的 ffmpeg。
_RELAY_HARD_MAX_JOBS = 6
_RELAY_TTL = 120.0
# 已完成文件没有进程开销，保留更长的暂停/续播窗口；运行中的 ffmpeg 不按此 TTL 删除。
_RELAY_FILE_TTL = 30 * 60.0
_RELAY_RANGE_MAX = 4 * 1024 * 1024  # 单次同步读取上限，避免开放区间吃光内存。
_RELAY_INDEX_SPACE = 1024 * 1024
_RELAY_INDEX_SCAN_MAX = 8 * 1024 * 1024


def _ios_resume_seconds(target: dict, request: Request = None) -> int:
    """解析当前集的有效续播点；显式 start=0 必须能覆盖旧历史。"""
    explicit = request.query_params.get("start") if request is not None else None
    ts = 0.0
    rec = None
    try:
        if explicit is not None:
            ts = float(explicit)
        else:
            og = str(target.get("online_guid") or "")
            index = int(target.get("index") or 0)
            eg = str(target.get("ep_guid") or "")
            rec = history.get(eg) if eg else None
            if not rec and og:
                # query 覆盖 line/index 时 target 可能没有 ep_guid；集 guid 本身不绑线，
                # 可由 og/index 确定性恢复，绝不能借用其它集的进度。
                rec = history.get(episode_guid(og, "", index))
            if not rec and og and target.get("kind") == "title":
                rec = history.get(og)
            if not rec and og:
                latest = history.latest_episode_record(og)
                snap = (latest or {}).get("snapshot") or {}
                if latest and snap.get("_ep_index") == index:
                    rec = latest
            ts = float((rec or {}).get("ts") or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(ts) or ts <= 0:
        return 0
    # 只读现有清单/历史时长，不为续播额外联网；仅真正越过片尾才从头处理。
    try:
        duration = _relay_duration_fallback(target)
        if duration <= 0:
            # 冷缓存没有EXTINF时，历史已上报片长仍是防止-ss越过片尾的重要上限。
            duration = int(float((rec or {}).get("duration") or 0))
        # 冷缓存预热与热清单响应必须得到同一个续播点。只要 ts 尚未越过
        # 片尾，即使已到 95% 之后也不能把预热 start 突然改回 0，否则真正
        # 的 relay 请求会重新从全片开头下载。整数时长允许 ts 等于其上限。
        if duration > 0 and ts > duration:
            return 0
        if explicit is not None and duration > 0:
            ts = min(ts, float(duration))
    except Exception:  # noqa: BLE001
        pass
    return max(0, int(ts))


def _relay_key(target: dict) -> str:
    start = int(target.get("_relay_start") or 0)
    raw = (f"{target.get('online_guid')}|{target.get('line')}|"
           f"{target.get('index')}|resume:{start}")
    return hashlib.md5(raw.encode()).hexdigest()


def _relay_publish_total(j: dict) -> None:
    """固定URL的字节总长估值；TTL重建只能沿用或向上修正。"""
    key = j.get("key")
    if not key:
        return
    known = _RELAY_PUBLISHED_TOTAL.get(key, 0)
    if known > 0:
        j["published_total"] = known
        j["size_est"] = known
        return
    total = int(j.get("published_total") or j.get("size_est") or 0)
    j["published_total"] = total
    if total > 0:
        _RELAY_PUBLISHED_TOTAL[key] = total


def _relay_kill(j: dict):
    p = j.get("proc")
    if p is not None and p.returncode is None:
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass


def _relay_drop(key: str):
    j = _RELAY_JOBS.pop(key, None)
    if not j:
        return
    # cancel不会终止已交给to_thread的索引写。与线程共用index_lock，等待
    # 在途写结束后再删文件；随后旧线程即使醒来，也会因job已出表而拒绝写入。
    lock = j.get("index_lock") or threading.Lock()
    with lock:
        _relay_kill(j)
        task = j.get("index_task")
        if task is not None and not task.done():
            task.cancel()
        try:
            os.remove(j["path"])
        except OSError:
            pass


def _relay_cleanup():
    now = time.time()
    for k, j in list(_RELAY_JOBS.items()):
        # 没有HTTP请求不代表客户端已经不需要文件：fncache可能暂停取流后继续从
        # 大偏移读取。运行中的ffmpeg一旦杀掉，同一路径只能重新生成并造成长等待；
        # 让它完成，随后仅按更长的已完成文件保留期回收磁盘。
        if j.get("active", 0) > 0 or j["proc"].returncode is None:
            continue
        if now - j["ts"] <= _RELAY_FILE_TTL:
            continue
        _relay_drop(k)


def _relay_only_shared_probe(j: dict) -> bool:
    """仅交付过两种资源共同的EBML魔数时，才可同URL透明切到full。"""
    return j.get("delivered", 0) <= j.get("compatible_delivered", 0)


def _relay_reuse(key: str):
    """在 _RELAY_LOCK 内复用健康任务；失败任务立即删除以便重建。"""
    j = _RELAY_JOBS.get(key)
    if j is None:
        return None
    rc = j["proc"].returncode
    if rc is None or (rc == 0 and time.time() - j["ts"] < _RELAY_FILE_TTL):
        j["ts"] = time.time()
        _relay_publish_total(j)
        return j
    _relay_drop(key)
    return None


def _relay_input_args(target: dict) -> list[str]:
    """ffmpeg/ffprobe 共用输入 UA/鉴权头。

    普通 CMS 延续真机验证过的“不额外带 Referer”策略；需解析/专有源显式声明的
    Referer 则是播放契约的一部分，必须与 Cookie/Authorization 一起传到分片和密钥。
    """
    raw = target.get("headers") or {}
    headers = {str(k).lower(): str(v) for k, v in raw.items()}
    ua = headers.get("user-agent") or "Mozilla/5.0"
    args = ["-user_agent", ua.replace("\r", " ").replace("\n", " ")]
    full = bool(target.get("_relay_full_headers") or target.get("xsrc")
                or any(target.get(k) for k in ("catvod", "drpy", "guard", "spider_src")))
    names = ["cookie", "origin", "authorization"] + (["referer"] if full else [])
    labels = {"cookie": "Cookie", "origin": "Origin",
              "authorization": "Authorization", "referer": "Referer"}
    lines = []
    for name in names:
        value = headers.get(name, "")
        if value:
            value = value.replace("\r", " ").replace("\n", " ")
            lines.append(f"{labels[name]}: {value}\r\n")
    if lines:
        args += ["-headers", "".join(lines)]
    return args


def _ebml_next(buf: bytes, offset: int, limit: int):
    """读取一个 EBML 元素边界；未知大小只允许由调用方限定在已知父元素内。"""
    start = offset
    if offset >= limit:
        return None
    first = buf[offset]
    mask, id_len = 0x80, 1
    while id_len <= 4 and not (first & mask):
        mask >>= 1
        id_len += 1
    if id_len > 4 or offset + id_len >= limit:
        return None
    element_id = int.from_bytes(buf[offset:offset + id_len], "big")
    offset += id_len
    first = buf[offset]
    mask, size_len = 0x80, 1
    while size_len <= 8 and not (first & mask):
        mask >>= 1
        size_len += 1
    if size_len > 8 or offset + size_len > limit:
        return None
    size = first & (mask - 1)
    for value in buf[offset + 1:offset + size_len]:
        size = (size << 8) | value
    data_start = offset + size_len
    end = limit if size == (1 << (7 * size_len)) - 1 else data_start + size
    if end > limit:
        return None
    return element_id, start, data_start, end


def _ebml_file_next(src, offset: int, limit: int):
    """只读文件中的EBML头，声明长度可大于当前文件，不读媒体payload。"""
    start = offset
    if offset >= limit:
        return None
    src.seek(offset)
    head = src.read(12)
    if len(head) < 2:
        return None
    first = head[0]
    mask, id_len = 0x80, 1
    while id_len <= 4 and not (first & mask):
        mask >>= 1
        id_len += 1
    if id_len > 4 or id_len >= len(head):
        return None
    element_id = int.from_bytes(head[:id_len], "big")
    pos = id_len
    first = head[pos]
    mask, size_len = 0x80, 1
    while size_len <= 8 and not (first & mask):
        mask >>= 1
        size_len += 1
    if size_len > 8 or pos + size_len > len(head):
        return None
    size = first & (mask - 1)
    for value in head[pos + 1:pos + size_len]:
        size = (size << 8) | value
    data_start = start + pos + size_len
    unknown = size == (1 << (7 * size_len)) - 1
    end = limit if unknown else data_start + size
    return element_id, start, data_start, end, not unknown


def _ebml_encode_uint(value: int) -> bytes:
    value = int(value)
    if value < 0:
        raise ValueError("EBML uint cannot be negative")
    return value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")


def _ebml_encode_size(size: int, width: int = 0) -> bytes:
    """EBML VINT size；全1保留给unknown size，不能用作普通元素长度。"""
    for n in range(max(1, int(width)), 9):
        if size < (1 << (7 * n)) - 1:
            return (size | (1 << (7 * n))).to_bytes(n, "big")
    raise ValueError("EBML size is too large")


def _ebml_encode_element(element_id: int, payload: bytes,
                         size_width: int = 0) -> bytes:
    return (_ebml_encode_uint(element_id)
            + _ebml_encode_size(len(payload), size_width) + payload)


def _mkv_index_header(buf: bytes, file_size: int) -> dict | None:
    """定位预留Void、首个Cluster、视频轨及TimecodeScale。"""
    ebml = _ebml_next(buf, 0, min(len(buf), file_size))
    if not ebml or ebml[0] != 0x1A45DFA3:
        return None
    seg = _ebml_next(buf, ebml[3], file_size)
    if not seg or seg[0] != 0x18538067:
        return None
    segment_data = seg[2]
    pos = segment_data
    reserve = None
    first_cluster = None
    video_track = 1
    scale = 1_000_000
    while pos < len(buf):
        item = _ebml_next(buf, pos, len(buf))
        if not item:
            break
        eid, start, data_start, end = item
        if eid == 0x1F43B675:
            first_cluster = start
            break
        if eid == 0xEC and end - start >= 4096 and reserve is None:
            reserve = (start, end)
        elif eid == 0x1549A966:  # Info
            child = data_start
            while child < end:
                part = _ebml_next(buf, child, end)
                if not part:
                    break
                cid, _cs, ds, ce = part
                if cid == 0x2AD7B1:
                    scale = int.from_bytes(buf[ds:ce], "big") or scale
                child = ce
        elif eid == 0x1654AE6B:  # Tracks
            child = data_start
            while child < end:
                entry = _ebml_next(buf, child, end)
                if not entry:
                    break
                eid2, _es, ds2, ee = entry
                if eid2 == 0xAE:
                    number, track_type = 0, 0
                    field = ds2
                    while field < ee:
                        part = _ebml_next(buf, field, ee)
                        if not part:
                            break
                        fid, _fs, ds3, fe = part
                        if fid == 0xD7:
                            number = int.from_bytes(buf[ds3:fe], "big")
                        elif fid == 0x83:
                            track_type = int.from_bytes(buf[ds3:fe], "big")
                        field = fe
                    if track_type == 1 and number:
                        video_track = number
                child = ee
        pos = end
    if reserve is None:
        return None
    return {"segment_data": segment_data, "index_start": reserve[0],
            "index_end": reserve[1], "first_cluster": first_cluster or reserve[1],
            "track": video_track, "scale": scale}


def _mkv_index_payload(segment_data: int, index_start: int, capacity: int,
                       cues: list[tuple[int, int]], track: int) -> bytes:
    """生成预留区前缀；剩余Void只写头，payload可保留旧字节。"""
    cue_points = []
    for cue_time, cluster_pos in cues:
        tracks = (_ebml_encode_element(0xF7, _ebml_encode_uint(track))
                  + _ebml_encode_element(0xF1, _ebml_encode_uint(cluster_pos)))
        cue_points.append(_ebml_encode_element(
            0xBB, _ebml_encode_element(0xB3, _ebml_encode_uint(cue_time))
            + _ebml_encode_element(0xB7, tracks)))
    cues_payload = b"".join(cue_points)

    def build(seek_width: int) -> tuple[bytes, bytes]:
        # SeekPosition的值长度会影响SeekHead自身长度，迭代到稳定。
        cues_pos = index_start + 32 - segment_data
        seek_head = b""
        for _ in range(4):
            seek = (_ebml_encode_element(0x53AB, b"\x1c\x53\xbb\x6b")
                    + _ebml_encode_element(0x53AC, _ebml_encode_uint(cues_pos)))
            seek_head = _ebml_encode_element(
                0x114D9B74, _ebml_encode_element(0x4DBB, seek), seek_width)
            actual = index_start + len(seek_head) - segment_data
            if actual == cues_pos:
                break
            cues_pos = actual
        return seek_head, _ebml_encode_element(0x1C53BB6B, cues_payload)

    # SeekHead优先用2字节size，给“只剩1字节无法构成Void”的情况留1字节余量。
    for width in (2, 1):
        seek_head, cues_el = build(width)
        remaining = capacity - len(seek_head) - len(cues_el)
        if remaining < 0 or remaining == 1:
            continue
        void_header = b""
        if remaining:
            for n in range(1, 9):
                void_size = remaining - 1 - n
                if void_size < 0:
                    continue
                try:
                    size = _ebml_encode_size(void_size, n)
                except ValueError:
                    continue
                if len(size) == n:
                    void_header = _ebml_encode_uint(0xEC) + size
                    break
            if not void_header:
                continue
        return seek_head + cues_el + void_header
    raise ValueError("MKV cue index exceeds reserved space")


def _wait_process_stopped(pid: int, timeout: float = 0.1) -> bool:
    """等待SIGSTOP真正生效；只有stopped状态才保证没有进行中的文件write。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat", "rb") as src:
                stat = src.read()
            state = stat[stat.rfind(b")") + 2:stat.rfind(b")") + 3]
            if state in (b"T", b"t"):
                return True
            if state in (b"Z", b"X", b"x"):
                return False
        except OSError:
            return False
        time.sleep(0.001)
    return False


def _mkv_write_active_index(j: dict, payload: bytes) -> bool:
    """等待producer真实停止后校验并写活动索引，闭合跨进程check-write竞态。"""
    proc = j["proc"]
    pid = getattr(proc, "pid", None)
    if proc.returncode is not None or not pid:
        return False
    try:
        stop_sig = getattr(signal, "SIGSTOP", None)
        if stop_sig is None:
            return False  # 非 POSIX 平台无 SIGSTOP：无法确认 producer 已停，放弃写索引
        os.kill(pid, stop_sig)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    try:
        if not _wait_process_stopped(pid) or proc.returncode is not None:
            return False
        with open(j["path"], "r+b", buffering=0) as out:
            out.seek(int(j["index_start"]))
            previous = j.get("index_written")
            if previous:
                # 只能在上次自己写入的前缀上更新；若ffmpeg已写最终Cues立即放弃。
                if out.read(len(previous)) != previous:
                    return False
            elif out.read(1) != b"\xec":
                return False
            out.seek(int(j["index_start"]))
            if out.write(payload) != len(payload):
                raise OSError("short MKV index write")
        j["index_written"] = payload
        return True
    finally:
        cont_sig = getattr(signal, "SIGCONT", None)
        if cont_sig is not None:
            try:
                os.kill(pid, cont_sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass


def _mkv_read_final_index(j: dict) -> bool:
    """完成后只读取ffmpeg最终Cues和实际媒体覆盖，绝不写文件。"""
    try:
        size = os.path.getsize(j["path"])
        with open(j["path"], "rb") as src:
            head = src.read(min(size, 2 * 1024 * 1024))
        layout = _mkv_index_header(head, size)
        if not layout:
            return False
        j.update(layout)
        segment_data = int(layout["segment_data"])
        first_cluster = int(layout["first_cluster"])
        track = int(layout.get("track") or 1)
        cues = []
        pos = segment_data
        while pos < first_cluster:
            item = _ebml_next(head, pos, first_cluster)
            if not item:
                break
            eid, _start, data_start, end = item
            if eid != 0x1C53BB6B:
                pos = end
                continue
            child = data_start
            while child < end:
                point = _ebml_next(head, child, end)
                if not point:
                    break
                pid, _ps, pds, pe = point
                if pid == 0xBB:
                    field = pds
                    cue_time = None
                    cue_pos = None
                    while field < pe:
                        part = _ebml_next(head, field, pe)
                        if not part:
                            break
                        fid, _fs, fds, fe = part
                        if fid == 0xB3:
                            cue_time = int.from_bytes(head[fds:fe], "big")
                        elif fid == 0xB7:
                            tp = fds
                            cue_track = None
                            while tp < fe:
                                tf = _ebml_next(head, tp, fe)
                                if not tf:
                                    break
                                tid, _ts, tds, te = tf
                                if tid == 0xF7:
                                    cue_track = int.from_bytes(head[tds:te], "big")
                                elif tid == 0xF1:
                                    cue_pos = int.from_bytes(head[tds:te], "big")
                                tp = te
                            if cue_track not in (None, track):
                                cue_pos = None
                        field = fe
                    if cue_time is not None and cue_pos is not None:
                        cues.append((cue_time, cue_pos))
                child = pe
            pos = end
        if cues:
            j["cues"] = sorted(set(cues))
            scale = int(layout.get("scale") or 1_000_000)
            relative_end = max(t for t, _p in cues) * scale / 1_000_000_000
            j["media_end"] = (relative_end + _relay_timeline_start(j)
                              if j.get("zero_based") else relative_end)
        j["index_finalized"] = True
        return bool(j.get("cues"))
    except (OSError, ValueError, OverflowError, IndexError):
        return False


def _mkv_simpleblock_keyframe(src, data_start: int, end: int, track: int) -> bool:
    """SimpleBlock的track number + flags；仅视频关键帧允许进入Cues。"""
    src.seek(data_start)
    raw = src.read(min(16, end - data_start))
    if len(raw) < 4:
        return False
    first = raw[0]
    mask, length = 0x80, 1
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or len(raw) < length + 3:
        return False
    number = first & (mask - 1)
    for value in raw[1:length]:
        number = (number << 8) | value
    return number == track and bool(raw[length + 2] & 0x80)


def _mkv_update_active_index_locked(j: dict) -> bool:
    """调用方已持index_lock；逐个头扫描，cluster payload再大也不进内存。"""
    try:
        size = os.path.getsize(j["path"])
        with open(j["path"], "rb") as src:
            if not j.get("index_scan"):
                head = src.read(min(size, 2 * 1024 * 1024))
                layout = _mkv_index_header(head, size)
                if not layout:
                    return False
                j.update(layout)
                j["index_scan"] = layout["first_cluster"]
            scan = int(j["index_scan"])
            cues = []
            pos = scan
            while pos < size:
                item = _ebml_file_next(src, pos, size)
                if not item:
                    break
                eid, start, data_start, end, known_size = item
                # known-size且end==size的最后一个Cluster已完整落盘，可以立即索引；
                # unknown-size末尾或声明长度超过当前文件才需要等待更多字节。
                if end > size or (end == size and not known_size):
                    break
                if eid == 0x1F43B675:
                    child = data_start
                    cue_time = None
                    keyframe = False
                    while child < end:
                        part = _ebml_file_next(src, child, end)
                        if not part:
                            break
                        cid, _cs, ds, ce, _known = part
                        if cid == 0xE7:
                            src.seek(ds)
                            raw = src.read(ce - ds)
                            if len(raw) != ce - ds:
                                break
                            cue_time = int.from_bytes(raw, "big")
                        elif cid == 0xA3:
                            keyframe = _mkv_simpleblock_keyframe(
                                src, ds, ce, int(j.get("track") or 1))
                        if cue_time is not None and keyframe:
                            break
                        child = ce
                    if cue_time is not None and keyframe:
                        cues.append((cue_time, start - int(j["segment_data"])))
                pos = end
        if not cues:
            # 没有关键帧的Cluster可以安全跳过；有待写Cues时则必须先写成功。
            j["index_scan"] = pos
            return False
        merged = list(j.get("cues") or []) + cues
        payload = _mkv_index_payload(
            int(j["segment_data"]), int(j["index_start"]),
            int(j["index_end"]) - int(j["index_start"]),
            merged, int(j.get("track") or 1))
        if not _mkv_write_active_index(j, payload):
            # SIGSTOP超时、ffmpeg收尾等瞬时失败不得提交扫描游标；
            # 下次从旧位置重扫，避免已发现Cues永久丢失。
            return False
        j["index_scan"] = pos
        j["cues"] = merged
        scale = int(j.get("scale") or 1_000_000)
        relative_end = max(t for t, _p in cues) * scale / 1_000_000_000
        media_end = (relative_end + _relay_timeline_start(j)
                     if j.get("zero_based") else relative_end)
        j["media_end"] = max(float(j.get("media_end") or 0), media_end)
        return True
    except (OSError, ValueError, OverflowError, IndexError):
        return False


def _mkv_update_index(j: dict) -> bool:
    """活动中安全写索引；ffmpeg完成后只采用其最终Cues。"""
    lock = j.setdefault("index_lock", threading.Lock())
    with lock:
        key = j.get("key")
        if j.get("index_task") is not None and key and _RELAY_JOBS.get(key) is not j:
            # drop已淘汰此job：取消to_thread的await并不会终止已运行线程，
            # 绝不能让旧worker打开并写入同路径的新job文件。
            return False
        proc = j["proc"]
        if proc.returncode not in (None, 0) or j.get("index_full"):
            return bool(j.get("cues"))
        if j.get("index_finalized"):
            return bool(j.get("cues"))
        if proc.returncode == 0:
            return _mkv_read_final_index(j)
        result = _mkv_update_active_index_locked(j)
        if proc.returncode == 0:
            return _mkv_read_final_index(j)
        return result


def _mkv_has_media_cluster(path: str) -> bool:
    """完成的 MKV 必须有 Segment→Cluster；非空 EBML/Tracks 头不等于有媒体。

    只逐个读取 EBML 头并跳过 payload，不能用固定前缀判断：1MiB 的
    reserve_index_space 会把首个 Cluster 推到边界后，已知 Segment 总长
    也可能远大于当前可读前缀。
    """
    try:
        with open(path, "rb") as src:
            limit = os.fstat(src.fileno()).st_size
            offset = 0
            while offset < limit:
                element = _ebml_file_next(src, offset, limit)
                if element is None:
                    return False
                eid, _start, data_start, end, _known = element
                if eid == 0x18538067:
                    offset = data_start
                    break
                offset = end
            else:
                return False
            while offset < limit:
                element = _ebml_file_next(src, offset, limit)
                if element is None:
                    return False
                eid, _start, _data_start, end, _known = element
                if eid == 0x1F43B675:
                    return True
                offset = end
    except (OSError, ValueError, TypeError):
        pass
    return False


def _mkv_segment_layout(path: str, actual: int) -> tuple | None:
    """返回Segment的size字段位置；只读EBML头，不加载媒体payload。"""
    try:
        with open(path, "rb") as src:
            offset = 0
            while offset < actual:
                element = _ebml_file_next(src, offset, actual)
                if element is None:
                    return None
                eid, start, data_start, end, known = element
                if eid == 0x18538067:
                    src.seek(start)
                    head = src.read(max(1, data_start - start))
                    if not head:
                        return None
                    id_width, mask = 1, 0x80
                    while id_width < 4 and not head[0] & mask:
                        id_width += 1
                        mask >>= 1
                    size_offset = start + id_width
                    width = data_start - size_offset
                    if width < 1 or width > 8:
                        return None
                    return start, data_start, end, known, size_offset, width
                if end <= offset:
                    return None
                offset = end
    except (OSError, ValueError, TypeError):
        return None
    return None


def _relay_finalize_file_size(j: dict) -> bool:
    """用合法MKV Void兑现已公布总长，并同步known-size Segment边界。"""
    if j["proc"].returncode != 0:
        return False
    lock = j.setdefault("index_lock", threading.Lock())
    with lock:
        key = j.get("key")
        if (key and j.get("index_task") is not None
                and _RELAY_JOBS.get(key) is not j):
            return False  # 旧to_thread不得给同路径的新任务补尾
        try:
            path = j["path"]
            actual = os.path.getsize(path)
            total = max(actual, int(j.get("published_total")
                                    or j.get("size_est") or 0))
            if total - actual == 1:
                # 最短EBML元素是2字节；唯一无法精确填充的gap向上修正1字节。
                total = actual + 2
            j["published_total"] = total
            j["size_est"] = total
            if key:
                _RELAY_PUBLISHED_TOTAL[key] = max(
                    total, _RELAY_PUBLISHED_TOTAL.get(key, 0))
            if j.get("size_finalized") and actual == total:
                return True
            if not _mkv_has_media_cluster(path):
                return False
            gap = total - actual
            segment = _mkv_segment_layout(path, actual) if gap > 0 else None
            encoded_segment_size = None
            if gap > 0:
                if segment is None:
                    return False
                _start, data_start, end, known, size_offset, width = segment
                if known:
                    if end != actual:
                        return False  # 不猜测非生产布局，避免把Void放到Segment之外。
                    encoded_segment_size = _ebml_encode_size(total - data_start, width)
                    if encoded_segment_size is None or len(encoded_segment_size) != width:
                        return False  # 新长度若需更宽VINT，绝不能覆盖首个payload字节。
            if gap > 0:
                with open(path, "r+b", buffering=0) as out:
                    out.seek(actual)
                    void_width = gap - 1 if gap < 9 else 8
                    payload = gap - 1 - void_width
                    out.write(b"\xec" + _ebml_encode_size(payload, void_width))
                    if payload > 0:
                        # Void内容由空洞提供，读取仍全为零；不为估值误差实写数百MB。
                        out.seek(payload - 1, 1)
                        out.write(b"\0")
                    if encoded_segment_size is not None:
                        out.seek(size_offset)
                        out.write(encoded_segment_size)
                _log.info("iOS relay final size file=%s bytes=%s total=%s padding=%s",
                          os.path.basename(path), actual, total, gap)
            j["size_finalized"] = True
            return True
        except (OSError, ValueError, TypeError, OverflowError):
            return False


def _mkv_write_duration(path: str, seconds: float) -> bool:
    """在 ffmpeg 预留的 Info/Void 中原位写入 Duration，绝不改变文件长度。

    ffmpeg 通常只在 remux 完成时把 11 字节 Void 改为 Duration。只接受严格的
    Segment→Info 结构、8 字节 double 和恰好等长的 Void；任何不兼容都安全跳过。
    """
    try:
        seconds = float(seconds)
        if not math.isfinite(seconds) or seconds <= 0:
            return False
        with open(path, "rb") as src:
            buf = src.read(1024 * 1024)
        limit = len(buf)
        offset, segment = 0, None
        while offset < limit:
            element = _ebml_next(buf, offset, limit)
            if element is None:
                return False
            eid, _start, data_start, end = element
            if eid == 0x18538067:  # Segment
                segment = (data_start, end)
                break
            offset = end
        if segment is None:
            return False
        offset, segment_end = segment
        info = None
        while offset < segment_end:
            element = _ebml_next(buf, offset, segment_end)
            if element is None:
                return False
            eid, _start, data_start, end = element
            if eid == 0x1549A966:  # Info
                info = (data_start, end)
                break
            if eid == 0x1F43B675:  # Cluster：Info 已不会再出现
                return False
            offset = end
        if info is None:
            return False
        offset, info_end = info
        scale, duration_element, void_element = 1_000_000, None, None
        while offset < info_end:
            element = _ebml_next(buf, offset, info_end)
            if element is None:
                return False
            eid, start, data_start, end = element
            if eid == 0x2AD7B1 and 0 < end - data_start <= 8:  # TimecodeScale
                scale = int.from_bytes(buf[data_start:end], "big")
            elif eid == 0x4489 and end - data_start == 8:  # Duration
                duration_element = element
            elif eid == 0xEC and end - start == 11:  # ffmpeg 的 Duration 占位 Void
                void_element = element
            offset = end
        if scale <= 0:
            return False
        ticks = seconds * 1_000_000_000 / scale
        if not math.isfinite(ticks) or ticks <= 0:
            return False
        payload = struct.pack(">d", ticks)
        if duration_element is not None:
            _eid, _start, data_start, end = duration_element
            current = struct.unpack(">d", buf[data_start:end])[0]
            if math.isfinite(current) and current > 0:
                return True
            write_at, old, new = data_start, buf[data_start:end], payload
        elif void_element is not None:
            _eid, start, _data_start, end = void_element
            write_at, old = start, buf[start:end]
            new = b"\x44\x89\x88" + payload
        else:
            return False
        with open(path, "r+b", buffering=0) as out:
            out.seek(write_at)
            if out.read(len(old)) != old:
                return False
            out.seek(write_at)
            return out.write(new) == len(new)
    except (OSError, OverflowError, ValueError, struct.error):
        return False


def _relay_write_duration(j: dict):
    if (j.get("duration_header") or j["proc"].returncode is not None
            or float(j.get("duration") or 0) <= 0):
        return
    if j.get("zero_based") and not j.get("origin_resolved"):
        # 真实关键帧原点未确定前绝不提交请求点Duration，避免worker先写1353、
        # probe晚到1417.6后旧值无法改写的竞态（STALE_DURATION）。
        return
    start = _relay_timeline_start(j)
    timeline_duration = max(0.0, float(j["duration"]) - start)
    if timeline_duration > 0 and _mkv_write_duration(j["path"], timeline_duration):
        j["duration_header"] = True


async def _relay_refresh_index(j: dict, force: bool = False):
    """限频在后台线程更新活动索引，避免Range读路径同步扫描大文件。"""
    if j["proc"].returncode not in (None, 0) or j.get("index_finalized"):
        return
    now = time.monotonic()
    if not force and now - float(j.get("index_refresh") or 0) < 1.0:
        return
    j["index_refresh"] = now
    await asyncio.to_thread(_mkv_update_index, j)


async def _relay_index_worker(j: dict):
    """由媒体生产任务持续更新索引，绝不依赖客户端继续发Range请求。

    客户端在EOF等待或取消请求后，ffmpeg仍会继续产出；若只由HTTP路径刷新，
    Cues会永久停在最后一次请求的位置，播放器便一直等不到可seek的新索引。
    """
    try:
        while True:
            try:
                if os.path.getsize(j["path"]) >= 4096:
                    _relay_write_duration(j)
            except OSError:
                pass
            if j["proc"].returncode == 0:
                await asyncio.to_thread(_relay_finalize_file_size, j)
            await _relay_refresh_index(j)
            if j["proc"].returncode is not None:
                # 正常完成时只读采用ffmpeg最终Cues；失败则立即退出，绝不补写。
                await _relay_refresh_index(j, force=True)
                return
            await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        _log.exception("iOS relay index worker failed file=%s",
                       os.path.basename(j.get("path", "")))


async def _ensure_relay_job(target: dict, request: Request = None) -> dict:
    """单飞启动/复用 ffmpeg remux；续播从对应源时间开始但保留绝对时间戳。"""
    resume = int(target.get("_relay_start") or 0)
    if (not target.get("_relay_start") and request is not None
            and _client_of(request).kind == clientmod.IOS):
        resume = _ios_resume_seconds(target, request)
    target = dict(target, _relay_start=resume)
    key = _relay_key(target)
    requested_key = key
    full_key = _RELAY_RESUME_FALLBACK.get(requested_key)
    if full_key:
        # 映射不随文件TTL失效：full被清理后也只能在同URL下重建full。
        resume = 0
        target = dict(target, _relay_start=0)
        key = full_key
    else:
        alias = _RELAY_REUSE_ALIAS.get(requested_key)
        if alias:
            key, resume = alias
            target = dict(target, _relay_start=resume)
            alias_full = _RELAY_RESUME_FALLBACK.get(key)
            if alias_full:
                resume = 0
                target = dict(target, _relay_start=0)
                key = alias_full

    def reuse_covering():
        if resume <= 0:
            return None
        covering = _relay_covering_job(target, resume)
        if covering is not None:
            _RELAY_REUSE_ALIAS[requested_key] = (
                covering["key"], int(covering.get("start") or 0))
        return covering

    def fallback_to_full(failed_key: str):
        nonlocal target, key, resume
        _relay_drop(failed_key)
        resume = 0
        target = dict(target, _relay_start=0)
        key = _relay_key(target)
        _RELAY_RESUME_FALLBACK[failed_key] = key

    needs_resolve = any(target.get(k) for k in
                        ("resolve", "redirect", "xsrc", "catvod", "drpy", "guard", "spider_src"))
    if request is not None and needs_resolve:
        # 每个 Range 都会经过这里：健康任务直接复用，不能重复解析分享页/专有源。
        async with _RELAY_LOCK:
            failed = _RELAY_JOBS.get(key)
            if resume and failed and failed["proc"].returncode not in (None, 0):
                if not _relay_only_shared_probe(failed):
                    # 客户端已按suffix偏移取过不兼容字节，同URL绝不能换成full。
                    return failed
                fallback_to_full(key)
            _relay_cleanup()
            j = _relay_reuse(key)
            if j is not None:
                return j
            covering = reuse_covering()
            if covering is not None:
                return covering
        # 只在真正需要解析的后台任务里联网；普通 CMS 直链没有额外起播探测。
        target = dict(target, _relay_full_headers=True)
        target = await _resolve_if_needed(target, request) or target
        target = dict(target, _relay_start=resume)
    if not target.get("url"):
        raise ValueError("relay 未解析出媒体地址")
    # stream/list、stream、play/play 会连续预热同一目标；锁内二次检查，避免多个
    # 调用都在登记任务前 await spawn，进而重复启动 ffmpeg 写同一路径。
    async with _RELAY_LOCK:
        failed = _RELAY_JOBS.get(key)
        if resume and failed and failed["proc"].returncode not in (None, 0):
            if not _relay_only_shared_probe(failed):
                # 已交付不兼容suffix后只允许读同一文件或报可重试错误。
                return failed
            fallback_to_full(key)
        _relay_cleanup()
        j = _relay_reuse(key)
        if j is not None:
            return j
        covering = reuse_covering()
        if covering is not None:
            return covering
        while len(_RELAY_JOBS) >= _RELAY_MAX_JOBS:
            # 软上限只淘汰已完成且空闲的文件；达到硬上限前允许正在生成的任务
            # 暂时超额，避免第四个请求把前三路ffmpeg杀掉后迫使客户端重新下载。
            completed = [k for k, old in _RELAY_JOBS.items()
                         if old.get("active", 0) <= 0
                         and old["proc"].returncode is not None]
            if completed:
                ok = min(completed, key=lambda k: _RELAY_JOBS[k]["ts"])
            elif len(_RELAY_JOBS) < _RELAY_HARD_MAX_JOBS:
                break
            else:
                ok = min(_RELAY_JOBS, key=lambda k: _RELAY_JOBS[k]["ts"])
            _relay_drop(ok)
        os.makedirs(_RELAY_DIR, exist_ok=True)
        path = os.path.join(_RELAY_DIR, key + ".mkv")
        # 重启后内存job为空，但同key旧文件可能仍在磁盘。若等ffmpeg自己
        # 打开并截断，首个Range会先读到旧大小/旧Cues，随后字节又变成新资源。
        # 在单飞锁内先解除目录项：旧fd继续读旧inode，新请求只能等待新文件。
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            _log.error("iOS relay stale file unlink failed path=%s error=%r", path, exc)
            raise
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-probesize", "2000000", "-analyzeduration", "2000000"]
        # 官方本地播放契约：MKV + application/octet-stream + File-Size + 数字Content-Range，
        # iOS 可直接播 MKV（本地库实证），无需 MP4/faststart。remux 为 matroska。
        # -y 覆盖服务重启后留下的同 key 文件，避免 ffmpeg 等待交互而直接退出。
        cmd += _relay_input_args(target)
        if resume:
            # HLS 输入 seek 直接跳到对应分片，避免从 0 顺序下载整部片。
            cmd += ["-ss", str(resume)]
        cmd += ["-i", target["url"], "-c", "copy"]
        if resume:
            # fncache续播需要零基时间轴：输入仍跳到全片resume，输出从0开始。
            cmd += ["-avoid_negative_ts", "make_zero"]
        cmd += ["-reserve_index_space", str(_RELAY_INDEX_SPACE),
                "-cluster_time_limit", "1000", "-cluster_size_limit", "262144",
                "-flush_packets", "1", "-f", "matroska", path]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        cached_duration = _relay_duration_fallback(target)
        remaining = max(0, cached_duration - resume)
        generation = _RELAY_RESERVED_GENERATION.pop(key, None) or os.urandom(8).hex()
        j = {"proc": proc, "path": path, "ts": time.time(), "key": key,
             "generation": generation,
             "base_key": _relay_key(dict(target, _relay_start=0)),
             "start": resume, "requested_start": int(target.get("_relay_start") or 0),
             "zero_based": bool(resume), "timeline_start": float(resume),
             "origin_resolved": not bool(resume),
             "duration": cached_duration,
             "duration_source": "playlist" if cached_duration else "",
             "size_est": int(remaining * 4_000_000 / 8),
             "duration_header": False, "active": 0, "delivered": 0,
             "compatible_delivered": 0, "has_media": None,
             "media_end": float(resume), "cues": [], "index_scan": 0,
             "index_refresh": 0.0, "index_full": False,
             "index_lock": threading.Lock()}
        _RELAY_JOBS[key] = j
        j["index_task"] = asyncio.create_task(_relay_index_worker(j))
        if resume:
            _log.info("iOS resume relay start=%ss path=%s", resume, os.path.basename(path))
        try:
            asyncio.create_task(_relay_probe_meta(j, target))
        except Exception:  # noqa: BLE001
            pass
        _relay_publish_total(j)
        return j


def _relay_duration_fallback(target: dict) -> int:
    """从已缓存清单的 EXTINF 求和得时长（无网络、快），ffprobe 不可靠时的兜底。"""
    try:
        hit = _PLAYLIST_CACHE.get(_playlist_cache_key(target))
        body = hit[1] if hit else None
        if body and isinstance(body, str):
            return int(sum(float(x) for x in
                           re.findall(r"#EXTINF:([\d.]+)", body)))
    except Exception:  # noqa: BLE001
        pass
    return 0


async def _relay_probe_meta(j: dict, target: dict):
    """探测真实时长；HLS 清单的 format.bit_rate 不是媒体码率，绝不用于估算。"""
    p = None
    try:
        probe_args = ["ffprobe", "-v", "error", *_relay_input_args(target)]
        requested = int(j.get("start") or 0)
        if j.get("zero_based") and requested > 0:
            # 输入-ss会退到请求点前的关键帧。用同一demuxer读取实际首包，
            # 建立零基MKV→全片的真实坐标原点，避免进度/索引整体漂移。
            probe_args += ["-select_streams", "v:0", "-read_intervals",
                           f"{requested}%+#1",
                           "-show_entries", "format=duration:packet=pts_time,flags"]
        else:
            probe_args += ["-show_entries", "format=duration,bit_rate"]
        probe_args += ["-of", "json", "-i", target["url"]]
        p = await asyncio.create_subprocess_exec(
            *probe_args, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), 15)
        payload = json.loads(out) or {}
        d = payload.get("format", {})
        dur = float(d.get("duration") or 0)
        if j.get("zero_based") and requested > 0:
            packets = payload.get("packets") or []
            if packets:
                actual = float(packets[0].get("pts_time") or 0)
                if math.isfinite(actual) and actual >= 0:
                    if abs(actual - _relay_timeline_start(j)) > 0.001:
                        # 允许下一次worker用真实remaining覆盖先前请求点的Duration。
                        j["duration_header"] = False
                    j["timeline_start"] = actual
        if dur > 0:
            duration = int(round(dur))
            j["duration"] = duration
            j["duration_source"] = "ffprobe"
            j["size_est"] = int(max(0.0, duration - _relay_timeline_start(j))
                                * 4_000_000 / 8)
    except Exception:  # noqa: BLE001
        pass
    finally:
        # wait_for 超时只取消 communicate，不会自动结束 ffprobe；必须主动 kill。
        if p is not None and p.returncode is None:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
    if not j.get("duration"):
        fb = _relay_duration_fallback(target)
        if fb > 0:
            j["duration"] = fb
            j["duration_source"] = "playlist"
            j["size_est"] = int(max(0.0, fb - _relay_timeline_start(j))
                                * 4_000_000 / 8)
    # probe无论成功/超时/失败都已给出当前最优原点；此后原点不再变化，
    # 允许worker提交Duration。失败时退回请求点原点，与旧兜底行为一致。
    j["origin_resolved"] = True


async def _relay_wait_size(j: dict, n: int, timeout: float,
                           wait_index: bool = False) -> int:
    loop = asyncio.get_event_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if j["proc"].returncode == 0 and not j.get("size_finalized"):
            await asyncio.to_thread(_relay_finalize_file_size, j)
        try:
            sz = os.path.getsize(j["path"])
        except OSError:
            sz = 0
        if sz >= 4096:
            task = j.get("index_task")
            if task is None or task.done():
                # 仅兼容测试/异常退出的worker；正常生产job由后台worker推进。
                _relay_write_duration(j)
                await _relay_refresh_index(j)
        # 首个正式 Range 若抢在第一条Cue之前返回，AVPlayer会把资源缓存成
        # “无索引文件”，之后即使活动文件补了Cues也不会再发起有效定位。
        index_pending = (wait_index and j["proc"].returncode is None
                         and not j.get("cues"))
        if (sz >= n and not index_pending) or j["proc"].returncode is not None:
            return sz
        await asyncio.sleep(0.15)
    try:
        return os.path.getsize(j["path"])
    except OSError:
        return 0


def _relay_has_media(j: dict) -> bool:
    """只缓存已完成任务的Cluster检测；增长中的文件不能提前判定为无媒体。"""
    if j["proc"].returncode is None:
        return True
    if j.get("has_media") is None:
        j["has_media"] = _mkv_has_media_cluster(j["path"])
    return bool(j["has_media"])


async def _relay_wait_done(j: dict, timeout: float) -> bool:
    loop = asyncio.get_event_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if j["proc"].returncode is not None:
            return True
        await asyncio.sleep(0.3)
    return j["proc"].returncode is not None


@app.get(f"{ONLINE_PREFIX}/{{mg}}/relay")
async def ios_relay(mg: str, request: Request):
    """iOS 1.13 fncache：文件式可 seek relay。ffmpeg remux HLS→临时 MKV，以
    Content-Length/Range 服务，支持进度/续播/拖动；预热掩盖起播延迟。仅 iOS。"""
    # 与 main/preset 共用选线：play/play 写入 URL 的显式 line 必须覆盖默认线，
    # 固定线路 guid 仍由 _pick_episode 优先解析，不在这里重新竞速。
    target = _pick_episode(mg, request)
    if not target or not target.get("url"):
        return Response("线路未就绪", status_code=404,
                        headers={"Cache-Control": "no-store"})
    try:
        j = await _ensure_relay_job(target, request)
    except Exception as exc:  # noqa: BLE001
        _log.warning("ios relay spawn failed: %r", exc)
        return Response("relay 不可用", status_code=502)
    j.setdefault("key", _relay_key(dict(target or {},
                                       _relay_start=int(j.get("start") or 0))))
    j["mg"] = str(mg)  # 服务端权威归属：会话坐标解析不得跨媒体串用代际。
    _relay_publish_total(j)
    path = j["path"]

    def _stale_job() -> bool:
        key = j.get("key")
        return bool(key and j.get("index_task") is not None
                    and _RELAY_JOBS.get(key) is not j)

    def _stale_response():
        return Response("媒体任务已更新，请重试", status_code=503,
                        headers={"Cache-Control": "no-store", "Retry-After": "1"})

    if _stale_job():
        return _stale_response()

    def _redirect_to_job(job: dict):
        _bind_ios_relay_play_context(mg, job, request)
        query = urllib.parse.urlencode({
            "line": target.get("line", ""), "index": target.get("index", 0),
            "start": int(job.get("start") or 0),
            "g": str(job.get("generation") or ""),
        })
        return RedirectResponse(
            url=f"{ONLINE_PREFIX}/{mg}/relay?{query}", status_code=302,
            headers={"Cache-Control": "no-store", "Connection": "close"},
        )

    job_generation = str(j.get("generation") or "")
    requested_generation = request.query_params.get("g") or ""
    if job_generation and requested_generation != job_generation:
        # 只有明确的full/覆盖复用别名可换URL；同key旧代际仍必须410。
        requested_key = _relay_key(dict(
            target, _relay_start=_ios_resume_seconds(target, request)))
        fallback_key = _RELAY_RESUME_FALLBACK.get(requested_key)
        covering = _RELAY_REUSE_ALIAS.get(requested_key)
        if fallback_key == j.get("key") or (
                covering and covering[0] == j.get("key")):
            return _redirect_to_job(j)
        # 旧fncache的高Range不得落到重建后的新资源；新播放链接会携带新代际。
        _log.info("iOS relay stale generation file=%s", os.path.basename(path))
        return Response("媒体资源已更新，请重新进入播放", status_code=410,
                        headers={"Cache-Control": "no-store"})
    if j["proc"].returncode == 0:
        # 不能让fncache继续等待估值中永远不存在的字节；补齐后再处理Range/416。
        await asyncio.to_thread(_relay_finalize_file_size, j)
        if _stale_job():
            return _stale_response()
    _bind_ios_relay_play_context(mg, j, request)
    H = {"Accept-Ranges": "bytes", "Cache-Control": "no-store",
         "Access-Control-Allow-Origin": "*"}
    rng = request.headers.get("range")
    if rng:
        # 访问日志只记录请求完成状态；这里保留拖动/停顿发生前的最后一个真实
        # 字节位置，才能区分客户端未发新请求与服务端尚未生成目标数据。
        try:
            _range_size = os.path.getsize(path)
        except OSError:
            _range_size = 0
        _log.info(
            "iOS relay Range begin file=%s request=%s size=%s cues=%s media_end=%.3f",
            os.path.basename(path), rng, _range_size, len(j.get("cues") or []),
            float(j.get("media_end") or 0))
    # 总字节数只能向上修正；完成或TTL重建都不能让同一URL的已公布总长缩小。
    if j.get("start") and rng and not j.get("range_trace"):
        j["range_trace"] = True
        _log.info("iOS resume Range start=%ss request=%s file=%s",
                  j["start"], rng, os.path.basename(path))

    def _total(sz: int, minimum: int = 0) -> int:
        key = j["key"]
        published = int(j.get("published_total")
                        or _RELAY_PUBLISHED_TOTAL.get(key, 0) or 0)
        candidate = published or int(j.get("size_est") or 0)
        # 实际文件超过估值时必须上调；估值高于最终文件时则保持首次承诺的总长。
        candidate = max(candidate, sz)
        if j["proc"].returncode is None:
            candidate = max(candidate, minimum)
        if candidate > published:
            j["published_total"] = candidate
            j["size_est"] = candidate
            _RELAY_PUBLISHED_TOTAL[key] = max(
                candidate, _RELAY_PUBLISHED_TOTAL.get(key, 0))
        return candidate

    def _hdr(total: int):
        return {**H, "File-Size": str(total)}

    async def _retry_full_without_media():
        """空/header-only suffix在未交付不兼容字节时，固定回退到full资源。"""
        if (not j.get("start") or not _relay_only_shared_probe(j)
                or request.scope.get("_relay_full_retried")):
            return None
        request.scope["_relay_full_retried"] = True
        failed_key = j.get("key") or _relay_key(
            dict(target, _relay_start=int(j["start"])))
        full_key = _relay_key(dict(target, _relay_start=0))
        async with _RELAY_LOCK:
            if _RELAY_JOBS.get(failed_key) is j:
                _relay_drop(failed_key)
            _RELAY_RESUME_FALLBACK[failed_key] = full_key
        full = await _ensure_relay_job(target, request)
        return _redirect_to_job(full)

    if rng:
        suffix = re.fullmatch(r"bytes=-(\d+)", rng.strip())
        if suffix:
            count = int(suffix.group(1))
            try:
                current = os.path.getsize(path)
            except OSError:
                current = 0
            if count <= 0 or (j["proc"].returncode is not None and current == 0):
                return Response(b"", status_code=416,
                                headers={**H, "Content-Range": f"bytes */{_total(current)}"})
            if j["proc"].returncode is None:
                # 增长中文件没有固定尾部，不能伪装成200全量响应。
                return Response("媒体尚未完成，暂不能读取尾部", status_code=503,
                                headers={"Cache-Control": "no-store", "Retry-After": "1"})
            rng = f"bytes={max(0, current - count)}-{current - 1}"
        m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng.strip())
        if m:
            s = int(m.group(1))
            e = int(m.group(2)) if m.group(2) else None
            if e is not None and e < s:
                try:
                    cur = os.path.getsize(path)
                except OSError:
                    cur = 0
                return Response(b"", status_code=416,
                                headers={**H, "Content-Range": f"bytes */{_total(cur)}"})
            probe = (s == 0 and (e is None or e <= 1))
            sz = await _relay_wait_size(
                j, s + 1, 10 if probe else 60,
                wait_index=(s == 0 and not probe))
            if _stale_job():
                return _stale_response()
            rc = j["proc"].returncode
            if s == 0 and not probe and j.get("cues") and not j.get("initial_index_logged"):
                j["initial_index_logged"] = True
                _log.info("iOS relay initial index ready file=%s cues=%s size=%s",
                          os.path.basename(path), len(j["cues"]), sz)
            if rc == 0 and j.get("start") and not _relay_has_media(j):
                retry = await _retry_full_without_media()
                if retry is not None:
                    return retry
                # 已交付过不兼容suffix字节时保持资源一致，明确告知从头重开。
                total = _total(sz)
                return Response("续播位置没有媒体数据，请从头播放", status_code=416,
                                media_type="application/octet-stream",
                                headers={**_hdr(total), "Content-Range": f"bytes */{total}"})
            if sz <= s:
                if rc is not None:
                    if rc != 0:
                        return Response("relay 转封装失败", status_code=502,
                                        headers={"Cache-Control": "no-store"})
                    total = _total(sz)
                    return Response(b"", status_code=416, media_type="application/octet-stream",
                                    headers={**_hdr(total), "Content-Range": f"bytes */{total}"})
                if probe:
                    # 下载尚未产出时只给首探测返回 EBML 魔数，保持 iOS 不起播即 416
                    # 的兼容行为；其它 Range 必须继续等待或以可重试错误结束。
                    n = (e + 1) if e is not None else 2
                    total = _total(sz, n)
                    return Response(b"\x1a\x45\xdf\xa3"[:n], status_code=206,
                                    media_type="application/octet-stream",
                                    headers={**_hdr(total),
                                             "Content-Range": f"bytes 0-{n-1}/{total}"})
                _log.info(
                    "iOS relay Range not ready file=%s request=%s size=%s rc=%s "
                    "cues=%s media_end=%.3f", os.path.basename(path), rng, sz, rc,
                    len(j.get("cues") or []), float(j.get("media_end") or 0))
                return Response("媒体尚未生成到请求位置", status_code=503,
                                headers={"Cache-Control": "no-store", "Retry-After": "1"})
            requested_end = e if e is not None else sz - 1
            end = min(requested_end, sz - 1, s + _RELAY_RANGE_MAX - 1)
            with open(path, "rb") as f:
                f.seek(s)
                data = f.read(end - s + 1)
            if len(data) != end - s + 1:
                return Response("媒体读取竞态，请重试", status_code=503,
                                headers={"Cache-Control": "no-store", "Retry-After": "1"})
            # 读取期间文件仍可能增长；以实际返回区间的末端为总长的最低合法值。
            if not data:
                return Response("媒体读取竞态，请重试", status_code=503,
                                headers={"Cache-Control": "no-store", "Retry-After": "1"})
            actual_end = s + len(data) - 1
            total = _total(sz, actual_end + 1)
            j["delivered"] = j.get("delivered", 0) + len(data)
            if s == 0 and len(data) <= 4 and data == b"\x1a\x45\xdf\xa3"[:len(data)]:
                # 两种MKV共享的EBML魔数不算不兼容suffix负载。
                j["compatible_delivered"] = j.get("compatible_delivered", 0) + len(data)
            return Response(data, status_code=206,
                            media_type="application/octet-stream",
                            headers={**_hdr(total),
                                     "Content-Range": f"bytes {s}-{actual_end}/{total}"})

    if j["proc"].returncode == 0 and j.get("start") and not _relay_has_media(j):
        retry = await _retry_full_without_media()
        if retry is not None:
            return retry
        if _stale_job():
            return _stale_response()
        total = _total(os.path.getsize(path))
        return Response("续播位置没有媒体数据，请从头播放", status_code=416,
                        media_type="application/octet-stream",
                        headers={**_hdr(total), "Content-Range": f"bytes */{total}"})

    # full响应必须在返回前绑定原inode；首次迭代才open会把同路径新job误发给旧客户端。
    try:
        stream_file = open(path, "rb")
    except OSError:
        return Response("relay 文件暂不可用", status_code=503,
                        headers={**H, "Retry-After": "1"})
    if _stale_job():
        stream_file.close()
        return _stale_response()
    j["active"] = j.get("active", 0) + 1
    stream_state = {"finished": False}

    def _finish_stream():
        if stream_state["finished"]:
            return
        stream_state["finished"] = True
        stream_file.close()
        j["active"] = max(0, j.get("active", 1) - 1)
        j["ts"] = time.time()

    async def pump():
        try:
            with stream_file as f:
                while True:
                    chunk = f.read(65536)
                    if chunk:
                        # 连续响应也是活动引用，不能只靠创建时间判断 TTL。
                        j["ts"] = time.time()
                        j["delivered"] = j.get("delivered", 0) + len(chunk)
                        task = j.get("index_task")
                        if task is None or task.done():
                            await _relay_refresh_index(j)
                        yield chunk
                        continue
                    if j["proc"].returncode is not None:
                        if j["proc"].returncode == 0:
                            # 完成可能发生在两次read之间；先定稿，再读新补出的Void。
                            finalized = await asyncio.to_thread(_relay_finalize_file_size, j)
                            # 旧流可能已出表、path已删除或换成新job；只能检查当前fd，
                            # 绝不能把同路径新inode的大小与旧fd偏移混合。
                            try:
                                fd_size = os.fstat(f.fileno()).st_size
                            except OSError:
                                break
                            if fd_size > f.tell():
                                continue
                            if not finalized:
                                break  # 被淘汰的旧流安全收尾，不能操作新job的路径。
                        break
                    await asyncio.sleep(0.2)
        finally:
            _finish_stream()

    try:
        current_size = os.fstat(stream_file.fileno()).st_size
    except OSError:
        current_size = 0
    from starlette.background import BackgroundTask
    return StreamingResponse(pump(), media_type="application/octet-stream",
                             headers={**H, "File-Size": str(_total(current_size))},
                             background=BackgroundTask(_finish_stream))


def _guess_wrapper(target: dict) -> tuple[str, bool]:
    """不发起任何网络请求，预判该线路该用 HLS 还是 MP4 包装。
    返回 (wrapper, is_hls)。预判可能失误：main/direct 入口在真正解析后会做
    双向 302 兜底，所以这里宁可默认 HLS（绝大多数资源是 m3u8）。"""
    url = (target.get("url") or "")
    path = url.split("?", 1)[0].lower()
    # 裸 mp4 直链（非跳转/解析页）才直接判 MP4
    if not target.get("redirect") and not target.get("resolve") \
            and re.search(r"\.mp4$", path):
        return "MP4", False
    # 跳转页 / 分享解析页 / 普通直链默认 HLS；解析后若实为 mp4，main 会 302 到 direct
    return "HLS", True


def _absolute_media_url(request: Request, path: str) -> str:
    """按当前请求或可信反代头生成新 iOS Alamofire 可解析的绝对地址。"""
    if str(path or "").startswith(("http://", "https://")):
        return path  # 已是绝对地址，别套第二层
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    if not host:
        return path
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    proto = proto.split(",", 1)[0].strip().lower()
    if proto not in ("http", "https"):
        proto = request.url.scheme or "http"
    return f"{proto}://{host}{path}"


def _stream_play_link(target: dict, mg: str, request: Request = None) -> str:
    """新版飞牛 App（1.13+）起播读 stream/play-info 的 play_link，不再调 media/range。
    iOS HLS 给 /relay（渐进式 MKV）、Web/TV HLS 给 preset.m3u8、直连文件给 /direct；
    固定线路不带 auto（不竞速）。iOS 与官方 play/play 一样返回相对路径复用当前会话。"""
    params = {"line": target.get("line", ""), "index": int(target.get("index", 0) or 0)}
    if not target.get("_fixed_line"):
        params["auto"] = "1"
    _w, is_hls = _guess_wrapper(target)
    _ios = request is not None and _client_of(request).kind == clientmod.IOS
    if is_hls and _ios:
        resume_target = dict(
            target, _relay_start=_ios_resume_seconds(target, request))
        resume, generation = _ios_relay_url_identity(resume_target, request)
        params["start"] = resume  # start=0同样是不可变资源身份的一部分。
        params["g"] = generation
        # 1.13+可能纯走play-info/stream取play_link而不经media_range；在此同样绑定
        # 会话令牌，保证退出时play/record能取回续播坐标（覆盖审查观察A）。
        _bind_ios_relay_session(mg, generation, request)
    q = urllib.parse.urlencode(params)
    if is_hls and _ios:
        # iOS 1.13 的 HLS(fncache) 是零分片坏路径（issue#98 官方已知；resolver 能播
        # 实为 MP4）。真机唯一验证可播的是渐进式文件，故 iOS HLS 走 /relay MKV。
        ep = "relay?"
    elif is_hls:
        ep = "preset.m3u8?"
    else:
        ep = "direct?"
    path = f"{ONLINE_PREFIX}/{mg}/" + ep + q
    # iOS relay 与官方 play/play 一致返回相对路径，复用 App 当前服务器会话；
    # 绝对 http://nas.local 地址曾在 fncache 取流前报 HTTP Error。
    if request is not None and not (is_hls and _ios):
        return _absolute_media_url(request, path)
    return path


@app.post("/v/api/v1/play/play")
async def play_play(request: Request):
    import json
    body = json.loads(await request.body() or b"{}")
    mg = _hg_rescue_guid(body.get("media_guid", ""))
    if mg:
        body["media_guid"] = mg
    # [p22] 选集页中间的播放按钮只带 item_guid：先反推出 media_guid 再走原逻辑
    _item_guid = _hg_rescue_guid(str(body.get("item_guid") or body.get("guid") or ""))
    if _item_guid:
        body["item_guid"] = _item_guid
    if not mg and _item_guid:
        _mg_pre = _media_guid_for_item(_item_guid, request)
        if _mg_pre:
            mg = _mg_pre
            body["media_guid"] = mg
    if hgi.owns(mg):
        return await _hg_play_link_response(mg, body, request)
    base_target = _fixed_media_target(mg, request) or store.resolve_media_guid(mg)
    if not base_target and chart_guid_by_media(mg):
        # 未绑定榜单片：play/play 也立即返回占位 HLS，播放器先进入加载页；
        # preset/main 请求时再等待后台匹配，避免 play/info+stream+play 串行等待。
        start_resolve_chart(chart_guid_by_media(mg))
        return _instant_play_response(mg, body.get("video_guid", ""))
    if not base_target:
        # [p23] 官方/本地条目：item_guid → media_guid 反查后再转发官方
        _mg3 = await _media_guid_for_official_item(request, _item_guid)
        if _mg3:
            _r = await _upstream_json(request, "POST", "/v/api/v1/play/play",
                                      body=dict(body, media_guid=_mg3))
            if isinstance(_r, dict):
                _log.info("play/play replayed with media_guid=%s (item_guid=%s)",
                          _mg3, _item_guid)
                return JSONResponse(_r)
        _log.info("play/play unresolved: media_guid=%r video_guid=%r item_guid=%r "
                  "-> forward upstream",
                  body.get("media_guid"), body.get("video_guid"),
                  body.get("item_guid"))
        return await forward_upstream(request)
    if base_target.get("t4"):
        try:
            target = _t4_selected_target(mg, base_target, body, request)
        except t4.T4Error as exc:
            return JSONResponse({"code": -1, "msg": str(exc), "data": None},
                                status_code=400)
        return await _t4_play_response(mg, target, body, request)
    # 播放器「清晰度/线路」菜单切换时会带我们编码的 bitrate，据此选线路
    choices = _line_choices(base_target)
    chosen_line = None
    if base_target.get("_fixed_line"):
        chosen_line = base_target.get("line")
    elif len(choices) > 1:
        chosen_line = _line_of_bitrate(body.get("bitrate"), [t["line"] for t in choices])
    if chosen_line and chosen_line != base_target.get("line"):
        if base_target.get("kind") == "episode" and base_target.get("ep_guid"):
            target = store.get_episode_target(base_target["ep_guid"], chosen_line) or base_target
        else:
            target = store.resolve_episode(
                base_target["online_guid"], chosen_line,
                int(base_target.get("index", 0) or 0))
            if target:
                target = dict(target, online_guid=base_target["online_guid"],
                              ep_guid="", kind="title")
            else:
                target = base_target
    else:
        target = base_target
    # 起播体验：此处【不再同步解析】播放页/302/专有解码（慢源要 1~3 秒，会把用户
    # 卡在海报墙像“点了没反应”）。先瞬时返回播放地址让播放器立刻进入加载页转圈，
    # 真正的解析延迟到播放器内部取 main.m3u8 / direct 时再做（那里本就有加载指示）。
    wrapper, is_hls = _guess_wrapper(target)
    use_ios_relay = is_hls and _client_of(request).kind == clientmod.IOS
    # 固定线路卡等价于用户手动选线：不带 auto=1，禁止被自动选优覆盖。
    params = {"line": target["line"], "index": target["index"]}
    if not target.get("_fixed_line"):
        params["auto"] = "1"
    q = urllib.parse.urlencode(params)
    if is_hls:
        if use_ios_relay:
            # iOS HLS(fncache) 零分片坏路径 → 渐进式 MKV relay（真机唯一可播）。
            resume_target = dict(
                target, _relay_start=_ios_resume_seconds(target, request))
            resume, generation = _ios_relay_url_identity(resume_target, request)
            params["start"] = resume
            params["g"] = generation
            q = urllib.parse.urlencode(params)
            play_link = f"{ONLINE_PREFIX}/{mg}/relay?{q}"
            # play_play body/头携带App会话令牌；与media_range互为兜底绑定会话上下文。
            _bind_ios_relay_session(mg, generation, request,
                                    session=str(body.get("play_link") or ""))
            # 预热：提前 remux 首段掩盖起播延迟（有界后台任务，TTL 自动清理）。
            try:
                asyncio.create_task(_ensure_relay_job(target, request))
            except Exception:  # noqa: BLE001
                pass
        else:
            play_link = f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{q}"
        # 后台立刻预热全部普通线路（含解析 + 播放列表），播放器取 main 时大概率已就绪
        try:
            _tgts = [t for t in store.target_lines(target)[:_PREWARM_MAX]
                     if not t.get("xsrc")
                     and not any(t.get(k) for k in ("catvod", "drpy", "guard"))
                     and (t.get("m3u8") or
                          re.search(r"\.m3u8(\?|$)", str(t.get("url") or ""), re.I))]
            if _tgts:
                _warm_preset_lines(mg, _tgts, request)
            else:
                _warm_playlist(mg, target, request)
        except Exception:
            pass
    else:
        play_link = f"{ONLINE_PREFIX}/{mg}/direct?{q}"
    # 官方 iOS play/play 返回相对路径；真机使用绝对 http://nas.local 地址时曾在
    # fncache 发起 media/range 之前报 HTTP Error。相对路径复用 App 当前服务器会话。
    return JSONResponse({"code": 0, "msg": "", "data": {
        "audio_guid": "", "audio_index": -1, "hls_time": 6,
        "is_subtitle_external": 0, "media_guid": mg,
        "play_link": play_link, "subtitle_guid": "", "subtitle_index": -1,
        "subtitle_link": "", "video_guid": body.get("video_guid", vg_for(mg)),
        "video_index": 0, "wrapper": "MKV" if use_ios_relay else wrapper,
        "non_fatal_errno": None, "video_encoder": "",
        "not_supported_resolution": "", "supported_highest_resolution": ""}})


def _direct_to_placeholder(mg: str, request: Request) -> RedirectResponse:
    """直链(mp4)取流失败：302 回占位 master，播放器不弹错、线路菜单可手动切换。
    带 ph=1，preset 见此标记直接回占位（不再给同一条坏线，避免重定向环）。"""
    didx = int(request.query_params.get("index", 0) or 0)
    return RedirectResponse(
        f"{ONLINE_PREFIX}/{mg}/preset.m3u8?index={didx}&ph=1", status_code=302,
        headers={"Cache-Control": "no-store", "X-fnmedia-Placeholder": "1"})


@app.api_route(f"{ONLINE_PREFIX}/{{mg}}/direct", methods=["GET", "HEAD"])
async def direct_proxy(mg: str, request: Request):
    """mp4 等非 HLS 直链代理：同源、带 Range 支持（播放器 seek）。"""
    failed_g = await _await_pending_chart(mg)
    target = store.resolve_media_guid(mg)
    if not target:
        # 未绑定/无源：302 到占位 master（HLS），保持播放器存活、菜单可切，不报硬错误
        didx = int(request.query_params.get("index", 0) or 0)
        return RedirectResponse(
            f"{ONLINE_PREFIX}/{mg}/preset.m3u8?index={didx}", status_code=302,
            headers={"Cache-Control": "no-store", "X-fnmedia-Placeholder": "1"})
    # direct 的 query 会显式带线路（HLS 预判为 MP4 时回跳而来）；必须解析该线路，
    # 不能沿用默认线路，否则可能拿到另一资源站的 HLS 而再次弹回，形成重定向环。
    qline = request.query_params.get("line")
    if qline and qline != target.get("line"):
        if target.get("kind") == "episode" and target.get("ep_guid"):
            switched = store.get_episode_target(target["ep_guid"], qline)
        else:
            switched = store.resolve_episode(
                target["online_guid"], qline, int(target.get("index", 0) or 0))
        if switched:
            target = switched
    # 线路健康探测 + 自动换线（直链等非 HLS 线路）
    request.state._play_mg = mg
    if _autofail_on():
        target = await _ensure_playable(target, request)
    else:
        await _resolve_if_needed(target, request)
    src_url = target["url"]
    if re.search(r"\.m3u8(\?|$)", src_url, re.I):
        # 源是 HLS 却走到直链（MP4 预判失误）：带线路/集序重定向到 preset
        q = urllib.parse.urlencode({"line": target["line"],
                                    "index": target.get("index", 0),
                                    "auto": "1"})
        return RedirectResponse(f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{q}",
                                status_code=302)
    # 网盘原画直出 mp4：src 是本服务根相对地址，经回环自调用（注入网盘 Cookie）
    src_url = _self_url(src_url)
    fwd = dict(target.get("headers") or {})
    if request.headers.get("range"):
        fwd["Range"] = request.headers["range"]
    try:
        _cli = _self_or(ext_client(request), request, src_url)
        req = _cli.build_request("GET", src_url, headers=fwd)
        r = await _cli.send(req, stream=True)
    except Exception as exc:
        # 直链连接失败：记忆坏线并自动换线重试一次
        if _autofail_on():
            _mark_line_bad(target)
            alt = await _find_playable(target, request, skip_current=True)
            if alt is not None:
                _log.info("直链失败，自动换线 %s -> %s", target.get("line"),
                          alt.get("line"))
                if _client_direct_only(alt):
                    return RedirectResponse(alt["url"], status_code=302,
                                            headers={"Cache-Control": "no-store"})
                if re.search(r"\.m3u8(\?|$)", alt["url"], re.I):
                    q = urllib.parse.urlencode({"line": alt["line"],
                                                "index": alt.get("index", 0)})
                    return RedirectResponse(
                        f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{q}", status_code=302)
                target = alt
                fwd = dict(target.get("headers") or {})
                if request.headers.get("range"):
                    fwd["Range"] = request.headers["range"]
                try:
                    req = ext_client(request).build_request(
                        "GET", target["url"], headers=fwd)
                    r = await ext_client(request).send(req, stream=True)
                except Exception as exc2:
                    return _direct_to_placeholder(mg, request)
            else:
                return _direct_to_placeholder(mg, request)
        else:
            return _direct_to_placeholder(mg, request)
    # 上游明确 4xx/5xx（文件被删/鉴权失败）：记忆坏线，换线重定向重试
    if r.status_code >= 400 and _autofail_on():
        await r.aclose()
        _mark_line_bad(target)
        alt = await _find_playable(target, request, skip_current=True)
        if alt is not None:
            _log.info("直链 HTTP%s，自动换线 -> %s", r.status_code, alt.get("line"))
            if _client_direct_only(alt):
                return RedirectResponse(alt["url"], status_code=302,
                                        headers={"Cache-Control": "no-store"})
            if re.search(r"\.m3u8(\?|$)", alt["url"], re.I):
                q = urllib.parse.urlencode({"line": alt["line"],
                                            "index": alt.get("index", 0)})
                return RedirectResponse(
                    f"{ONLINE_PREFIX}/{mg}/preset.m3u8?{q}", status_code=302)
        return _direct_to_placeholder(mg, request)
    h = _safe_response_headers(r.headers, {"content-security-policy"})
    h["Access-Control-Allow-Origin"] = "*"

    async def pump():
        try:
            async for chunk in r.aiter_raw():
                yield chunk
        finally:
            await r.aclose()

    return StreamingResponse(pump(), status_code=r.status_code, headers=h,
                             media_type=r.headers.get("content-type", "video/mp4"))


def vg_for(mg: str) -> str:
    t = store.resolve_media_guid(mg)
    if not t:
        return ""
    if t.get("kind") == "episode":
        return ep_video_guid(t["ep_guid"])
    return video_guid(t["online_guid"])


@app.post("/v/api/v1/person/list/{guid}")
async def person_list(guid: str, request: Request):
    """在线影片的演职员卡（飞牛独立接口，不是详情 overview 文本）。

    仅热门/海量库读取 TMDB 缓存演员表；未命中先回空列表，enrich 后台补齐后
    客户端下一次进入详情即显示。自定义/单源库与本地库绝不触发 TMDB 请求。
    """
    # 二级线路墙使用复合 guid；演员接口必须归一到原影片 guid 再查库。
    base_guid = _parse_line_folder_guid(guid)
    if base_guid is None:
        _li = _parse_line_item_guid(guid)
        base_guid = _li[0] if _li else None
    if base_guid is None:
        _ls = _parse_line_season_guid(guid)
        base_guid = _ls[0] if _ls else guid
    brief = None
    ep = store.get_episode(base_guid)
    if ep:
        brief = store.get_title_by_guid(ep.get("online_guid", ""))
    if brief is None:
        brief = store.get_title_by_guid(base_guid)
    # 榜单未绑定时也可按榜单标题/年份富化，无需先搜到 CMS 播放源。
    if brief is None and chart_cache.is_chart_guid(base_guid):
        meta = chart_cache.get_guid(base_guid) or {}
        brief = {"guid": base_guid, "title": meta.get("title", ""),
                 "year": meta.get("year", ""),
                 "type_name": "电影" if meta.get("cat") == "movie" else "电视剧",
                 "chart": meta}
    # 海量/自定义目录冷片：仅在本地目录缓存反查；enrich 会按 scope 再过滤。
    if brief is None:
        try:
            brief = catalog.find_brief_by_guid(base_guid)
        except Exception:
            brief = None
    if brief is None:
        try:
            brief = catalog.identity_of_guid(base_guid)
        except Exception:
            brief = None
    # store/目录缓存已淘汰时，历史快照仍保留 catalog_scope/chart 身份，可继续
    # 为热门/海量历史片提供演员表；自定义库仍由 enrich 白名单排除。
    if brief is None:
        try:
            brief = history.get_snapshot(base_guid)
        except Exception:
            brief = None
    if not brief:
        if base_guid != guid:
            # 服务重启/冷片首次进入时，person/list 可能先于详情绑定到达；
            # 复用现有非阻塞绑定，下一次进入或轮询即可拿到库身份与演员。
            try:
                prefetch_folder_binding(base_guid)
            except Exception:
                pass
            return JSONResponse({"code": 0, "msg": "", "data": {
                "total": 0, "list": []}})
        return await forward_upstream(request)
    # 旧绑定缺库身份时纯本地补齐，保证历史热门/海量片仍在识别范围内。
    try:
        brief = dict(brief)
        if not (brief.get("chart") or brief.get("catalog_scope")):
            _inherit_lib_identity(base_guid, brief)
    except Exception:
        pass
    try:
        import tmdb
        meta = tmdb.enrich(brief) if tmdb.enabled() else None
    except Exception:
        meta = None
    people = []
    for idx, c in enumerate((meta or {}).get("cast") or []):
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        pid = c.get("id")
        _source = str(c.get("source") or "tmdb")
        person_guid = f"{_source}-person-{pid}" if pid else \
            f"{_source}-person-" + hashlib.md5(name.encode("utf-8")).hexdigest()
        profile = inj._poster(c.get("profile") or "")
        people.append({
            "guid": person_guid,
            "person_guid": person_guid,
            "name": name,
            "original_name": c.get("original_name") or name,
            "profile_path": profile,
            "role": c.get("character") or "",
            "job": "Actor",
            "order": idx,
            "is_favorite": 0,
        })
    return JSONResponse({"code": 0, "msg": "", "data": {
        "total": len(people), "list": people}})


# iOS零基relay的播放坐标上下文；只保留少量元数据，任务淘汰后仍可收尾上报。
_RELAY_PLAY_CONTEXT: dict[tuple[str, str], dict] = {}
# App播放会话令牌→(media_guid,资源代际)。在携带会话令牌的入口(media_range/play_play)
# 绑定；relay字节请求不带令牌，只刷新media上下文。record凭会话令牌+代际匹配取权威坐标，
# 既修复“relay无令牌导致session上下文缺失”，又保留旧会话迟到record的拒绝边界。
_RELAY_PLAY_SESSION: dict[tuple[str, str], tuple[str, str]] = {}


def _ios_relay_session_generation(mg: str, session: str, user: str) -> str:
    """会话→资源代际。registry以带令牌入口的user建键；心跳record的play_link可能
    直接是relay URL，其query自带g=，同样可解析。两者都要求mg一致。"""
    session = str(session or "").strip()
    if not mg or not session:
        return ""
    reg = _RELAY_PLAY_SESSION.get((str(user or ""), session))
    if reg and reg[0] == str(mg):
        return str(reg[1] or "")
    try:
        if "://" in session:
            parsed = urllib.parse.urlparse(session)
            path, query = parsed.path, parsed.query
        else:
            path, _, query = session.partition("?")
        if path != f"{ONLINE_PREFIX}/{mg}/relay":
            return ""
        return str(urllib.parse.parse_qs(query).get("g", [""])[0] or "")
    except ValueError:
        return ""


def _ios_relay_session_context(mg: str, session: str, user: str):
    """relay字节请求不带App令牌，其media上下文键的user与record不同；改按代际从
    进程内权威job取坐标，与请求用户无关。job已淘汰则返回None（保守拒绝）。"""
    gen = _ios_relay_session_generation(mg, session, user)
    if not gen:
        return None
    for j in list(_RELAY_JOBS.values()):
        if str(j.get("generation") or "") != gen:
            continue
        if str(j.get("mg") or "") != str(mg):
            continue  # 代际碰撞/伪造URL不得跨媒体取坐标。
        return {
            "key": str(j.get("key") or ""),
            "start": int(j.get("start") or 0),
            "timeline_start": _relay_timeline_start(j),
            "source_duration": float(j.get("duration") or 0),
            "generation": gen,
            "zero_based": bool(j.get("zero_based")),
            "updated": time.time(),
        }
    return None


def _bind_ios_relay_session(mg: str, generation: str, request: Request,
                            session: str = ""):
    if not mg or _client_of(request).kind != clientmod.IOS:
        return
    try:
        user = str(histmod.current_user() or "")
        session = str(session or request.headers.get("play-link") or "").strip()
        if not session:
            return
        key = (user, session)
        _RELAY_PLAY_SESSION.pop(key, None)
        _RELAY_PLAY_SESSION[key] = (str(mg), str(generation or ""))
        while len(_RELAY_PLAY_SESSION) > 256:
            _RELAY_PLAY_SESSION.pop(next(iter(_RELAY_PLAY_SESSION)))
        _log.info("iOS relay session bound mg=%s g=%s session=%s",
                  str(mg)[:8], str(generation)[:8], session[:8])
    except Exception:
        _log.debug("iOS relay session bind failed", exc_info=True)


def _bind_ios_relay_play_context(mg: str, j: dict, request: Request):
    if not mg or not j or _client_of(request).kind != clientmod.IOS:
        return
    try:
        user = str(histmod.current_user() or "")
        session = str(request.headers.get("play-link") or "").strip()
        ctx = {
            "key": str(j.get("key") or ""),
            "start": int(j.get("start") or 0),
            "timeline_start": _relay_timeline_start(j),
            "source_duration": float(j.get("duration") or 0),
            "generation": str(j.get("generation") or ""),
            "zero_based": bool(j.get("zero_based")),
            "updated": time.time(),
        }
        # play/record的play_link与relay的play-link是同一播放会话UUID。
        # 会话键防止旧Range覆盖新播放；media键仅供缺少会话ID的旧客户端兼容。
        keys = [(user, "media:" + str(mg))]
        if session:
            keys.insert(0, (user, "session:" + session))
        for key in keys:
            _RELAY_PLAY_CONTEXT.pop(key, None)
            _RELAY_PLAY_CONTEXT[key] = dict(ctx)
        while len(_RELAY_PLAY_CONTEXT) > 256:
            _RELAY_PLAY_CONTEXT.pop(next(iter(_RELAY_PLAY_CONTEXT)))
    except Exception:
        _log.debug("iOS relay play context bind failed", exc_info=True)


def _ios_relay_history_body(body: dict, request: Request) -> tuple[dict, bool]:
    """相对播放时间转回全片历史；零基上下文缺失时绝不写坏续播点。"""
    if _client_of(request).kind != clientmod.IOS:
        return body, True
    mg = str(body.get("media_guid") or "")
    if not mg:
        return body, True
    try:
        user = str(histmod.current_user() or "")
        session = str(body.get("play_link") or request.headers.get("play-link") or "").strip()
        media_key = (user, "media:" + mg)
        media_ctx = _RELAY_PLAY_CONTEXT.get(media_key)
        ctx = (_RELAY_PLAY_CONTEXT.get((user, "session:" + session))
               if session else media_ctx)
        if ctx is None and session:
            # 字节请求的media上下文键user与record不同；按代际从权威job取坐标。
            ctx = _ios_relay_session_context(mg, session, user)
        if ctx is None and session and media_ctx is not None:
            # 兼容：media上下文代际与会话登记一致时才取作旁证，
            # 防止旧会话迟到record套用新全片会话的start。
            reg = _RELAY_PLAY_SESSION.get((user, session))
            if reg and reg[0] == mg and reg[1] == str(media_ctx.get("generation") or ""):
                ctx = media_ctx
        if ctx is None:
            # 会话能解析出代际但job已淘汰：无法证明坐标，保守拒绝，
            # 避免把相对ts当全局写入。
            if session and _ios_relay_session_generation(mg, session, user):
                _log.info("iOS play/record skipped with evicted relay job "
                          "mg=%s session=%s", str(mg)[:8], session[:8])
                return body, False
            # 有会话ID时绝不回退到“最后一次relay”的start；media_ctx只用于
            # 判断该资源是否必须保守跳过。T4自己的HLS会话不做零基映射。
            target = _pick_episode(mg, request)
            if target and target.get("t4") and media_ctx is None:
                return body, True
            if target and target.get("t4") and session:
                # 当前target是T4不能证明这条迟到record属于T4。仅在该play_link
                # 对应仍有效的T4 session时保留全局历史，否则按淘汰relay拒绝。
                t4_session = session
                if "://" in session or session.startswith("/"):
                    try:
                        parsed = urllib.parse.urlparse(session)
                        t4_session = (urllib.parse.parse_qs(parsed.query).get("session", [""])[0]
                                      if parsed.path == f"{ONLINE_PREFIX}/{mg}/t4" else "")
                    except ValueError:
                        t4_session = ""
                if t4_session and _get_t4_service().session_target(mg, t4_session) is not None:
                    return body, True
            if media_ctx is not None:
                if session:
                    # 旧零基会话被淘汰后，不能用同媒体的新全片会话证明ts是全局时间。
                    _log.info("iOS play/record skipped with evicted session context "
                              "mg=%s session=%s media_g=%s", str(mg)[:8],
                              session[:8], str(media_ctx.get("generation") or "")[:8])
                    return body, False
                if media_ctx.get("zero_based"):
                    _log.info("iOS zero-based play/record skipped without session context")
                    return body, False
                return body, True
            if target and _guess_wrapper(target)[1]:
                _log.info("iOS zero-based play/record skipped without relay context")
                return body, False
            return body, True
        if not ctx.get("zero_based"):
            return body, True
        mapped = dict(body)
        relative = max(0, int(float(body.get("ts") or 0)))
        reset_to_zero = bool(body.get("reset")) and relative == 0
        timeline_start = float(ctx.get("timeline_start", ctx.get("start")) or 0)
        mapped["ts"] = (0 if reset_to_zero
                        else int(round(timeline_start + relative)))
        duration = float(ctx.get("source_duration") or 0)
        current = _RELAY_JOBS.get(str(ctx.get("key") or ""))
        if current is not None:
            duration = float(current.get("duration") or duration)
        if duration > 0:
            mapped["duration"] = int(round(duration))
        return mapped, True
    except Exception:
        _log.info("iOS zero-based play/record mapping failed", exc_info=True)
        return body, False


@app.post("/v/api/v1/play/record")
async def play_record(request: Request):
    import json
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    body, record_progress = _ios_relay_history_body(body, request)
    if not record_progress:
        return JSONResponse({"code": 0, "msg": "", "data": True})
    ig = body.get("item_guid", "")
    if hgi.owns(ig):
        # 红果 guid 官方后端不认识，透传会把进度丢掉（红果播放从不进「继续观看」）。
        # 本地按原剧集身份记录，快照让列表在库快照过期后仍能显示。
        history.record(body, snapshot=await _hg_history_snapshot(ig))
        return JSONResponse({"code": 0, "msg": "", "data": True})
    if _parse_line_item_guid(ig) or _parse_line_season_guid(ig):
        # 固定线路卡上报：归一化为原影片/基础集 guid 再记录，保证续播身份统一、
        # 不按资源站拆分；media/video guid 保留线路信息仅作参考，不参与历史键。
        body["item_guid"] = _normalize_history_guid(ig)
        history.record(body, snapshot=_history_snapshot(ig, body["item_guid"]))
        return JSONResponse({"code": 0, "msg": "", "data": True})
    if store.get_title_by_guid(ig) or store.get_episode(ig):
        # 记录在线播放进度到本地（继续观看），不上报官方库
        history.record(body, snapshot=_history_snapshot(ig, ig))
        return JSONResponse({"code": 0, "msg": "", "data": True})
    # store 缓存可能已淘汰该片，但 history 里已有该 guid（含快照）：进度仍应更新，
    # 不能因此 forward 到官方（否则在线片的续播点会丢失、从头播放）。
    if history.get(ig):
        prev_snap = history.get_snapshot(ig)
        history.record(body, snapshot=prev_snap)
        return JSONResponse({"code": 0, "msg": "", "data": True})
    return await forward_upstream(request)


_HG_HIST_META: dict[str, tuple[float, dict]] = {}


async def _hg_history_snapshot(guid: str) -> dict | None:
    """红果播放记录的精简快照：store 里没有红果条目，必须自带标题/海报，
    否则「继续观看」既写不进也显示不出来（play_record 透传官方会被丢弃）。"""
    ref = hongguo_mod.parse_guid(guid)
    if ref is None:
        return None
    sg = hongguo_mod.series_guid(ref.series_id)
    meta: dict = {}
    try:
        card = hgi.cached_card(sg)
        if card and card.get("title"):
            meta = card
    except Exception:  # noqa: BLE001
        meta = {}
    if not meta.get("title") or not meta.get("poster"):
        hit = _HG_HIST_META.get(sg)
        if hit and time.time() - hit[0] < 600:
            meta = dict(hit[1])
        else:
            try:
                fetched = await hgi.detail(sg) or {}
            except Exception:  # noqa: BLE001
                fetched = {}
            if fetched:
                meta = fetched
                _HG_HIST_META[sg] = (time.time(), dict(fetched))
    snap = {
        "guid": sg,
        "title": meta.get("title") or "",
        "poster": meta.get("poster") or "",
        "type": "TV",
        "lines": {},
    }
    # 集数：卡片要显示「共 N 集」、网页季页也按它渲染选集入口，缺了会变 0。
    try:
        _count = int(hgi.episode_count(meta) or 0)
    except Exception:  # noqa: BLE001
        _count = 0
    if _count:
        snap["episodes"] = _count
    if not snap["title"]:
        snap["title"] = "红果短剧"
    if ref.kind == "episode" and ref.episode:
        snap["_ep_index"] = max(0, int(ref.episode) - 1)
        snap["_ep_guid"] = guid
        snap["_ep_title"] = f"第{int(ref.episode)}集"
    return snap


def _history_snapshot(raw_guid: str, norm_guid: str) -> dict | None:
    """为一次播放记录构造精简 brief 快照（离线容错，任何异常返回 None）。

    store 缓存可能已淘汰该片；快照让续播不依赖 store 是否仍保留。剧集按归一化
    后的集 guid 提取当前集线路条目，电影存首条可播线路。
    """
    try:
        import history as _hmod
        brief = None
        ep = store.get_episode(norm_guid)
        if ep:
            brief = store.get_title_by_guid(ep.get("online_guid", ""))
        if brief is None:
            brief = store.get_title_by_guid(norm_guid)
        if brief is None:
            # 复合线路卡：解析出原影片 guid 再试
            parsed = _parse_line_item_guid(raw_guid)
            if parsed:
                brief = store.get_title_by_guid(parsed[0])
                if brief is None and ep is None:
                    ep = store.get_episode(norm_guid) or None
        if brief is None:
            return None
        return _hmod.build_snapshot(brief, norm_guid, ep)
    except Exception:  # noqa: BLE001  快照失败不得影响进度记录主流程
        return None


def _history_from_snapshot(rec: dict):
    """store 缓存淘汰后，用历史快照重建 (brief, ep)。

    返回 (brief, ep_or_None)；快照缺失/无效返回 (None, None)。
    剧集快照的 lines 只含当前集条目，据此构造最小 ep 供 history_item/play_info 复用。
    """
    try:
        snap = rec.get("snapshot")
        if not isinstance(snap, dict) or not snap.get("guid"):
            return None, None
        brief = dict(snap)
        ig = rec.get("item_guid", "")
        # 集序号：真实 ep guid 是 hash 无法反解，依赖快照写入时存的 _ep_index
        ep_idx = snap.get("_ep_index")
        if ep_idx is None and isinstance(ig, str) and ig.startswith("ep:"):
            try:
                ep_idx = int(ig.rsplit(":", 1)[-1])
            except ValueError:
                ep_idx = None
        ep = None
        if ep_idx is not None:
            try:
                ep_idx = int(ep_idx)
            except (TypeError, ValueError):
                ep_idx = None
        if ep_idx is not None:
            lines = brief.get("lines") or {}
            default_line = next(iter(lines), "")
            ep = {
                "ep_guid": snap.get("_ep_guid") or ig,
                "online_guid": brief["guid"],
                "index": ep_idx,
                "episode_number": ep_idx + 1,
                "season": 1,
                "season_guid": season_guid(brief["guid"]),
                "title": brief.get("title", ""),
                "default_line": default_line,
                "lines": list(lines.keys()),
                "ep_title": (lines.get(default_line) or [{}])[0].get("title", "")
                if default_line else "",
                "line": default_line,
            }
        # 注意：不把精简快照回注 store 主缓存。快照每条线路只含当前集，回注会
        # 覆盖 store 里可能存在的完整 brief（导致 is_tv 误判、ep_guid 对不上）。
        # 快照仅在本次请求内用于构造 play/info 卡片，store 仍由搜索链路自行维护。
        return brief, ep
    except Exception:  # noqa: BLE001
        return None, None


@app.delete("/v/api/v1/play/record")
async def play_record_delete(request: Request):
    import json
    ids = []
    try:
        body = await request.body()
        if body:
            j = json.loads(body)
            if isinstance(j, dict):
                g = j.get("item_guid") or j.get("guid")
                ids = g if isinstance(g, list) else ([g] if g else [])
            elif isinstance(j, list):
                ids = [x.get("item_guid") if isinstance(x, dict) else x for x in j]
    except Exception:
        ids = []
    ids = [_normalize_history_guid(g) for g in ids
           if g and (_parse_line_item_guid(g) or _parse_line_season_guid(g)
                     or store.get_title_by_guid(g) or store.get_episode(g))]
    if ids:
        history.delete(ids)
        return JSONResponse({"code": 0, "msg": "", "data": True})
    return await forward_upstream(request)


def _title_fold_key(text) -> str:
    """把片名压成可折叠的归一化 key，供「继续观看」同名去重使用。

    源站 / 官方可能对同一部剧的片名差一个空格、全角半角或标点（例如
    「高危禁药 我却越喝越强」vs「高危禁药我却越喝越强」），子串比对会被这类
    差异打断，导致官方残影叠在「继续观看」里。这里 NFKC 归一 → 去空白（含
    全角空格）→ 去标点 → 小写，只留语义核心后再比对。
    """
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[^\w]+", "", s)
    return s.lower()


@app.get("/v/api/v1/play/list")
async def play_list(request: Request):
    upstream = await forward_upstream(request)
    try:
        import json
        data = json.loads(upstream.body)
    except Exception:
        return upstream
    local_items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(local_items, list):
        local_items = []

    online_items = []
    # 同一部剧的多集只展示最近在看的那一集（issue #20）：以剧集 online_guid 折叠，
    # 无 ep 信息的标题按自身 guid 独立成卡。
    best_by_show: dict[str, tuple[float, dict]] = {}
    standalone = []
    for rec in history.all():
        ig = rec.get("item_guid", "")
        ep = store.get_episode(ig)
        brief = store.get_title_by_guid(ig)
        if ep:
            brief = store.get_title_by_guid(ep["online_guid"])
        if not brief:
            # store 缓存已淘汰：用历史快照重建，使「继续播放」不丢失
            brief, snap_ep = _history_from_snapshot(rec)
            if snap_ep and not ep:
                ep = snap_ep
        if not brief:
            continue  # 既无缓存也无快照（旧记录），无法展示
        show = ep.get("online_guid") if ep else brief.get("guid") or ig
        up = float(rec.get("updated_at", 0) or 0)
        card = inj.history_item(brief, rec, ep)
        if hongguo_mod.is_hg_guid(ig) or hongguo_mod.is_hg_guid(rec.get("media_guid")):
            # 红果卡片的季/视频 guid 必须是 hg: 形态：用 inject 的 hash 版会被
            # 客户端当成「不存在的片」，详情/季/集一路查空（网页「资源不存在」，
            # 手机「连接失效」）。
            card = _hg_card_identity(card, brief)
        card["_show"] = show
        # 同一部剧可能同时有影片级记录和各集记录：集级（快照带 _ep_index）才是
        # 真实续播点，优先于影片级；同级再按最近交互时间。
        is_ep_rec = isinstance(rec.get("snapshot"), dict) and \
            rec["snapshot"].get("_ep_index") is not None
        rank = (1 if is_ep_rec else 0, up)
        if show:
            prev = best_by_show.get(show)
            if prev is None or rank >= prev[0]:
                best_by_show[show] = (rank, card)
        else:
            standalone.append(card)
    online_items = [c for _, c in best_by_show.values()] + standalone

    # 在线历史按最近播放排序，置顶；按剧/标题 guid 与官方去重
    online_items.sort(key=lambda x: x.get("_updated_at", 0), reverse=True)
    # 官方历史里会残留同一次播放（App 上报时带上了我们的虚拟 guid）。
    # 那种记录点进去，官方按“本地文件”找不到字节 → 「视频文件不存在，可能是被
    # 删除或移动」。红果条目一律以本插件注入的这份为准，官方残影按
    # guid 前缀 / 库归属 / 同名剧折叠掉，同一部剧在「继续观看」里只留一条。
    def _hg_fold(value) -> str:
        text = str(value or "")
        return hongguo_mod.item_guid_of(text) if hongguo_mod.is_hg_guid(text) else text

    online_keys = set()
    online_titles = set()
    for item in online_items:
        for key in ("guid", "media_guid", "video_guid", "_show"):
            value = item.get(key)
            if value:
                online_keys.add(_hg_fold(value))
        for key in ("tv_title", "title"):
            text = str(item.get(key) or "").strip()
            if text:
                online_titles.add(_title_fold_key(text))

    def _epoch(value) -> float:
        """秒级时间戳；进度秒数（几百几千）一律视为无效。"""
        try:
            num = float(value)
        except (TypeError, ValueError):
            return 0.0
        return num if num > 1_000_000_000 else 0.0

    online_times = [_epoch(item.get("_updated_at")) for item in online_items]
    online_times = [t for t in online_times if t]

    hg_lib_title = hgi.lib_title()
    local_only = []
    for item in local_items:
        guid = str(item.get("guid") or "")
        if (hongguo_mod.is_hg_guid(guid)
                or hongguo_mod.is_hg_guid(item.get("media_guid") or "")
                or hongguo_mod.is_hg_guid(item.get("ancestor_guid") or "")):
            continue
        if hg_lib_title and hg_lib_title in str(item.get("ancestor_name") or ""):
            continue
        if _hg_fold(guid) in online_keys:
            continue
        # 同名 + 同一时段：就是同一次播放被官方另存的一份（官方按本地文件记，
        # 但线上库根本没有字节，点进去报「文件不存在」）。红果之外的虚拟库
        # （海量动漫、动漫新番等）上报后官方给的是自己的 guid，只能按片名折叠。
        name = str(item.get("title") or "").strip()
        name_key = _title_fold_key(name)
        # 官方那份可能保留了「【红果】」之类前缀，用包含比对兜住
        same_name = bool(name_key) and len(name_key) >= 2 and any(
            name_key == t or (len(t) >= 2 and (name_key in t or t in name_key))
            for t in online_titles)
        if same_name:
            stamp = 0.0
            for key in ("updated_at", "played_at", "watched_ts", "add_time"):
                stamp = _epoch(item.get(key))
                if stamp:
                    break
            if not stamp or not online_times or any(
                    abs(stamp - t) <= 1800 for t in online_times):
                continue
        local_only.append(item)
    # 剥掉私有字段
    for o in online_items:
        o.pop("_online", None)
        o.pop("_updated_at", None)
        o.pop("_year", None)
        o.pop("_show", None)
        o.pop("_hongguo", None)
    online_items = clientmod.normalize_cards(online_items, _client_of(request))
    return JSONResponse({"code": 0, "msg": "", "data": online_items + local_only},
        headers={"Content-Type": "application/json; charset=utf-8"})


# 在线 RPC 不交给官方文件任务；T4 HLS 切线更新独立播放会话。
@app.post("/v/api/v1/media/p")
async def media_p(request: Request):
    import json
    try:
        body = json.loads(await request.body() or b"{}")
    except Exception:
        body = {}
    link = body.get("playLink", "")
    try:
        parsed = urllib.parse.urlsplit(link) if isinstance(link, str) else None
    except ValueError:
        parsed = None
    online = bool(parsed and parsed.path.startswith(ONLINE_PREFIX + "/"))
    if online:
        parts = parsed.path.removeprefix(ONLINE_PREFIX + "/").split("/")
        session = urllib.parse.parse_qs(parsed.query).get("session", [""])[0]
        if len(parts) == 2 and parts[1] == "t4" and session:
            mg = parts[0]
            target = _get_t4_service().session_target(mg, session)
            if target is None:
                return JSONResponse({"code": -1, "msg": "播放会话已过期，请重新播放",
                                     "data": {"result": "fail"}}, status_code=410)
            if body.get("req") == "media.resetQuality":
                try:
                    quality = body.get("quality") or {}
                    names = [choice["line"] for choice in _line_choices(target)]
                    line = _line_of_bitrate(quality.get("bitrate"), names)
                    if line is None:
                        raise t4.T4Error("请选择 T4 源线路，不支持服务端转码清晰度")
                    target = _t4_selected_target(mg, target, {"line": line}, request)
                    playback = await _get_t4_service().resolve(ext_client(request), target)
                    await _get_t4_media().identify(ext_client(request), playback)
                    if playback.wrapper != "HLS":
                        raise t4.T4Error("线路媒体格式不同，请重新进入播放")
                    _get_t4_service().set_session_target(mg, session, target)
                except t4.T4Error as exc:
                    return JSONResponse({"code": -1, "msg": str(exc),
                                         "data": {"result": "fail"}}, status_code=502)
            elif body.get("req") == "media.quit":
                _get_t4_service().close_session(mg, session)
    if isinstance(link, str) and link and (
            online or _get_t4_service().owns_playback_url(link)):
        return JSONResponse({"code": 0, "msg": "",
                             "data": {"reqid": body.get("reqid", ""), "result": "succ"}})
    return await forward_upstream(request)


# ------------------------------------------------------------- HLS 代理

def _line_key_match(want: str, got: str) -> bool:
    """判断请求线路名与实际选中线路是否同一条（兼容 源前缀::显示名 与裸显示名）。"""
    if not want or not got:
        return False
    if want == got:
        return True
    def disp(k: str) -> str:
        return k.split("::", 1)[1] if "::" in k else k
    return disp(want) == disp(got)


def _pick_episode(mg: str, request: Request) -> dict | None:
    # 固定线路卡：优先按 guid 中携带的影片/线路/集序号直接解析，禁止自动选优。
    fixed = _fixed_media_target(mg, request)
    if fixed is not None:
        return fixed
    # mg 本身是 chart guid（媒体库直进）：绑定记录挂在其确定性 media guid 上，
    # 先按 media guid 取集；取不到再落入下面的常规解析（兼容旧记录/回源）。
    if mg and chart_cache.is_chart_guid(mg) and not store.resolve_media_guid(mg):
        _t = _pick_episode(media_guid(mg), request)
        if _t:
            return _t
    # 全网回源别名：内置线路全死、已按片名找到别的可播记录时，原 mg 改指新记录
    alt_og = _MEDIA_REDIRECT.get(mg)
    if alt_og:
        try:
            index = int(request.query_params.get("index", "0"))
        except ValueError:
            index = 0
        r = store.resolve_episode(alt_og, request.query_params.get("line"), index)
        if r:
            if index > 0 or r.get("ep_guid"):
                return dict(r, online_guid=alt_og, kind="episode",
                            ep_guid=r.get("ep_guid")
                            or store.episode_guid_at(alt_og, index))
            return dict(r, online_guid=alt_og, kind="title")
    # 优先：mg 已绑定具体某集（TV 选集）或标题第一集
    target = store.resolve_media_guid(mg)
    if target:
        base_og = target.get("online_guid", "")
        base_index = int(target.get("index", 0) or 0)
        # query 可显式覆盖集序/线路（master 变体、STRM/调试用）
        if request.query_params.get("index") is not None or request.query_params.get("line"):
            try:
                idx = int(request.query_params.get("index", target.get("index", 0)))
            except ValueError:
                idx = target.get("index", 0)
            want_line = request.query_params.get("line")
            r = store.resolve_episode(
                target["online_guid"], want_line, idx)
            # 用户显式选的线路不在本条同名记录里（同名多记录、各挂部分线路）：
            # 回退到含该线路、线路最全的同名聚合记录，避免静默放第一条死链。
            if r and want_line and not _line_key_match(want_line, r.get("line", "")):
                alt_og = store.find_title_with_line(
                    target.get("title", ""), want_line)
                if alt_og and alt_og != target["online_guid"]:
                    ar = store.resolve_episode(alt_og, want_line, idx)
                    if ar:
                        r = ar
                        target = dict(target, online_guid=alt_og)
            if r:
                new_index = int(r.get("index", idx) or 0)
                new_eg = target.get("ep_guid", "")
                if new_index != base_index or target["online_guid"] != base_og:
                    # 换集/换聚合记录后不能沿用旧集ep_guid，否则续播历史会借错集。
                    new_eg = (r.get("ep_guid") or store.episode_guid_at(
                        target["online_guid"], new_index))
                new_kind = ("episode" if new_index != base_index
                            or target["online_guid"] != base_og else target.get("kind"))
                return dict(r, online_guid=target["online_guid"],
                            ep_guid=new_eg, kind=new_kind)
        return target
    # 兼容：未在索引中的旧 mg，退回标题解析；也支持秒进时登记的待绑定榜单片
    og = _MEDIA_REDIRECT.get(mg) or store.online_guid_by_media(mg) \
        or _PENDING_MEDIA_CHART.get(mg)
    if not og:
        return None
    try:
        index = int(request.query_params.get("index", "0"))
    except ValueError:
        index = 0
    return store.resolve_episode(og, request.query_params.get("line"), index)


def _client_direct_only(t: dict) -> bool:
    """该已解析目标必须让客户端直连 302（网盘 /d 直链等），不能走本代理抓流。

    特性中立：不直接引用私有模块名，公开构建同样成立。判定依据是解析阶段对
    “客户端直连”类型打的标记。"""
    return bool(t.get("client_direct"))


def _dodge_known_bad(picked: dict, request: Request) -> dict:
    """零成本换线：当前线在坏线记忆/源级熔断中、且用户没有显式指定该线时，换到健康候选。
    让“退出重放”不再黏在上一次切坏的线路上（不发起任何探测网络请求）。"""
    if not picked or not _autofail_on():
        return picked

    def _is_bad(p: dict) -> bool:
        if _line_is_bad(p):
            return True
        # 源级取流熔断（整站取流域名不可达）：同样零成本跳过
        try:
            sk = sourcehealth.source_key_of(p.get("line"), p)
            return bool(sk) and sourcehealth.is_dead(sk)
        except Exception:
            return False

    if not _is_bad(picked):
        return picked
    # 用户在播放器里明确选了这条坏线（query 带 line）则尊重其选择，交给探测逻辑
    if request.query_params.get("line"):
        return picked
    for c in _episode_candidates(picked):
        if not _is_bad(c):
            _log.info("跳过已知坏线/熔断源 %s -> %s", picked.get("line"), c.get("line"))
            return c
    return picked


async def _await_pending_chart(mg: str) -> str:
    """若该 media 属于秒进播放页、尚未绑定完成的榜单片，等待其后台绑定结束。"""
    og = _PENDING_MEDIA_CHART.get(mg) or store.online_guid_by_media(mg)
    if og and chart_cache.is_chart_guid(og):
        existing = store.get_title_by_guid(og)
        if existing and not _chart_binding_matches(og, existing):
            _drop_chart_binding(og)
        if not store.resolve_media_guid(mg):
            await resolve_chart(og)
            return og if not store.resolve_media_guid(mg) else ""
    return ""


def _seg_url(mg: str, absolute: str, qs: str = "") -> str:
    suffix = f"&{qs}" if qs else ""
    return f"{ONLINE_PREFIX}/{mg}/seg?u={b64e(absolute)}{suffix}"


# 混合直连：按源站 host 记忆“裸连（不带 Referer/UA）是否可播”，避免每条线重复探测。
# 值为 (时间戳, 是否可直连)；TTL 由 config.direct_play_probe_ttl 控制。
_DIRECT_HOST_CACHE: dict[str, tuple[float, bool]] = {}


def _direct_play_on() -> bool:
    try:
        return bool(config.get().get("direct_play_enabled", False))
    except Exception:
        return False


async def _direct_eligible(client: httpx.AsyncClient, url: str) -> bool:
    """探测某分片 URL 在播放端裸连（无自定义头）下是否可直连。

    只做一次轻量 GET 读 2KB 即停；同 host 结果按 TTL 记忆。任何异常/非 2xx 都
    判定不可直连，调用方自动回退中转，绝不影响可播性。"""
    if not _direct_play_on() or not url:
        return False
    host = urllib.parse.urlsplit(url).netloc.lower()
    if not host:
        return False
    try:
        ttl = float(config.get().get("direct_play_probe_ttl", 1800) or 1800)
    except (TypeError, ValueError):
        ttl = 1800.0
    now = time.time()
    hit = _DIRECT_HOST_CACHE.get(host)
    if hit and now - hit[0] < ttl:
        return hit[1]
    ok = False
    if not bool(config.get().get("direct_play_probe", True)):
        # 关闭探测=乐观直连（仍由失败回退兜底）
        ok = True
    else:
        try:
            async with client.stream("GET", url, headers={},
                                     timeout=httpx.Timeout(8.0)) as rr:
                if rr.status_code in (200, 206):
                    async for _ in rr.aiter_bytes(2048):
                        break
                    ok = True
        except Exception:
            ok = False
    _DIRECT_HOST_CACHE[host] = (now, ok)
    if len(_DIRECT_HOST_CACHE) > 512:
        for old in list(_DIRECT_HOST_CACHE)[:256]:
            _DIRECT_HOST_CACHE.pop(old, None)
    return ok












# ===== 播放线路健康探测与自动换线 =====
# 问题背景：用户手动切到某条坏线（文件已删/网盘无此集/源站失效）后，插件只是把该线
# 302/下发，从不校验死活，播放器一直报错；坏线也不会被记忆，退出重放仍黏在该线。
# 方案：①坏线短时记忆 ②起播/取流前并行探测同集各候选线路，自动切到首个可用线路。
_LINE_BAD_TTL = 300.0          # 坏线记忆 5 分钟（签名时效内，避免长期误判偶发抖动）
_LINE_BAD: dict[str, float] = {}
# [p17] 8s → 5s：坏线/死源探测更快失败，自动换线不再长时间卡住（正常线上游
# 5s 内都能返回首字节；超过 5s 的多是已死 CDN）。
_PROBE_TIMEOUT = 5.0
_PROBE_MAX_CANDIDATES = 8     # 最多探测候选线路数（控制起播开销）
_PROBE_RANGE = "bytes=0-2047"


def _line_bad_key(picked: dict) -> str:
    return f'{picked.get("online_guid", "")}|{picked.get("line", "")}|{int(picked.get("index", 0) or 0)}'


def _mark_line_bad(picked: dict) -> None:
    if not picked or not picked.get("line"):
        return
    _LINE_BAD[_line_bad_key(picked)] = time.time()
    if len(_LINE_BAD) > 1000:
        for k in list(_LINE_BAD)[:500]:
            _LINE_BAD.pop(k, None)


def _line_is_bad(picked: dict) -> bool:
    ts = _LINE_BAD.get(_line_bad_key(picked))
    if ts is None:
        return False
    if time.time() - ts >= _LINE_BAD_TTL:
        _LINE_BAD.pop(_line_bad_key(picked), None)
        return False
    return True


def _autofail_on() -> bool:
    try:
        return bool(config.get().get("line_autofail", True))
    except Exception:
        return True


def _episode_candidates(picked: dict, include_current: bool = True) -> list[dict]:
    """枚举该集在各线路下的可播目标（按 store 默认顺序：默认线在前）。
    直接复用索引，不发起任何网络请求。"""
    og = picked.get("online_guid", "")
    idx = int(picked.get("index", 0) or 0)
    cur_line = picked.get("line")
    brief = store.get_title_by_guid(og) if og else None
    if not brief:
        return []
    default = store.best_line(og)
    ordered = ([default] if default else []) + \
              [ln for ln in brief.get("lines", {}) if ln != default]
    out: list[dict] = []
    seen = set()
    for ln in ordered:
        if not include_current and ln == cur_line:
            continue
        eps = store._direct_eps(brief, ln)
        if idx >= len(eps):
            continue  # 该线路没有这一集，直接排除
        t = store.resolve_episode(og, ln, idx)
        if not t or not t.get("url"):
            continue
        t = dict(t, ep_guid=picked.get("ep_guid", ""),
                 kind=picked.get("kind", "title"))
        if t["url"] in seen:
            continue
        seen.add(t["url"])
        out.append(t)
    return out


def _ordered_candidates(picked: dict) -> list[dict]:
    """候选排序：当前线置顶，已知坏线沉底。"""
    cands = _episode_candidates(picked)
    cur = picked.get("line")

    def rank(t: dict) -> tuple:
        sk = sourcehealth.source_key_of(t.get("line"), t)
        # 当前线置顶 → 坏线/死源沉底 → 按源健康画像（成功率/延迟）排序
        return (t["line"] != cur,
                _line_is_bad(t),
                sourcehealth.weight(sk) if sk else (1, 5.0, 1.0))

    cands.sort(key=rank)
    return cands


async def _latency_from_playlist(body: str, cand: dict,
                                 request: Request) -> float | None:
    """从改写后的播放列表取首个分片，经本代理实测其完整下载耗时。"""
    try:
        first = next((ln.strip() for ln in body.splitlines()
                      if ln.strip() and not ln.lstrip().startswith("#")), "")
        if not first:
            return None
        url = _self_url(first) if first.startswith("/") else first
        return await _first_seg_download_latency(
            _self_or(src_client(request), request, url), url, cand.get("headers")
            or {"User-Agent": "Mozilla/5.0"})
    except Exception:
        return None


# 有界流式测速：读到 _PROBE_SPEED_BYTES 或超过窗口即停，把探测流量压在很小的量级，
# 避免海报翻页/点击竞速整段下载抢占 NAS 上行拖慢真实播放。同时记录这段的【吞吐】，
# 因为只比首块延迟会把“首字节快、但持续吞吐只有 ~200KB/s（边看边卡）”的慢 CDN
# 误选为最快；评分对低于流畅码率的吞吐追加惩罚。
_PROBE_SPEED_BYTES = 393216     # 目标读取 384KB（约半秒流畅码率的数据量）
_PROBE_SPEED_WINDOW = 2.0       # 最长只在分片上花 2s（读不够也停）
_PROBE_SPEED_FLOOR = 700 * 1024  # 流畅码率阈值 700KB/s；低于它按缺口折算惩罚


async def _first_seg_speed(
        cli, seg_url: str, headers: dict, timeout: float = None
        ) -> tuple[float, int, float] | None:
    """有界流式测首个分片，返回 (评分秒数, 读到字节, 吞吐B/s)。

    优先发 Range 只取 384KB；对忽略 Range 强制回整段(~1MB)的加密流，流式读到
    目标字节或 2s 即主动关闭（不下整段）。评分 = 实测耗时 + 吞吐不足惩罚：
    既能识破慢 CDN，又不让探测下载压垮上行。失败/空体返回 None。"""
    timeout = timeout or _PROBE_SPEED_WINDOW
    t = time.time()
    ttfb = None
    try:
        h = dict(headers or {})
        h["Range"] = f"bytes=0-{_PROBE_SPEED_BYTES - 1}"
        req = cli.build_request("GET", seg_url, headers=h)
        r = await cli.send(req, follow_redirects=True)
        try:
            if r.status_code >= 400:
                return None
            got = 0
            try:
                async with asyncio.timeout(timeout):
                    async for chunk in r.aiter_bytes():
                        if ttfb is None:
                            ttfb = time.time() - t
                        got += len(chunk)
                        if got >= _PROBE_SPEED_BYTES:
                            break
            except Exception:
                pass
            # 错误页/空体判死
            if got <= 0:
                return None
        finally:
            try:
                await r.aclose()
            except Exception:
                pass
        elapsed = max(time.time() - t, 1e-3)
        ttfb = ttfb or elapsed
        rate = got / elapsed
        # 评分以【首字节】为主（决定秒播）；只有吞吐低于流畅码率时才加一个小幅惩罚
        # （决定会不会边看边卡），封顶 1.2s 避免淹没 TTFB 的主导地位。
        penalty = 0.0
        if rate < _PROBE_SPEED_FLOOR:
            penalty = min(1.2, (_PROBE_SPEED_FLOOR - rate) /
                          max(_PROBE_SPEED_FLOOR, 1) * 1.2)
        return ttfb + penalty, got, rate
    except Exception:
        return None


async def _first_seg_download_latency(
        cli, seg_url: str, headers: dict, timeout: float = None) -> float | None:
    """兼容封装：只返回评分秒数。"""
    m = await _first_seg_speed(cli, seg_url, headers, timeout)
    return m[0] if m else None


async def _probe_latency(cand: dict, request: Request,
                         build_hls: bool = False,
                         measure_seg: bool = False) -> float | None:
    """探测一条线路该集是否可播，并返回“起播延迟”（秒，越小越快）。

    会就地解析（专有源/跳转/分享，与真实播放同一套逻辑）。失败/文件不存在返回 None。
    build_hls=True 时，HLS 线路顺手构建改写后的播放列表并填缓存（main 取流零额外抓取）；
    竞速阶段传 False，只做轻量验活（抓原始清单，不改写），选出胜者后再构建。
    measure_seg=True（竞速/海报预测）时，即使清单已缓存也实测首分片完整下载耗时，
    避免加密慢流“首字节 0s”式误判。"""
    t0 = time.time()
    try:
        await _resolve_if_needed(cand, request)
        raw_url = cand.get("url", "")
        if not raw_url:
            return None
        # 网盘转存后是本服务根相对地址（/v/api/ext/pan/play?fid=…），经回环自调用
        url = _self_url(raw_url)
        headers = cand.get("headers") or {"User-Agent": "Mozilla/5.0"}
        cli = _self_or(src_client(request), request, url)

        # 非 HLS（网盘 /d 直链、mp4 等）：Range GET 探测
        is_m3u8 = bool(cand.get("m3u8")) or bool(
            re.search(r"\.m3u8(\?|$)", url.split("?", 1)[0], re.I))
        # 网盘播放代理按 fid 实时换链：转码档返回清单、原画直出 mp4，URL 无后缀，
        # 直接交给播放列表构建（build_hls）或轻量抓清单判定，避免误走 Range 探测。
        is_pan_proxy = "/v/api/ext/pan/" in url
        if not is_m3u8 and not is_pan_proxy:
            try:
                req = cli.build_request(
                    "GET", url, headers={**headers, "Range": _PROBE_RANGE})
                r = await cli.send(req, follow_redirects=True)
                try:
                    status = r.status_code
                    ctype = (r.headers.get("content-type") or "").lower()
                    body = b""
                    try:
                        body = await r.aread()
                    except Exception:
                        pass
                finally:
                    try:
                        await r.aclose()
                    except Exception:
                        pass
            except Exception:
                return None
            if status >= 400:
                return None
            # AList 类对“目录或不存在文件”回 200 + JSON 错误（假活），判死
            if "json" in ctype or body[:1] in (b"{", b"["):
                return None
            return time.time() - t0

        # HLS
        key = _playlist_cache_key(cand)
        cached = _PLAYLIST_CACHE.get(key)
        if cached:
            body = cached[1]
            if body is not _NOT_HLS and \
                    not await _verify_rewritten_first_seg(body, request, cand):
                _PLAYLIST_CACHE.pop(key, None)
                return None
            if measure_seg and body is not _NOT_HLS:
                seg_lat = await _latency_from_playlist(body, cand, request)
                if seg_lat is not None:
                    return seg_lat
            return time.time() - t0
        if build_hls:
            mg = getattr(request.state, "_play_mg", "") if hasattr(request, "state") else ""
            if mg:
                body = await _get_playlist_cached(mg, cand, request)
                if body is None:
                    return None
                if body is not _NOT_HLS and \
                        not await _verify_rewritten_first_seg(body, request, cand):
                    _PLAYLIST_CACHE.pop(key, None)
                    return None
                return time.time() - t0
        # 轻量验活：抓原始清单（跟随嵌套 master），不做分片改写
        text, _cur = await _fetch_playlist(request, url, headers)
        if text is None or not _is_media_playlist(text):
            return None
        # 分片级验活：部分加固源（海绵/糯米的 yximgs PNG 伪装流等）清单能下、
        # 但所有分片在源站 404（清单活、分片死）。只验清单会误判可播，起播即报错。
        # 取首个分片 Range 2KB 复核：4xx/5xx 或空体即判死，触发自动换线。
        try:
            first_seg = next(
                (ln.strip() for ln in text.splitlines()
                 if ln.strip() and not ln.lstrip().startswith("#")), "")
            if first_seg:
                seg_url = urllib.parse.urljoin(_cur, first_seg)
                if measure_seg:
                    # 竞速/预测：完整下载首分片测真实取流耗时（加密流忽略 Range）
                    seg_lat = await _first_seg_download_latency(cli, seg_url, headers)
                    if seg_lat is None:
                        return None
                    return seg_lat
                sreq = cli.build_request(
                    "GET", seg_url, headers={**headers, "Range": _PROBE_RANGE})
                sr = await cli.send(sreq, follow_redirects=True)
                try:
                    if sr.status_code >= 400:
                        _log.info("线路首分片%d判死: %s 《%s》%s",
                                  sr.status_code, cand.get("line"),
                                  cand.get("title"),
                                  urllib.parse.urlsplit(seg_url).netloc)
                        return None
                    head = b""
                    try:
                        head = await sr.aread()
                    except Exception:
                        pass
                    # 源站对失效分片常回 200/404 + XML/HTML 错误页（非媒体）
                    if not head or head[:1] in (b"<", b"{", b"["):
                        return None
                finally:
                    try:
                        await sr.aclose()
                    except Exception:
                        pass
        except Exception:
            return None
        return time.time() - t0
    except Exception:
        return None


async def _probe_target(cand: dict, request: Request) -> bool:
    """探测某条线路是否可播（HLS 顺带构建播放列表缓存）。布尔版，供故障切换复用。"""
    lat = await _probe_latency(cand, request, build_hls=True)
    sk = sourcehealth.source_key_of(cand.get("line"), cand)
    if sk:
        sourcehealth.record(sk, lat is not None, lat or 0.0)
    return lat is not None


# 首分片验活的短期正缓存：真实分片 URL -> 验活时间。签名 URL 会变，自然按新
# URL 重新验活。避免正常播放每次取清单都探测上游。
_SEG_OK_CACHE: dict[str, float] = {}
_SEG_OK_TTL = 180.0


async def _verify_rewritten_first_seg(body: str, request: Request,
                                      picked: dict | None = None) -> bool:
    """对已改写的清单做首分片验活：解码 /seg?u= 里的真实上游地址，直接 Range 探测。
    识别“清单活、分片 404/错误页”的死链（如某源 yximgs CDN 删流）。不在进程内
    回环请求自身（会受 worker 并发影响而误判）。探测异常不轻易判死，避免误伤。"""
    # 本次请求的竞速阶段已对该线做过 Range 分片头验活：直接放行，不重复探测，
    # 复刻 0.2.17“验活只做一次”，省掉建清单后的又一次串行往返。
    try:
        _verified = getattr(request.state, "_race_verified", None)
        if _verified and picked and picked.get("line") in _verified:
            return True
    except Exception:
        pass
    try:
        first = next((ln.strip() for ln in body.splitlines()
                      if ln.strip() and not ln.lstrip().startswith("#")), "")
        if not first or first.startswith("hls?"):
            return True  # 紧凑分片/无分片信息：交由实际分片端点处理，不预判
        qs = urllib.parse.urlparse(first if first.startswith("http")
                                   else _self_url(first)).query
        u = urllib.parse.parse_qs(qs).get("u", [""])[0]
        if not u:
            return True
        real = b64d(u)
        now = time.time()
        if _SEG_OK_CACHE.get(real) and now - _SEG_OK_CACHE[real] < _SEG_OK_TTL:
            return True
        headers = dict((picked or {}).get("headers") or
                       {"User-Agent": "Mozilla/5.0"})
        headers["Range"] = _PROBE_RANGE
        cli = ext_client(request)
        req = cli.build_request("GET", real, headers=headers)
        r = await cli.send(req, follow_redirects=True)
        try:
            if r.status_code >= 400:
                return False
            b = b""
            try:
                b = await r.aread()
            except Exception:
                return True  # 读体失败不判死
            if not b or b[:1] in (b"<", b"{", b"["):
                return False
        finally:
            try:
                await r.aclose()
            except Exception:
                pass
        _SEG_OK_CACHE[real] = now
        if len(_SEG_OK_CACHE) > 1500:
            for old in list(_SEG_OK_CACHE)[:700]:
                _SEG_OK_CACHE.pop(old, None)
        return True
    except Exception:
        return True  # 探测本身异常：保守放行，避免误伤好线


async def _find_playable(picked: dict, request: Request,
                         skip_current: bool = False) -> dict | None:
    """并行探测候选线路，返回（按优先级排序后的）首个可用目标（故障切换用）。"""
    cands = _ordered_candidates(picked)
    if skip_current:
        cands = [c for c in cands if c["line"] != picked.get("line")]
    if not cands:
        return None
    fresh = [c for c in cands if not _line_is_bad(c)] or cands
    fresh = fresh[:_PROBE_MAX_CANDIDATES]
    for i in range(0, len(fresh), 3):
        batch = fresh[i:i + 3]
        results = await asyncio.gather(
            *[_probe_target(c, request) for c in batch])
        for cand, ok in zip(batch, results):
            if ok:
                return cand
    return None


# 内置线路全死后，按片名全网回源找到的可播记录：原 media_guid -> 真实可播 og。
# 让播放器后续仍用原 mg 请求时能命中新记录（跨同名记录播放）。
_MEDIA_REDIRECT: dict[str, str] = {}
_RESURRECT_FAIL: dict[str, float] = {}
_RESURRECT_FAIL_TTL = 10 * 60
_RESURRECT_FUT: dict[str, asyncio.Future] = {}  # 规范化片名 -> 后台回源任务（单飞）


async def _http_head_ok(url: str, headers: dict) -> bool:
    """不依赖 request 的首片段验活：Range 取 2KB，4xx/错误页/空体判死。"""
    try:
        cli = _self_or(app.state.ext, None, url)
        req = cli.build_request(
            "GET", url, headers={**headers, "Range": _PROBE_RANGE})
        r = await cli.send(req, follow_redirects=True)
        try:
            if r.status_code >= 400:
                return False
            b = b""
            try:
                b = await r.aread()
            except Exception:
                pass
            return bool(b) and b[:1] not in (b"<", b"{", b"[")
        finally:
            try:
                await r.aclose()
            except Exception:
                pass
    except Exception:
        return False


async def _resurrect_start(picked: dict, mg: str) -> str:
    """启动（或复用）按片名的后台回源任务。返回 'running' / 'ok' / 'fail'。"""
    title = (picked.get("title") or "").strip()
    nkey = re.sub(r"[\s\W_]+", "", title.lower())
    if not nkey:
        return "fail"
    if mg and mg in _MEDIA_REDIRECT:
        return "ok"
    if time.time() - _RESURRECT_FAIL.get(nkey, 0) < _RESURRECT_FAIL_TTL:
        return "fail"
    fut = _RESURRECT_FUT.get(nkey)
    if fut is None:
        fut = asyncio.ensure_future(_resurrect_worker(picked, mg, nkey))
        _RESURRECT_FUT[nkey] = fut

        def _drop(_f, k=nkey):
            _RESURRECT_FUT.pop(k, None)
        fut.add_done_callback(_drop)
    if fut.done() and not fut.cancelled():
        return "ok" if fut.result() else "fail"
    return "running"


async def _resurrect_worker(picked: dict, mg: str, nkey: str) -> bool:
    """后台按片名找真正能播的同名记录。两阶段：秒回直链源 → 加固源。"""
    title = (picked.get("title") or "").strip()
    want_idx = int(picked.get("index", 0) or 0)

    def match(b):
        return re.sub(r"[\s\W_]+", "", (b.get("title") or "").lower()) == nkey

    async def evaluate(briefs, direct_only):
        for b in briefs:
            if not match(b):
                continue
            og = b.get("guid")
            if not og:
                continue
            for ln, eps in (b.get("lines") or {}).items():
                if not eps:
                    continue
                ep = store.resolve_episode(og, ln, want_idx)
                if not ep or not ep.get("url"):
                    continue
                cand = dict(ep)
                if direct_only and not re.search(
                        r"\.(m3u8|mp4)(\?|$)", cand["url"], re.I):
                    continue
                # 解析到真实地址（加固源 detail+play），再验首片段
                try:
                    tgt = dict(cand, online_guid=og, kind="title")
                    await _resolve_if_needed(tgt, None)
                    if not tgt.get("url") or tgt.get("guard"):
                        continue
                    hdrs = tgt.get("headers") or {"User-Agent": "Mozilla/5.0"}
                    real = _self_url(tgt["url"])
                    is_hls = bool(tgt.get("m3u8")) or bool(
                        re.search(r"\.m3u8(\?|$)", real.split("?", 1)[0], re.I))
                    seg_url = real
                    if is_hls:
                        cur, seg_url = real, ""
                        for _d in range(3):  # 跟随嵌套 master 取首个分片
                            rr = await _self_or(app.state.ext, None, cur).get(
                                cur, headers=hdrs, timeout=15,
                                follow_redirects=True)
                            txt = rr.text
                            sl = [x.strip() for x in txt.splitlines()
                                  if x.strip() and not x.lstrip().startswith("#")]
                            if not sl:
                                break
                            if _is_media_playlist(txt):
                                seg_url = urllib.parse.urljoin(cur, sl[0])
                                break
                            cur = urllib.parse.urljoin(cur, sl[0])
                        if not seg_url:
                            continue
                    if not await _http_head_ok(seg_url, hdrs):
                        continue
                except Exception:
                    continue
                # 命中：记录可播 og，并补一条可解析线路到该 og（_pick_episode 用）
                if mg:
                    _MEDIA_REDIRECT[mg] = og
                _log.info("内置线路全死，全网回源《%s》-> %s", title, ln)
                return True
        return False

    try:
        briefs = await asyncio.wait_for(
            _aggregate_briefs(title, maxn=10, fast_only=True), timeout=20)
        if await evaluate(briefs, True):
            return True
    except Exception:
        pass
    try:
        briefs = await asyncio.wait_for(
            _aggregate_briefs(title, maxn=10), timeout=30)
        if await evaluate(briefs, False):
            return True
    except Exception:
        pass
    _RESURRECT_FAIL[nkey] = time.time()
    return False



# ===== 完全自动选最快线 =====
_LINE_FAST_TTL = 3600.0         # 本片最快线记忆 1 小时：重播/续播直接复用、免竞速；
                                # 期间该线若取流失败会被标记坏线，remembered 自动失效并换线
_LINE_FAST: dict[str, tuple[float, str]] = {}   # 集 key -> (ts, line)
# 固化 0.2.42 最优基准：竞速并发 4（与已验证最快版本一致）
_RACE_CONCURRENCY = 4


def _episode_key(picked: dict) -> str:
    return f'{picked.get("online_guid", "")}|{int(picked.get("index", 0) or 0)}'


def _remember_fast(picked: dict, line: str, latency: float | None = None) -> None:
    if not line:
        return
    _LINE_FAST[_episode_key(picked)] = (time.time(), line)
    if len(_LINE_FAST) > 1000:
        for k in list(_LINE_FAST)[:500]:
            _LINE_FAST.pop(k, None)
    # 同步给本片预测缓存（海报预热 / 菜单置顶 / 角标共用）
    try:
        linepredict.remember(
            _episode_key(picked), line,
            float(latency) if latency is not None else 0.0)
    except Exception:
        pass


def remembered_fast_line(picked: dict) -> str | None:
    """该集上一次竞速/预热选出的最快线（未过期、且当前未被标记为坏线）。

    优先读 per-title 竞速记忆；没有时回落到海报预热的预测缓存 linepredict。"""
    key = _episode_key(picked)
    rec = _LINE_FAST.get(key)
    if rec:
        ts, line = rec
        if time.time() - ts >= _LINE_FAST_TTL:
            _LINE_FAST.pop(key, None)
        else:
            if _line_is_bad({**picked, "line": line}):
                _LINE_FAST.pop(key, None)
            else:
                return line
    # 海报预热已预测出本片最快线：直接采用（其自身有 30 分钟 TTL）
    pf = linepredict.fastest(key)
    if pf and not _line_is_bad({**picked, "line": pf}):
        _LINE_FAST[key] = (time.time(), pf)
        return pf
    return None


def _fastest_on() -> bool:
    try:
        return bool(config.get().get("line_fastest", True))
    except Exception:
        return True


def _predict_order_lines(cands: list[dict], picked: dict) -> list[dict]:
    """把【本片预热预测】出的最快线提到最前（稳定排序，其余保持原序）。

    不再使用全局源测速排名：源级速度代表不了本片分片 CDN。只有对这部片真实探测
    过的最快线（linepredict）才有置顶资格；未预热的影片不做任何猜测性重排。"""
    fast = linepredict.fastest(_episode_key(picked))
    if not fast:
        return cands
    return sorted(cands, key=lambda c: c.get("line") != fast)


def _race_candidates(picked: dict) -> list[dict]:
    """竞速候选：预测/默认线最前；其余名额优先【直链 m3u8】且【跨资源站取样】，
    坏线排除（除非全坏）。

    关键：不能只取清单前 n 条——实测同一片前 4~6 条可能恰好是此刻 ~2.4s 的慢/死线
    （优酷/暴风/非凡），而 10~500ms 的快线（量子/极速/新狼）排在第 7 条之后，旧逻辑
    根本不让它们进竞速，预算耗尽后回占位。跨源取样 + 直链优先保证快线一定有机会起跑。"""
    allc = _episode_candidates(picked)
    default = store.best_line(picked.get("online_guid", ""))
    fast = remembered_fast_line(picked)
    allc = [c for c in allc if not _line_is_bad(c)] or allc
    try:
        n = int(config.get().get("line_fastest_max", 8))
    except Exception:
        n = 8
    n = max(2, n)
    ordered = _predict_order_lines(allc, picked)

    def _is_direct(c: dict) -> bool:
        return bool(c.get("direct") or c.get("m3u8")) or bool(
            re.search(r"\.m3u8(\?|$)", str(c.get("url") or ""), re.I))

    def _prov(c: dict) -> str:
        return str(c.get("line", "")).split("::", 1)[0]

    def _src_dead(c: dict) -> bool:
        # 源级取流熔断：某资源站取流域名整片不可达时（搜索域可能仍正常），
        # 其所有线路在竞速里沉底，避免每部片都先撞长超时再换线（复刻 0.2.17 稳定性）。
        try:
            sk = sourcehealth.source_key_of(c.get("line"), c)
            return bool(sk) and sourcehealth.is_dead(sk)
        except Exception:
            return False

    def rank(c: dict) -> tuple:
        return (_src_dead(c),
                c["line"] != fast if fast else True,
                c["line"] != default if default else True)

    # 预测线 + 默认线强制保留在最前（但若其源已熔断则不强制置顶，交给死源沉底）
    pinned = sorted(
        [c for c in ordered if ((fast and c["line"] == fast)
          or (default and c["line"] == default)) and not _src_dead(c)],
        key=rank)
    pinned_keys = {id(c) for c in pinned}
    rest = [c for c in ordered if id(c) not in pinned_keys]
    # 剩余名额：健康源在前、直链优先、每源只取一条，尽量覆盖更多源；名额富余再补其余。
    # 关键：熔断源只沉底、绝不排除——健康候选不足 n 时用它们补足，保证竞速总有候选，
    # 避免“源被熔断→候选只剩 1 条且恰好是死链→起播直接失败”。
    picked_list = list(pinned)
    seen = {_prov(c) for c in picked_list}
    rest.sort(key=lambda c: (_src_dead(c), not _is_direct(c)))
    for prefer_direct in (True, False):
        for c in rest:
            if len(picked_list) >= n:
                break
            if id(c) in {id(x) for x in picked_list}:
                continue
            if prefer_direct and not _is_direct(c):
                continue
            prov = _prov(c)
            if prov in seen and prefer_direct:
                continue
            seen.add(prov)
            picked_list.append(c)
    return picked_list[:n]


async def _race_fastest(picked: dict, request: Request) -> dict | None:
    """并行竞速探测候选线路，选首字节延迟最低者（默认高质量线给小幅领先优势）。

    返回胜出的已解析目标（HLS 胜者会再构建播放列表缓存）；全部失败返回 None。"""
    cands = _race_candidates(picked)
    if not cands:
        return None
    default = store.best_line(picked.get("online_guid", ""))
    try:
        # 复刻 v0.2.17：单条探活预算 4s，gather 等全部候选跑完再选最快，不做“总预算
        # 提前截断”。0.2.17 实测秒播且稳——慢/死线各占自己的 4s，快线几十毫秒即返回，
        # 竞速结束后胜者【当场把播放清单建好】，main 紧接着命中缓存一次出真片。
        timeout = float(config.get().get("line_fastest_timeout", 4.0))
        prefer = float(config.get().get("line_fastest_prefer", 0.25))
    except Exception:
        timeout, prefer = 4.0, 0.25
    sem = asyncio.Semaphore(_RACE_CONCURRENCY)

    async def run(cand: dict):
        async with sem:
            # 复刻 v0.2.17：起播竞速只做轻量验活（抓清单 + 2KB 分片头），
            # 不下载 384KB 测吞吐——多候选在慢网下整段探测会把竞速拖到数秒，
            # 这正是新版起播比 0.2.17 慢的根因。吞吐惩罚仅用于海报预热阶段。
            lat = await asyncio.wait_for(
                _probe_latency(cand, request, build_hls=False, measure_seg=False),
                timeout=timeout)
        return cand, lat

    # gather 等全部候选（各自有 4s 上限），用 return_exceptions 吞掉慢/死线异常，
    # 不再到点 cancel——这正是 v0.2.17 “一次竞速选全、胜者当场建清单”的秒播关键。
    results = await asyncio.gather(*[run(c) for c in cands],
                                   return_exceptions=True)
    ok = [r for r in results
          if isinstance(r, tuple) and r[1] is not None]
    for c, _ in ok:
        _LINE_BAD.pop(_line_bad_key(c), None)  # 探活成功，清掉可能的旧坏线标记
    if not ok:
        for c in cands:
            _mark_line_bad(c)
        return None

    def eff(item):
        c, lat = item
        return lat - (prefer if default and c["line"] == default else 0.0)

    winner, wlat = min(ok, key=eff)
    _remember_fast(picked, winner["line"], wlat)
    # 竞速阶段已对所有成功候选做过 Range 2KB 分片头验活（轻量探测），登记到请求级
    # 标记，后续 _verify_rewritten_first_seg 对这些线直接放行，避免重复一次串行 Range
    # 往返（复刻 0.2.17：验活只做一次，不在建清单后再探一遍）。
    try:
        verified = getattr(request.state, "_race_verified", None)
        if verified is None:
            verified = set()
            request.state._race_verified = verified
        for c, _lat in ok:
            if c.get("line"):
                verified.add(c["line"])
    except Exception:
        pass
    # 胜者若是 HLS，构建改写后的播放列表供 main 直接取用；标记为冠军清单，
    # 与海报预建一样享 15min stale 保鲜（下次点同片即使过 120s 也秒回旧清单）。
    if re.search(r"\.m3u8(\?|$)", winner.get("url", "").split("?", 1)[0], re.I):
        mg = getattr(request.state, "_play_mg", "") if hasattr(request, "state") else ""
        if mg:
            await _get_playlist_cached(mg, winner, request, champion=True)
    _log.info("线路竞速: 《%s》%s 选中 %s (%.2fs, %d 候选)",
              picked.get("title"), picked.get("ep_title") or "",
              winner.get("line"), wlat, len(ok))
    return winner


# ===== 海报阶段本片线路轻量预热（linepredict）=====
# 注意：海报探测必须用【独立】信号量，绝不能与播放清单预热(_prewarm_sem)共用——
# 海报预热每部片会长时间(≤3.6s)占许可，翻页时几十部在途会把播放预热饿死，
# 导致 iOS 起播前串行抓到的各线路清单全是冷的、各撞 ~2.4s 预算回占位（不秒播）。
_POSTER_PROBE_SEM: asyncio.Semaphore | None = None


def _poster_probe_sem() -> asyncio.Semaphore:
    global _POSTER_PROBE_SEM
    if _POSTER_PROBE_SEM is None:
        _POSTER_PROBE_SEM = asyncio.Semaphore(3)   # 同时最多 3 部片在探测，避免压源站
    return _POSTER_PROBE_SEM


class _ProbeReq:
    """无用户请求时的轻量垫片：probe/fetch 只用 request.app.state 上的客户端。"""
    class _State:
        pass

    def __init__(self, mg: str = ""):
        self.app = type("A", (), {"state": app.state})()
        self.state = type("S", (), {"_play_mg": mg})()


def schedule_prewarm_title(og: str, index: int = 0) -> None:
    """v0.2.42 按需模式：不为海报/搜索列表后台预热线路。"""
    return None


def warm_catalog_briefs(briefs: list) -> None:
    """海量(catalog)库首屏：把目录片并入 store，随后与热门库同等对待——后台按片名
    全网补全 CMS 线路 + 本片最快线预热并预建冠军清单，用户点进即秒播。

    catalog 片渲染时只活在目录窗口里、尚未进 store，直接调 schedule_prewarm_title 会
    因 get_title_by_guid 为空而静默跳过（实测海量库首屏零预热、每次点击冷竞速 2s、
    前几条慢线占满预算时还会误回占位）。这里先 remember_merged 落库再预热。"""
    try:
        if not briefs or not bool(config.get().get("linepredict_enabled", True)):
            return
        # 批量大小由调用方控制（首屏渲染/后台全量预热各自分批），这里不再硬截断
        items = []
        for b in briefs:
            g = b.get("guid")
            if not g or store.get_title_by_guid(g):
                if g:
                    schedule_prewarm_title(g, 0)
                continue
            items.append(b)
        if items:
            try:
                store.remember_merged(items)
            except Exception:
                pass
        for b in (items or briefs):
            g = b.get("guid")
            if not g:
                continue
            try:
                # 浏览期批量补线默认关闭（避免首屏 18 部片排队跨源搜索拖慢二级菜单）；
                # 起播路径仍会单独补当前影片，线路菜单完整性不受影响。
                if bool(config.get().get("browse_fill_lines_enabled", False)):
                    start_fill_lines(g)        # 后台补齐全网同名 CMS 线路
            except Exception:
                pass
            schedule_prewarm_title(g, 0)   # 用目录片既有线路先预热，补全后再自然更新
    except Exception:
        pass


async def startup_prewarm_hot() -> None:
    """重启后的轻量启动任务（按需模式，不做全量预热）。

    历史教训：全量后台预热（逐片 resolve / 无界翻页拉取）会长期抢占事件循环与
    HTTP 连接池，把海报回源从亚秒拖到几十秒、并引发媒体库加载慢/网络错误。
    现仅在启动后刷新【海量库内存路由】（轻量、必要，决定海量库能否出卡片）；
    所有影片级的探活/建清单一律改为按需：用户浏览到哪、schedule_prewarm_title
    预热到哪，点击时现场竞速，不产生常驻后台重任务。
    """
    try:
        # 2 秒即可：内核 HTTP 服务通常已就绪；再晚用户点开媒体库时就正好撞上
        # 「路由还在建、计数显示 …」的窗口，看起来像加载慢。
        await asyncio.sleep(2)
        if not bool(config.get().get("linepredict_enabled", True)):
            return
        try:
            if catalog.routes_stale():
                await asyncio.wait_for(
                    catalog.refresh_routes(config.enabled_sources()), timeout=90)
                _log.info("startup catalog routes refreshed (on-demand mode)")
            # 预热海量库各分类首页到 dense 缓存：TV/盒子/安卓启动会并发拉取多个媒体库，
            # 未预热时每个 catalog 首页（客户端首屏 page_size=72，约 4 个 CMS 分页）都要
            # 现场跨源深翻（实测 0.9~3.9s），与二级目录冷片搜索争抢事件循环/连接池，把
            # folder 搜索从亚秒拖到 1.5s+ 触发安卓占位。预热 80 条覆盖首屏，库根命中内存。
            async def _warm_one(cat):
                try:
                    if catalog.available(cat):
                        await catalog.get_window(cat, 0, 80)
                except Exception:
                    pass

            try:
                await asyncio.wait_for(
                    asyncio.gather(*[_warm_one(c)
                                     for c, _t, _ in catalogmod.CATALOG_CATEGORIES]),
                    timeout=30)
                _log.info("startup catalog home prewarmed")
            except Exception:
                _log.info("startup catalog home prewarm partial", exc_info=True)
            # 预热 standalone 独立源库首屏窗口：这些库根首次打开要跨四类深翻
            # （1~5s），与二级目录冷片搜索争抢连接池。预热后命中短时缓存，秒回。
            async def _warm_standalone(sid):
                try:
                    if catalog.standalone_available(sid):
                        await catalog.standalone_window(sid, 0, 72)
                except Exception:
                    pass
            try:
                await asyncio.wait_for(
                    asyncio.gather(*[_warm_standalone(s["id"])
                                     for s in standalone_sources_active()]),
                    timeout=30)
                _log.info("startup standalone home prewarmed")
            except Exception:
                _log.info("startup standalone prewarm partial", exc_info=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.info("startup catalog routes warm skipped", exc_info=True)
    except asyncio.CancelledError:
        raise
    except Exception:
        _log.info("startup prewarm skipped", exc_info=True)


async def _prewarm_title_task(og: str, index: int, ekey: str) -> None:
    try:
        try:
            n = max(1, int(config.get().get("linepredict_max_lines", 2) or 2))
        except Exception:
            n = 2
        # 构造一个 picked 壳以复用 target_lines / 候选逻辑
        picked = {"online_guid": og, "index": int(index or 0),
                  "title": (store.get_title_by_guid(og) or {}).get("title", "")}
        targets = store.target_lines(picked)
        # 只预热普通廉价 CMS 直链：排除加固/爬虫/drpy/需按需解析的线
        def _cheap(t: dict) -> bool:
            if t.get("xsrc") or t.get("guard") or t.get("drpy") or t.get("catvod") \
                    or t.get("spider_src") or t.get("resolve") or t.get("redirect"):
                return False
            return bool(t.get("m3u8")) or bool(
                re.search(r"\.m3u8(\?|$)", str(t.get("url") or ""), re.I))
        cheap = [t for t in targets if _cheap(t)]
        # 跨源取候选：每个资源站只取它的第一条廉价线，避免同一源的两条线占满探测名额、
        # 漏掉排序靠后但对本片更快的源（实测极速线排第 10，取前 3 条会完全漏探）。
        # 预算内尽量多覆盖不同源（上限 max_lines+2），仍只打廉价 m3u8、总量很小。
        seen_prov: set[str] = set()
        cands = []
        for t in cheap:
            prov = str(t.get("line", "")).split("::", 1)[0]
            if prov in seen_prov:
                continue
            seen_prov.add(prov)
            cands.append(t)
            if len(cands) >= max(n, 5):
                break
        if not cands:
            return
        # 探速阶段不需要落播放清单缓存；选出冠军后再用带 mg 的垫片把冠军清单建好
        req = _ProbeReq("")
        best = None
        async with _poster_probe_sem():
            async def one(c):
                try:
                    # 后台预热不挡首屏，给比播放竞速更宽的预算以提高命中率
                    lat = await asyncio.wait_for(
                        _probe_latency(c, req, build_hls=False,
                                       measure_seg=True), timeout=2.4)
                    return c, lat
                except Exception:
                    return c, None
            res = await asyncio.gather(*[one(c) for c in cands])
        # 回写源级健康画像：预热阶段的探测成败累积进 sourcehealth，取流整站不可达
        # （搜索域正常但播放 CDN 挂）时能在起播前就熔断、零成本跳过，复刻 0.2.17
        # “快源优先、不被死源拖尾”的稳定性。
        for c, lat in res:
            try:
                sk = sourcehealth.source_key_of(c.get("line"), c)
                if sk:
                    sourcehealth.record(sk, lat is not None, lat or 0.0)
            except Exception:
                pass
        for c, lat in res:
            if lat is not None and (best is None or lat < best[1]):
                best = (c, lat)
        # 只把“够快”的候选记为冠军：否则唯一可探源很慢（实测有 25s）时也会被钉死
        # 成首选，点击即卡/失败。慢于阈值不记预测，让起播时现场竞速在多条线里挑快的。
        if best is not None and best[1] < linepredict.SLOW_SEC:
            linepredict.remember(ekey, best[0]["line"], best[1])
            # 预建冠军线播放清单：点击时 main 直接命中缓存，零上游抓取 = 真秒播。
            # 失败静默（点击竞速仍会兜底）。用独立短预算，避免占住海报探测信号量。
            try:
                build_req = _ProbeReq(og)
                bc = dict(best[0])
                bc["online_guid"] = og
                bc["index"] = int(index or 0)
                await asyncio.wait_for(
                    _get_playlist_cached(og, bc, build_req, champion=True),
                    timeout=5.0)
            except Exception:
                pass
            _log.debug("海报预热: 《%s》选中 %s (%.2fs, %d 候选)",
                       picked.get("title"), best[0].get("line"), best[1], len(cands))
        else:
            _log.debug("海报预热: 《%s》未得到可用线 (%d 候选)",
                       picked.get("title"), len(cands))
    except Exception as e:
        _log.debug("海报预热异常 %s: %r", og, e)
    finally:
        linepredict.clear_inflight(ekey)


async def _try_guard_fallback(picked: dict):
    """块外安全包装：完整版把加固源作为在线播放兜底线路；lite 包剥离了该实现，
    globals 里不存在时返回 None（绝不 NameError）。"""
    fn = globals().get("_guard_playback_fallback")
    if fn is None:
        return None
    try:
        return await fn(picked)
    except Exception:  # noqa: BLE001
        return None


async def _ensure_playable(picked: dict, request: Request,
                           auto: bool = False) -> dict:
    """取流前确保目标可播。

    - auto=True（播放器自动起播，非用户手动切线）且开启最快线：并行竞速选最快线。
    - 否则（用户手动选了某条线）：先探当前线，失败才记忆坏线并故障切换到首个可用线。
    - 以上常规(CMS)线路都拿不到时，若开启「加固源兜底」，用片名在加固源元搜索救活。
    返回应播放的 picked（可能已换成另一线路）。"""
    if not picked or not picked.get("online_guid"):
        return picked
    if auto and _autofail_on() and _fastest_on():
        # ① 该片预热/竞速记忆的最快线：直接复用、零测速（冠军清单已在海报阶段预建）。
        #    即使是慢档也直放——它已是这片当时实测最快的线，且该线首个分片若是慢 CDN，
        #    点击时再跑 2s 竞速只会让用户白等（实测慢档线首片常很快，慢在预热瞬时）。
        #    慢档预测会在下次浏览时后台重探纠正；真正播不动由下面故障切换兜底。
        rf = remembered_fast_line(picked)
        if rf:
            reuse = next((c for c in _episode_candidates(picked)
                          if c.get("line") == rf and not _line_is_bad(c)), None)
            if reuse is not None:
                return reuse
        # ② 首次播放该片：仍做一次本片多线竞速（2s 预算），但候选顺序按全局测速排名
        #    优化——不能无条件直接用全局最快源：源测速用固定样例，代表不了每部片各自的
        #    分片 CDN（实测全局最快的量子在《黑球》首片 2.6s，而暴风只要 0.27s）。
        winner = await _race_fastest(picked, request)
        if winner is not None:
            return winner
        # 竞速全失败：退回常规故障切换（探当前线/换线），其后仍失败再加固兜底
    if not _autofail_on():
        await _resolve_if_needed(picked, request)
        if await _probe_target(picked, request):
            return picked
        return await _try_guard_fallback(picked) or picked
    cur_bad = _line_is_bad(picked)
    if not cur_bad:
        if await _probe_target(picked, request):
            return picked
        _mark_line_bad(picked)
        _log.warning("线路不可用，自动换线: %s 《%s》%s",
                     picked.get("line"), picked.get("title"),
                     picked.get("ep_title"))
    good = await _find_playable(picked, request, skip_current=True)
    if good is not None:
        _log.info("自动切换到可用线路: %s -> %s", picked.get("line"), good.get("line"))
        return good
    # 所有普通线路都失败：加固源作为最后一条播放线路兜底（仅 full、运行时就绪）
    return await _try_guard_fallback(picked) or picked


def _drpy_source_for(picked: dict) -> dict | None:
    """根据剧集 play_from（"drpy-xxx:线路"）找到对应内置 drpy 源。"""
    pf = picked.get("play_from", "")
    sid = pf.split(":", 1)[0] if ":" in pf else pf
    for s in config.all_sources():
        if s.get("drpy") and s.get("id") == sid:
            return s
    return None


async def _resolve_drpy(picked: dict) -> bool:
    """drpyS JS 爬虫：用 Node sidecar 的 playerContent 解析真实播放地址。"""
    vid = picked.get("url", "")
    if not vid:
        return False
    source = _drpy_source_for(picked)
    if not source:
        return False
    try:
        import drpy
        site = providers._drpy_site(source)
        flag = (picked.get("play_from", "").split(":", 1)[1]
                if ":" in picked.get("play_from", "") else "")
        res = await asyncio.to_thread(drpy.play, site, flag, vid)
        url = (res or {}).get("url", "")
        if not url:
            return False
        picked["url"] = url
        picked["drpy"] = False
        h = res.get("header")
        headers = json.loads(h) if isinstance(h, str) and h else (h or {})
        picked["headers"] = headers or {"User-Agent": "Mozilla/5.0"}
        path = url.split("?", 1)[0].lower()
        picked["m3u8"] = path.endswith(".m3u8")
        # JS 解出的多为 CDN 直链/m3u8，走正常直链/HLS 代理
        return True
    except Exception:
        return False


async def _resolve_if_needed(picked: dict, request: Request) -> dict:
    """把播放页(/share/<id>)或 302 跳转地址解析成真实媒体地址（原地更新）。"""
    if features.DRPY and picked and picked.get("drpy"):
        await _resolve_drpy(picked)
    if picked and picked.get("redirect"):
        real = await providers.resolve_redirect(
            src_client(request), picked["url"],
            (picked.get("headers") or {}).get("Referer", ""))
        if real:
            picked["url"] = real
            picked["redirect"] = False
            picked["m3u8"] = bool(re.search(r"\.m3u8(\?|$)", real, re.I))
    if picked and picked.get("resolve"):
        real = await providers.resolve_share(
            src_client(request), picked["url"],
            (picked.get("headers") or {}).get("Referer", ""))
        if real:
            picked["url"] = real
            picked["resolve"] = False
    return picked


# ===== 起播速度优化：播放列表短时缓存/预热 =====
# 说明：分辨率（清晰度）探测模块已整体搁置（ffprobe/额外分片占用资源、慢源下不稳定），
# preset 线路菜单只显示线路名、不再追加分辨率；quality.py 仅保留 PNG 伪装分片解包用途。
# 后续有更优的识别方案再行接入。


# 改写后的媒体播放列表短时内存缓存，避免同一集起播/重试反复抓上游。
# 上游地址带时效签名，TTL 取短；只缓存成功结果。
_PLAYLIST_CACHE: dict[str, tuple[float, str]] = {}
_PLAYLIST_TTL = 120.0
# 冠军清单（海报阶段为本片最快线预建）的键集合：享受更长的“保鲜宽限期”。线路预测
# 有效 30 分钟，普通清单 120s 就过期会导致用户浏览后几分钟再点仍冷抓占位；冠军清单在
# 宽限期内即便过期也先回旧清单秒播、后台静默重建（stale-while-revalidate），分片真死
# 仍由首片验活+自动换线兜底。普通清单不受影响。
_CHAMPION_KEYS: set[str] = set()
_PLAYLIST_STALE = 15 * 60.0

# 单飞：同一「集+线路」只允许一次在途抓取，预热与真正取 main 共用同一个 Future
_PLAYLIST_FUT: dict[str, asyncio.Future] = {}
# main 整条“解析+换线+建清单”的在途服务任务（mg|line|index -> Future）：慢源首个
# 请求只等到预算，超时回占位但后台任务继续跑完并写播放列表缓存，后续轮询直接命中。
_MAIN_SERVE_FUT: dict[str, asyncio.Future] = {}
# 仅【慢源】（加固/爬虫/drpy/专有解码，常需十几秒解析）才用短预算先占位；普通
# CMS 直链不用预算、直接等出正片（恢复秒播），只在真正抓不到时才回占位。
def _main_slow_budget() -> float:
    """慢源清单就绪预算（秒），每次读配置。

    原先在模块导入时算好存成常量：管理台改 main_ready_budget 后既不重读，
    值本身也因不在 DEFAULTS 里被 config.save 丢弃 —— 等于永远 2.4。
    """
    try:
        raw = float((config.get() or {}).get("main_ready_budget", 2.4))
    except (TypeError, ValueError):
        raw = 2.4
    return min(max(raw, 0.8), 2.8)
# 社区新版 iOS media/range 专用的真实清单就绪预算；超时只返回占位，
# 不取消 _get_playlist_cached 的共享单飞任务。
_IOS_READY_BUDGET = 2.2


def _is_slow_line(p: dict) -> bool:
    """是否为解析很慢的非标准源（加固/爬虫/drpy/专有解码），需先占位后台自愈。
    普通 CMS 直链（暴风/量子等 m3u8）返回 False，走直接秒播。"""
    if not isinstance(p, dict):
        return False
    if p.get("guard") or p.get("spider_src") or p.get("drpy") \
            or p.get("catvod"):
        return True
    if p.get("xsrc"):
        return True
    ln = str(p.get("line") or "")
    return ln.startswith(("guard-", "spider-", "drpy-"))

# 紧凑分片注册表：夸克/UC 转码 HLS 的签名分片 URL 极长（~600 字符，base64 后近千），
# 一部 90 分钟的片子上千分片会撑出 1MB+ 的清单，且每个分片 URL 超长，经外网网关
# （Lucky/nginx/fngateway）容易被长度/缓冲限制拦掉，播放器拿到清单却拉不到分片。
# 故把「清单ID + 序号 → 真实分片URL」留在服务端，清单里只给短 URL（~60 字符）。
_HLS_REG: dict[str, tuple[float, list[str]]] = {}
_HLS_REG_TTL = 3 * 3600.0
_HLS_LONG_URL = 180          # 分片 URL 超过该长度即走紧凑注册表
# [p26] 360 系源的分片 URL 普遍 >180B：阈值 320 时几乎所有分片都进长 URL 清单，
# 播放列表可从 ~30KB 膨胀到 ~259KB，播放器解析明显变慢。降到 180 后改走本地紧凑
# 注册表（短链），清单体积回到正常量级。
_HLS_REG_MAX = 4000


def _hls_reg_put(urls: list[str]) -> str:
    import secrets
    rid = secrets.token_hex(6)
    _HLS_REG[rid] = (time.time(), urls)
    if len(_HLS_REG) > _HLS_REG_MAX:
        for old in sorted(_HLS_REG, key=lambda k: _HLS_REG[k][0])[:len(_HLS_REG) - _HLS_REG_MAX]:
            _HLS_REG.pop(old, None)
    return rid


def _hls_reg_get(rid: str, i: int) -> str:
    ent = _HLS_REG.get(rid)
    if not ent:
        return ""
    ts, urls = ent
    if time.time() - ts > _HLS_REG_TTL:
        _HLS_REG.pop(rid, None)
        return ""
    return urls[i] if 0 <= i < len(urls) else ""

# 哨兵：该线路解析后实为 mp4 直链（非 HLS），调用方应 302 到 direct
_NOT_HLS = object()


def _playlist_cache_key(picked: dict) -> str:
    return f'{picked.get("online_guid","")}|{picked.get("line","")}|{int(picked.get("index",0) or 0)}'


def _custom_hls_skip_ranges(picked: dict) -> list[tuple[float, float]] | None:
    """仅用户显式开启的 middle 清单跳过；默认 None，保持既有播放语义。"""
    og = picked.get("online_guid")
    if not og or picked.get("t4"):
        return None
    import skip_marks as _sm
    return _sm.hls_ranges(season_guid(og, int(picked.get("season") or 1)))


def _inject_hls_start(body: str, picked: dict) -> str:
    """给点播清单注入 #EXT-X-START，让原生 HLS 播放器（App/TV）从续播点起播。

    Web 的 hls.js 用 JS startPosition 定位，但 Flutter 原生播放器（ExoPlayer/
    AVPlayer）不读 JS，只认 HLS 标准的 EXT-X-START。本地文件靠 Range seek 续播
    正常，在线 HLS 没有该标签就会从头播。仅对带 ENDLIST 的点播 VOD 注入，直播
    不加；同一清单只注入一次。失败原样返回，不影响播放。
    """
    try:
        if not body or "#EXT-X-START" in body or "#EXT-X-ENDLIST" not in body:
            return body
        eg = picked.get("ep_guid")
        if not eg:
            return body
        rec = history.get(eg)
        ts = int(float((rec or {}).get("ts") or 0))
        if ts <= 0:
            return body
        # PRECISE=YES 要求精确从该偏移起播；TIME-OFFSET 为正表示距片头秒数
        tag = f"#EXT-X-START:TIME-OFFSET={ts},PRECISE=YES\n"
        lines = body.split("\n")
        # 插在 #EXTM3U 之后、其它标签之前（HLS 规范允许在媒体清单任意位置）
        if lines and lines[0].strip() == "#EXTM3U":
            return "\n".join([lines[0], tag.rstrip("\n")] + lines[1:])
        return tag + body
    except Exception:  # noqa: BLE001  注入失败不得影响清单可用性
        return body


async def _build_playlist_body(mg: str, picked: dict, request: Request):
    """抓取该线路的上游媒体列表，并把分片改写为经本代理的绝对地址。
    返回 (body_text, base_url)；失败返回 (None, None)。"""
    headers = picked["headers"]
    was_redirect = bool(picked.get("redirect"))
    await _resolve_if_needed(picked, request)
    src_url = _self_url(picked["url"])
    text = cur = None

    # 普通在线线路（公开版唯一路径）：解析后若其实是 mp4 直链（wrapper 预判为 HLS 时
    # 的兜底），交由调用方 302；否则抓取上游媒体列表。
    if not re.search(r"\.m3u8(\?|$)", src_url, re.I) \
            and re.search(r"\.mp4(\?|$)", src_url, re.I):
        return _NOT_HLS, None
    # 网盘转码档已在上面的 pan 分支抓好绝对化清单，勿再回环抓取覆盖
    if text is None:
        text, cur = await _fetch_playlist(request, src_url, headers)
    # 跳转型源站极慢且间歇抖动：解析后的真实地址抓取失败时，对原始跳转地址
    # 强制重新解析一次再抓，避免整列表 502。
    if text is None and was_redirect:
        from store import store as _store
        og = picked.get("online_guid")
        raw = _store.get_title_by_guid(og) if og else None
        jump = None
        if raw:
            for _ln, eps in (raw.get("lines") or {}).items():
                for e in eps:
                    if e.get("redirect"):
                        jump = e.get("url")
                        break
                if jump:
                    break
        if jump:
            fresh = await providers.resolve_redirect(
                src_client(request), jump, (headers or {}).get("Referer", ""))
            if fresh:
                text, cur = await _fetch_playlist(request, fresh, headers)
                if text is not None:
                    picked["url"] = fresh
    if text is None:
        return None, None

    # v0.2.42：清单去广告只跑本地规则，不在起播关键路径读取分片 SPS 指纹。
    try:
        import adfilter as _adfilter
        if _adfilter.enabled():
            text, _ad_removed = _adfilter.filter_hls(
                text, cur or src_url,
                skip_ranges=_custom_hls_skip_ranges(picked))
            # [p21] 去广告留痕：便于确认某条线路到底删了几段（广告）以及是否误删
            if _ad_removed:
                _log.info("hls adfilter: %s line=%s 去掉 %d 段",
                          picked.get("online_guid", ""),
                          picked.get("line", ""), _ad_removed)
    except Exception:
        _log.info("hls adfilter failed", exc_info=True)

    sel_qs = ""
    if picked.get("line"):
        sel_qs = f'line={urllib.parse.quote(picked["line"])}&index={picked["index"]}'

    # AES-128 加密 HLS：部分移动/TV 原生播放器拉到密钥后无法正确解密（报 http error）。
    # 在服务端取一次密钥，改写每个分片的 IV/密钥参数，由 /seg 统一解密后回传纯 TS，
    # 并从输出列表删除 EXT-X-KEY，彻底规避端侧 AES 兼容差异。
    decrypt_key: bytes | None = None
    explicit_iv: bytes | None = None
    key_marker = next((ln for ln in text.splitlines()
                       if ln.strip().startswith("#EXT-X-KEY")
                       and "METHOD=AES-128" in ln), "")
    if key_marker:
        try:
            import quality as _quality
            parsed = await _quality._parse_hls_key(
                src_client(request), text, cur, headers)
            if parsed:
                decrypt_key, explicit_iv = parsed
        except Exception:
            decrypt_key = None

    media_seq = 0
    mm = re.search(r"#EXT-X-MEDIA-SEQUENCE:\s*(\d+)", text)
    if mm:
        media_seq = int(mm.group(1))
    seg_index = 0
    out_lines = []

    # 先收集所有分片绝对地址（与下方输出顺序一致：URI 标签按出现序，分片行按出现序）
    seg_urls: list[str] = []
    for raw0 in text.splitlines():
        ln0 = raw0.strip()
        if ln0.startswith("#"):
            if ln0.startswith("#EXT-X-MAP") or ln0.startswith("#EXT-X-KEY"):
                m0 = re.search(r'URI="([^"]+)"', ln0, re.I)
                if m0:
                    seg_urls.append(urllib.parse.urljoin(cur, m0.group(1)))
        elif ln0:
            seg_urls.append(urllib.parse.urljoin(cur, ln0))
    # 任一地址过长即整表走紧凑注册表（同表统一，避免混用）
    use_compact = any(len(u) > _HLS_LONG_URL for u in seg_urls)
    compact_rid = _hls_reg_put(seg_urls) if use_compact else ""

    # 混合直连：仅普通 CMS 的无加密、无广告、非紧凑 HLS 才考虑让播放端直连源站分片；
    # AES 解密(decrypt_key)/去广告命中/紧凑表/网盘/解析/加固/T4 等特殊线一律保持中转。
    direct_segments = False
    direct_segment_urls: list[str] = []
    if _direct_play_on() and not use_compact and decrypt_key is None \
            and not _ad_removed and seg_urls and not any(
                picked.get(k) for k in ("pan", "xsrc", "catvod",
                                        "guard", "drpy", "t4")):
        try:
            if await _direct_eligible(src_client(request), seg_urls[0]):
                direct_segments = True
                direct_segment_urls = seg_urls
                _log.info("直连生效 media=%s line=%s host=%s",
                          mg, picked.get("line", ""),
                          urllib.parse.urlsplit(seg_urls[0]).netloc)
        except Exception:
            direct_segments = False

    def seg_decrypt_qs() -> str:
        iv = explicit_iv if explicit_iv is not None else (
            (media_seq + seg_index).to_bytes(16, "big"))
        return f"dec=1&k={b64e(decrypt_key.hex())}&iv={b64e(iv.hex())}"

    compact_i = 0
    # 直连模式下按出现顺序消费已绝对化的源站地址（与 seg_urls 收集顺序一致）。
    direct_iter = iter(direct_segment_urls) if direct_segments else None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-KEY") and decrypt_key is not None:
            # 服务端已解密：客户端无需也不能再拿到密钥标签
            continue
        if line.startswith("#EXT-X-MAP") or \
                (line.startswith("#EXT-X-KEY") and 'URI="' in line):
            def repl(m):
                nonlocal compact_i
                uri = m.group(1)
                if direct_iter is not None:
                    src_abs = next(direct_iter, None)
                    if src_abs:
                        return f'URI="{src_abs}"'
                if compact_rid:
                    ref = f"hls?r={compact_rid}&i={compact_i}"
                else:
                    ref = _seg_url(mg, urllib.parse.urljoin(cur, uri), sel_qs)
                compact_i += 1
                return f'URI="{ref}"'
            raw = re.sub(r'URI="([^"]+)"', repl, line, flags=re.I)
            out_lines.append(raw)
        elif line.startswith("#") or not line:
            out_lines.append(raw)
        else:
            if direct_iter is not None:
                src_abs = next(direct_iter, None)
                if src_abs:
                    out_lines.append(src_abs)
                    seg_index += 1
                    continue
            if compact_rid:
                out_lines.append(
                    f"hls?r={compact_rid}&i={compact_i}")
                compact_i += 1
            else:
                if decrypt_key is not None:
                    parts = [p for p in (sel_qs, seg_decrypt_qs()) if p]
                    extra = "&".join(parts)
                else:
                    extra = sel_qs
                out_lines.append(_seg_url(mg, urllib.parse.urljoin(cur, line), extra))
            seg_index += 1
    _body = "\n".join(out_lines) + "\n"
    return _inject_hls_start(_body, picked), cur


async def _get_playlist_cached(mg: str, picked: dict, request: Request,
                               *, champion: bool = False):
    """取改写后的播放列表（内存缓存 + 单飞）。返回文本或 None。
    若该集/线路已有在途抓取（点击时预热启动），直接等同一个结果，不重复请求上游。

    champion=True：这是海报阶段预建的本片冠军清单。登记进 _CHAMPION_KEYS 享长保鲜：
    超过普通 TTL 但仍在 _PLAYLIST_STALE 宽限期内时，立即返回旧清单并后台静默重建
    （stale-while-revalidate），保证用户在 30 分钟预测有效期内点开都秒播。"""
    key = _playlist_cache_key(picked)
    if champion:
        _CHAMPION_KEYS.add(key)
    now = time.time()
    hit = _PLAYLIST_CACHE.get(key)
    if hit:
        age = now - hit[0]
        if age < _PLAYLIST_TTL:
            return hit[1]
        # 冠军清单过期但仍在宽限期：回旧清单秒播，后台静默重建（单飞、非阻塞）
        if key in _CHAMPION_KEYS and age < _PLAYLIST_STALE and key not in _PLAYLIST_REBUILD:
            _refresh_playlist(key, mg, picked, request)
            if hit[1] and _playlist_has_segment(hit[1]):
                return hit[1]
    fut = _PLAYLIST_FUT.get(key)
    if fut is None:
        fut = asyncio.get_event_loop().create_future()
        _PLAYLIST_FUT[key] = fut

        async def produce():
            try:
                body, _base = await _build_playlist_body(mg, picked, request)
                if body is not None and body is not _NOT_HLS:
                    _PLAYLIST_CACHE[key] = (time.time(), body)
                    if champion:
                        _CHAMPION_KEYS.add(key)
                    if len(_PLAYLIST_CACHE) > 600:
                        # 淘汰最旧条目，但保护冠军清单（它们支撑首屏秒播）
                        for k in list(_PLAYLIST_CACHE):
                            if k not in _CHAMPION_KEYS:
                                _PLAYLIST_CACHE.pop(k, None)
                                _CHAMPION_KEYS.discard(k)
                            if len(_PLAYLIST_CACHE) <= 450:
                                break
                if not fut.done():
                    fut.set_result(body)
            except Exception as exc:
                if not fut.done():
                    fut.set_result(None)
                _log.info("playlist build failed: %s", exc)
            finally:
                _PLAYLIST_FUT.pop(key, None)

        asyncio.create_task(produce())
    return await fut


# 冠军清单过期后的后台重建任务（单飞，与首请求路径的 _PLAYLIST_FUT 分开）
_PLAYLIST_REBUILD: dict[str, asyncio.Task] = {}


def _refresh_playlist(key: str, mg: str, picked: dict, request: Request) -> None:
    if key in _PLAYLIST_REBUILD:
        return
    async def _do():
        try:
            body, _base = await _build_playlist_body(mg, picked, request)
            if body is not None and body is not _NOT_HLS \
                    and _playlist_has_segment(body):
                _PLAYLIST_CACHE[key] = (time.time(), body)
        except Exception:
            pass
        finally:
            _PLAYLIST_REBUILD.pop(key, None)
    try:
        _PLAYLIST_REBUILD[key] = asyncio.create_task(_do())
    except RuntimeError:
        pass


def _warm_playlist(mg: str, picked: dict, request: Request) -> None:
    """点击播放时后台预热默认线路播放列表（单飞，真正取 main 时并入同一任务）。"""
    if picked.get("t4"):
        return
    key = _playlist_cache_key(picked)
    hit = _PLAYLIST_CACHE.get(key)
    if hit and time.time() - hit[0] < _PLAYLIST_TTL:
        return
    if key in _PLAYLIST_FUT:
        return  # 已在途
    asyncio.create_task(_get_playlist_cached(mg, picked, request))


def _ios_prepare_playlist(mg: str, target: dict, request: Request) -> bool:
    """社区新版策略：详情/取流只启动当前线单飞，不增加候选、不等待。"""
    if _client_of(request).kind != clientmod.IOS or not target or target.get("t4"):
        return False
    _wrapper, is_hls = _guess_wrapper(target)
    if not is_hls:
        return False
    try:
        _warm_playlist(mg, target, request)
        return True
    except Exception as exc:
        _log.debug("iOS playlist prewarm failed: %s", exc)
        return False


async def _ios_stream_playlist_meta(mg: str, target: dict, request: Request) -> dict:
    """只读已就绪的共享清单；pending/失败立即返回，绝不在 stream 等待上游。

    与社区 get_playlist_meta 一致。2.2s 就绪窗口只存在于
    iOS media/range → preset(from=mr) → main(ph=1)。
    """
    if not _ios_prepare_playlist(mg, target, request):
        return {}
    key = _playlist_cache_key(target)
    now = time.time()
    body = None
    hit = _PLAYLIST_CACHE.get(key)
    if hit and now - hit[0] < _PLAYLIST_TTL:
        body = hit[1]
    else:
        # _PLAYLIST_FUT 直接保存 asyncio.Future，不是 (timestamp, future)。
        fut = _PLAYLIST_FUT.get(key)
        if fut is not None and fut.done() and not fut.cancelled():
            try:
                body = fut.result()
            except Exception:
                body = None
    if isinstance(body, (bytes, bytearray)):
        text = bytes(body).decode("utf-8-sig", "replace")
    elif isinstance(body, str):
        text = body
    else:
        return {}
    if not _playlist_has_segment(text):
        return {}
    duration = int(sum(float(v) for v in
                       re.findall(r"#EXTINF:([\d.]+)", text)))
    return {"duration": max(1, duration)} if duration > 0 else {}


# preset 菜单预热线：飞牛播放器拿到多线路 master 后，会在【起播前】对每条变体串行预取
# 一次 main（冷清单每条要真打上游 150~300ms，20 条串行累计 4~25s，表现为“起播慢”，
# 实测 play/play 到首个分片被拖到 4.7s）。preset 返回前并发后台预热所有普通 CMS 线
# （单飞、有缓存即跳过），播放器随后逐条预取 main 时直接命中内存缓存，把串行等待摊平
# 成一次并发耗时。【起播线（第一个变体）不限并发、最先预热】，保证它在播放器第一次取
# main 前尽量就绪；其余菜单变体限并发预热，避免一次压垮源站。网盘/加固/爬虫等需
# 按需解析的贵线不预热（只有用户手切才解析）。
_PREWARM_MAX = 24
_PREWARM_SEM: "asyncio.Semaphore | None" = None


def _prewarm_sem() -> "asyncio.Semaphore":
    global _PREWARM_SEM
    if _PREWARM_SEM is None:
        # App/Flutter 会串行预取 master 里每条变体的 main，一部片可达 ~18 条线；
        # 并发过小会让排后面的慢线在播放器拉到时还没建完（实测 6 并发时末位慢线
        # 仍冷抓 2s+）。清单抓取本身很轻，放宽到 12 让全线路在 App 跳转窗口内建热。
        _PREWARM_SEM = asyncio.Semaphore(12)
    return _PREWARM_SEM


def _warm_preset_lines(mg: str, targets: list[dict], request: Request) -> None:
    """v0.2.42 按需模式：不在后台为所有线路预建清单。"""
    return None


def _ios_playlist_absolute_uris(body: bytes, request: Request) -> bytes:
    """仅 iOS：把清单内本代理的分片/变体/URI 属性改写成当前外部 origin 的绝对地址。

    新版 fncache 会把清单缓存到本地（文件或本地代理）再交给 AVPlayer，根相对
    `/v/media/online/seg/...` 随之失去远端 HTTP base，被解析成本地路径，于是一个
    分片都不发（实测 preset 200 后零 seg）。社区 fork 也曾用绝对地址修此问题
    （6d792c3），后因丢端口回退相对——但回退重新引入了该 bug。这里用请求自身的
    Host/X-Forwarded-Proto（含端口）生成绝对地址，保留短 .ts 路径不变。
    共享缓存仍是规范根相对正文；已有绝对源站 URL 与非 HTTP scheme 不动。
    """
    try:
        text = body.decode("utf-8")
    except Exception:
        return body
    if not text.lstrip("\ufeff").startswith("#EXTM3U"):
        return body
    base = _absolute_media_url(request, request.url.path)
    if "://" not in base:
        return body

    def _abs(u: str) -> str:
        if u.startswith("/") and "://" not in u and u.startswith(ONLINE_PREFIX):
            return urllib.parse.urljoin(base, u)
        return u

    out = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            new = _abs(stripped)
            if new != stripped:
                line = line.replace(stripped, new, 1)
        elif 'URI="' in line:
            line = re.sub(r'URI="([^"]+)"',
                          lambda m: 'URI="' + _abs(m.group(1)) + '"', line)
        out.append(line)
    return "".join(out).encode("utf-8")


def _m3u8_resp(body, request: Request, headers: dict = None) -> Response:
    """返回完整 HLS 文本清单；Range 探测不能切成不可解析的字节片段。"""
    if isinstance(body, str):
        body = body.encode("utf-8")
    is_ios = _client_of(request).kind == clientmod.IOS
    if is_ios:
        # 新版 fncache 对长查询分片处理不稳。共享缓存仍保存规范长 URL，
        # 仅把发往 iOS 的响应副本改成本服务短 .ts 路径。
        root = ONLINE_PREFIX + "/"
        path = request.url.path
        if path.startswith(root):
            mg = path[len(root):].split("/", 1)[0]
            if mg:
                # RFC 8216 要求每一行（包括最后一行）以换行结束。
                # 新版 iOS 可能整份拒绝缺少末尾换行的清单，Android通常容忍。
                if (body.startswith((b"#EXTM3U", b"\xef\xbb\xbf#EXTM3U"))
                        and not body.endswith((b"\n", b"\r"))):
                    body += b"\n"
                body = hls_short.shorten_playlist(body, mg, ONLINE_PREFIX)
                # 短 .ts 仍是根相对；fncache 本地缓存会使其失去远端 base。
                # 进一步改写成外部绝对地址，AVPlayer 才会真正发起分片请求。
                body = _ios_playlist_absolute_uris(body, request)
    h = {"Access-Control-Allow-Origin": "*"}
    if headers:
        h.update(headers)
    if is_ios:
        # 社区新版 iOS 适配：no-cache 仍允许 fncache 存储并反复取回清单；
        # 禁止存储并关闭该清单连接，避免复用播放前的缓存状态。
        h["Cache-Control"] = "no-store"
        h["Connection"] = "close"
    # m3u8 是播放指令而非可随机读取的媒体字节。即使 fncache 发 Range，也必须
    # 返回完整 200；二进制 seg/direct/relay 的 Range 由各自响应单独处理。
    for key in list(h):
        if key.lower() in ("content-length", "content-range", "accept-ranges"):
            h.pop(key)
    h["Content-Length"] = str(len(body))
    return Response(body, status_code=200,
                    media_type="application/vnd.apple.mpegurl", headers=h)


@app.api_route(f"{ONLINE_PREFIX}/{{mg}}/preset.m3u8", methods=["GET", "HEAD"])
async def hls_preset(mg: str, request: Request):
    _pl = request.query_params.get("line")
    idx0 = int(request.query_params.get("index", 0) or 0)
    # 完整复刻社区 v0.0.2.16 的 iOS media/range 入口：preset 只是稳定 URL，
    # 实际请求必须改写成 main + ph=1，启用 2.2s 就绪预算；慢源先回可轮询的
    # 占位媒体清单，后台同一单飞继续抓取。只转发原 query 会漏掉这套恢复机制。
    if (_client_of(request).kind == clientmod.IOS
            and request.query_params.get("from") == "mr"):
        scope = dict(request.scope)
        scope["path"] = f"{ONLINE_PREFIX}/{mg}/main.m3u8"
        main_query = {"line": _pl or "", "index": str(idx0), "ph": "1"}
        for key in ("start", "phwait"):
            value = request.query_params.get(key)
            if value:
                main_query[key] = value
        scope["query_string"] = urllib.parse.urlencode(main_query).encode()
        return await hls_main(mg, Request(scope))
    # direct/mp4 取流失败回跳入口：直接给占位 master，不再枚举可能同样失效的线路
    if request.query_params.get("ph") == "1":
        return _placeholder_master_response(idx0, mg, request)
    # 榜单片可能尚未绑定：确保后台绑定任务已启动，但 preset【绝不长时间等待】
    #（搜索最坏 25s，会先撞上客户端~3s 首字节超时，导致连占位都拿不到）。仅极短
    # 等一下，未就绪立刻回占位 master，由 main(phwait) 继续等待并自动切正片。
    _cg = chart_guid_by_media(mg)
    if _cg and not store.resolve_media_guid(mg):
        start_resolve_chart(_cg)
    picked = _pick_episode(mg, request)
    if not picked:
        return _placeholder_master_response(idx0, mg, request)
    # 起播即跳过已知坏线（用户显式选线除外）
    picked = _dodge_known_bad(picked, request)
    # 注意：此处不 await _resolve_if_needed —— preset 只输出线路变体菜单，
    # 播放页/跳转/专有解码延迟到该线路被选中取 main 时再做，避免拖慢首屏。
    # play/play 选定线路后会带 line/index；此时只输出该线路，避免与清晰度菜单重复
    explicit_line = request.query_params.get("line")
    # 普通库片（非榜单、非手动选线）：后台按片名补齐全网同名 CMS 线路，使线路菜单
    # 与热门库一样完整、名称规范。非阻塞，本次先用既有线路秒播，下次取菜单即完整。
    if not explicit_line:
        try:
            _og = picked.get("online_guid") or store.online_guid_by_media(mg)
            if _og:
                start_fill_lines(_og)
        except Exception:
            pass
    if explicit_line:
        # _pick_episode 已按 line/index 解析出该线路完整 target（含
        # redirect/resolve/xsrc 标志）。App/Flutter 起播的 302 总会带显式 line，
        # 若只回这一条，播放器线路菜单就只有当前线、也没有网盘高清线。因此枚举该
        # 片全部 CMS 线路（选中线置顶），与不带 line 时一致；真正解析仍推迟到取
        # 该线 main 时。
        all_t = [t for t in store.target_lines(picked)
                 if t.get("line") != explicit_line]
        targets = [picked] + all_t
    else:
        targets = store.target_lines(picked)
    # 起播速度优先：preset 只枚举候选线路，不在关键路径解析播放页/302/专有解码，
    # 那些动作延迟到该线路真正被选中取 main 时才做。
    hls_targets = []
    # 任何可按需解析的专有直链（网盘 / JS / 加固等）都要进菜单，死活在 main 探测
    _SPECIAL = ("catv" + "od", "dr" + "py", "gu" + "ard")

    def _need_resolve(t: dict) -> bool:
        return bool(t.get("xsrc")) or any(t.get(k) for k in _SPECIAL)

    # 显式指定线路（App/Flutter 经 stream 302 起播）：master 只输出【该选中线】单变体
    # ，复刻 v0.2.17。否则 iOS 原生播放器会按 master 里的变体顺序
    # 串行预取每一条 main.m3u8，慢线(2.5~6s/条)累计成“加载半天”。App 的线路切换菜单
    # 来自 stream/play 的 qualities，用户切线时会带新 line 重新请求，不依赖这里多变体；
    # 其余线路仍由下方 _warm_preset_lines 在后台并发建热，切线时命中缓存。
    _explicit_all = targets
    # 自动起播标记：stream 302 / play_link 会带 auto=1（即使同时带默认 line）。
    _auto_start = request.query_params.get("auto") == "1"
    if explicit_line:
        if _auto_start:
            # 四端统一“起播瞬间走本片最快线”：单变体优先选海报预热/竞速冠军线
            # （已预建清单→秒播）；无冠军时回落到 302 给的默认线。仍只输出单变体，
            # 避免 iOS/TV 串行预取所有变体。
            _fast = remembered_fast_line(picked)
            _sel = None
            if _fast:
                _sel = next((t for t in targets if t.get("line") == _fast
                             and not _line_is_bad(t)), None)
            if _sel is None:
                _sel = next((t for t in targets if t.get("line") == explicit_line),
                            picked)
        else:
            _sel = next((t for t in targets if t.get("line") == explicit_line), picked)
        targets = [_sel]
    for t in targets:
        if t.get("m3u8") or re.search(r"\.(m3u8|mp4)(\?|$)", t.get("url", ""), re.I) \
                or t.get("resolve") or t.get("redirect") or _need_resolve(t):
            hls_targets.append(t)
    if not hls_targets:
        return _placeholder_master_response(idx0, mg, request)
    # 显式线单变体时，仍在后台并发预热该片全部普通 CMS 线（供线路菜单切线秒切），
    # 但不把它们写进本次 master，避免播放器串行预取拖慢首帧。
    if explicit_line:
        _warm_all = []
        for t in _explicit_all:
            if (t.get("m3u8") or re.search(r"\.m3u8(\?|$)", str(t.get("url") or ""), re.I)) \
                    and not t.get("xsrc") \
                    and not any(t.get(k) for k in _SPECIAL) \
                    and t.get("line") != explicit_line:
                _warm_all.append(t)
        if _warm_all:
            _warm_preset_lines(mg, _warm_all[:_PREWARM_MAX], request)

    # 分辨率探测模块已搁置：线路菜单只显示线路名，不追加分辨率标签。
    idx = int(picked.get("index", 0) or 0)

    # 自动起播：无 line（网页）或带 auto=1（App/TV/iOS 的 302/play_link）。
    # 用户从线路菜单手切（有 line 且无 auto=1）不算自动，严格尊重所选线。
    auto_mode = _fastest_on() and ((not explicit_line) or _auto_start)

    # 只按【本片预测/竞速出的最快线】置顶；没有本片数据时保持来源顺序，绝不拿全局
    # 源排名做猜测性重排（源级速度代表不了本片分片 CDN）。
    if auto_mode:
        fast = remembered_fast_line(picked)

        def _auto_key(t):
            return 0 if (fast and t["line"] == fast) else 1
        hls_targets.sort(key=_auto_key)

    def variant_uri(t: dict, is_auto_first: bool = False) -> str:
        q = {"index": idx, "line": t["line"]}
        if is_auto_first:
            q["auto"] = "1"
        # 保持 v1.1.0 已验证的 master 相对变体契约，由播放器基于 preset URL
        # 解析到同目录 main；不要再按客户端改写成另一种路径形状。
        return "main.m3u8?" + urllib.parse.urlencode(q)

    # 起播前并发后台预热最可能起播的若干普通 CMS 线，摊平播放器对各变体串行预取
    # main 的累计冷抓耗时（实测无预热时 20 条串行 4s+，是“起播慢”的主因）。
    _warm_preset_lines(mg, hls_targets, request)

    if len(hls_targets) == 1:
        # 单线路：同样带 NAME，飞牛播放器才会在“线路”菜单里显示这一条；否则菜单为空。
        _only = hls_targets[0]
        _oname = _line_display_name(_only).replace('"', '')
        master = ("#EXTM3U\n#EXT-X-VERSION:3\n"
                  f'#EXT-X-STREAM-INF:BANDWIDTH=2000000,PROGRAM-ID=1,NAME="{_oname}"\n'
                  f"{variant_uri(_only, auto_mode)}\n")
    else:
        # 多线路：无 RESOLUTION 的变体，飞牛 HLS 播放器呈现为可切换「线路」
        out = ["#EXTM3U", "#EXT-X-VERSION:3"]
        # 普通 CMS 线给递增码率并避开 1。
        for i, t in enumerate(hls_targets):
            name = _line_display_name(t)
            bw = 1_000_000 + i * 100_000
            # NAME 供支持的播放器显示线路名；BANDWIDTH 差异化避免变体被合并
            out.append(f'#EXT-X-STREAM-INF:BANDWIDTH={bw},'
                       f'PROGRAM-ID=1,NAME="{name}"')
            # 仅首个（自动起播）变体带 auto=1
            out.append(variant_uri(t, auto_mode and i == 0))
        master = "\n".join(out) + "\n"
    return _m3u8_resp(master, request)


_PROVIDER_CN = {
    "baofeng": "暴风", "ffzy": "非凡", "lzi": "量子", "wujin": "无尽",
    "youku": "优酷", "guangsu": "光速", "ruyi": "如意", "jisu": "极速",
    "xinlang": "新狼", "dytt": "电影天堂", "s360": "360",
}
_GROUP_CN = {"m3u8": "主线路", "yun": "云播", "ff": "非凡", "uk": "优酷",
             "gs": "光速", "bf": "暴风", "lz": "量子"}


def _provider_display(provider: str) -> str:
    """资源站 id → 播放器里显示的名字。

    优先用用户在资源站里设置的名称（自定义源 id 形如 custom_xxxx，否则会直接
    露出技术 id，见 issue #6），再回退内置中文名表，最后才用原始 id。"""
    try:
        s = next((x for x in config.all_sources() if x.get("id") == provider), None)
        if s and str(s.get("name") or "").strip():
            return str(s["name"]).strip()
    except Exception:
        pass
    return _PROVIDER_CN.get(provider, provider)


def _friendly_line(key: str) -> str:
    """把 'provider::组名' 转成好认的线路名，如 baofeng::bfzym3u8 -> 暴风。"""
    provider, _, group = key.partition("::")
    pcn = _provider_display(provider)
    if not group:
        return pcn
    if group in _GROUP_CN:
        return f"{pcn}·{_GROUP_CN[group]}"
    # guard-/spider-/drpy- 等技术源：组名常是中文（如 🐻剧圈┃多线），取 ┃| 前可读部分
    if re.match(r"(guard|spider|drpy)-", provider, re.I):
        nice = re.sub(r"[┃|].*$", "", group).strip()
        nice = re.sub(r"^[\s\U0001F000-\U0001FAFF☀-➿]+", "", nice)
        if nice and not re.fullmatch(r"[A-Za-z0-9_-]+", nice):
            return nice
    stem = group
    for suf in ("zym3u8", "m3u8", "yun"):
        if stem.endswith(suf):
            stem = stem[:-len(suf)]
            break
    stem = stem.upper() if stem.isascii() and stem else ""
    return f"{pcn}·{stem}" if stem else pcn


def _line_display_name(t: dict) -> str:
    """播放器线路菜单显示名：统一走友好名称（去掉技术源前缀/装饰）。"""
    return _friendly_line(t.get("line", ""))


def _is_media_playlist(text: str) -> bool:
    return "#EXTINF" in text or "#EXT-X-TARGETDURATION" in text


def _playlist_has_segment(text: str) -> bool:
    """改写后的媒体清单是否真的含至少一条可播分片/子清单 URI。

    上游冷启动可能回 200 但体为空、只有 #EXT 头、是 JSON 错误页或广告过滤后
    不剩任何分片——这种“200 空清单”会让播放器无分片可拉、直接判播放失败。"""
    if not text or not _is_media_playlist(text):
        return False
    for raw in text.splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            return True
    return False


def _first_variant(text: str, base: str) -> str | None:
    """从 master 播放列表里取第一个变体（子 m3u8）的绝对地址。"""
    uri = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        uri = s
        break
    if not uri:
        return None
    return urllib.parse.urljoin(base, uri)


async def _fetch_playlist(request: Request, url: str, headers: dict,
                          tries: int = 3, timeout: float = 15.0):
    """抓取并跟随嵌套 master，返回最终媒体列表文本与其基准 URL。失败返回 (None,url)。"""
    # 网盘播放代理首次需转存+实时换链，给更宽裕的超时
    if "/v/api/ext/pan/" in url and timeout <= 15.0:
        timeout = 45.0
    cur, text = url, None
    for _ in range(4):
        try:
            r = await ext_get_retry(request, cur, headers, tries=tries, timeout=15.0)
        except Exception:
            return None, cur
        if r.status_code != 200:
            return None, cur
        text = r.text
        if _is_media_playlist(text):
            break
        nxt = _first_variant(text, cur)
        if not nxt or nxt == cur:
            break
        cur = nxt
    return text, cur


def _cached_sibling_playlist(picked: dict, *, prefer: str | None = None):
    """同片同集已预建好的【真实】播放清单（不现场抓上游）。

    自动起播时，点击 URL 携带的 auto=1 线可能与后台补线后重新选出的冠军线名字不一致
    （catalog 片目录首屏用不带源前缀的线名，补线聚合后变成 源::线），导致按精确键
    取清单 miss、白等 2.4s 冷抓甚至回占位。这里允许在【同一片同一集】范围内复用任一
    仍新鲜、确有分片的清单先秒播，线路菜单里各线仍可手动切。prefer 给定时优先它。
    仅用于 auto 起播，不影响用户显式选线。"""
    og = picked.get("online_guid", "")
    idx = int(picked.get("index", 0) or 0)
    if not og:
        return None
    now = time.time()
    prefix = f"{og}|"
    suffix = f"|{idx}"
    best = None
    pref = None
    for key, (ts, body) in list(_PLAYLIST_CACHE.items()):
        if not key.startswith(prefix) or not key.endswith(suffix):
            continue
        if now - ts >= _PLAYLIST_TTL:
            continue
        if body is None or body is _NOT_HLS or not _playlist_has_segment(body):
            continue
        if "_placeholder/" in body[:400]:
            continue
        line = key[len(prefix):-len(suffix)] if len(key) > len(prefix) + len(suffix) else ""
        if prefer and line == prefer:
            pref = body
        elif best is None:
            best = body
    return pref if pref is not None else best


@app.get(f"{ONLINE_PREFIX}/{{mg}}/main.m3u8")
async def hls_main(mg: str, request: Request):
    return await _hls_main_impl(mg, request)


async def _hls_main_impl(mg: str, request: Request):
    phwait = request.query_params.get("phwait") == "1"
    picked = None
    _req_t0 = time.time()
    # 首次 main 的总预算（低于客户端 ~3s 起播超时）：榜单【绑定等待】也必须算进这个
    # 总预算，否则冷榜单片“绑定等待 + 抓清单”两段叠加会顶过 3s（实测 3.3~3.6s），
    # 客户端在首个 main 返回前就判超时；海量库已绑定无此段故秒播。绑定没完成先回
    # 直播式占位（200），后台单飞继续绑定，播放器按短占位分片快速重拉 main 即转正。
    def _budget_left(floor: float = 0.6) -> float:
        return max(floor, _main_slow_budget() - (time.time() - _req_t0))

    # 占位自修复通道：preset 尚未拿到任何线路时让播放器进入占位，本端点负责等待
    # 后台绑定/找线；期间一律回占位 HLS（200），绝不返回 4xx/5xx 锁死菜单。
    if phwait:
        og = chart_guid_by_media(mg)
        # mg 本身是 chart guid（媒体库直进）时，绑定记录挂在其 media guid 上
        mg_eff = media_guid(og) if (og and og == mg) else mg
        already = store.resolve_media_guid(mg) or (
            og and og == mg and store.resolve_media_guid(mg_eff))
        if og and not already:
            # 播放页即时绑定：不限流（信号量只限制浏览预取）。冷却已过即重新解析：
            # 快源未命中 45s 后可重试（慢源可能已就绪），dead(全无源) 10 分钟后再试。
            force = _chart_cooldown_left(og) <= 0
            start_resolve_chart(og, force=force)
            # 复刻 v0.2.17：普通榜单片这里【同步等绑定完成】（其内部聚合有 25s 上限，
            # 外层用 8s 硬顶仅防永久挂死），不再用 2.4s 提前回占位——绑定后紧接着的
            # 竞速+建清单一次返回真片，正是 0.2.17 秒播体验的来源。
            try:
                await asyncio.wait_for(resolve_chart(og, force=force), timeout=8.0)
            except Exception:
                pass
        if not (_pick_episode(mg, request)
                or (og == mg and _pick_episode(mg_eff, request))):
            # 非榜单片也给一次后台按片名找线机会（由 preset/点击侧已触发则复用）。
            # 始终回【直播式】占位（无 ENDLIST，播放器持续重拉不报错）。
            return _placeholder_playlist_response(mg, request=request)
        # 已绑定：落入正常流程（继续按下面的 query 决定线路；phwait 不指定具体线，
        # 走默认/竞速），播放真实清单。

    explicit_line = request.query_params.get("line")

    failed_g = await _await_pending_chart(mg)
    if not picked:
        picked = _pick_episode(mg, request)
    if not picked:
        # v0.2.42：普通 main 不再用无限占位掩盖“未找到片源”；
        # 只有显式 phwait 的准备通道保留占位。
        if failed_g:
            return Response("暂无可用在线片源", status_code=503)
        return Response("not found", status_code=404)

    # 线路健康探测 + 自动选最快线
    explicit_line = request.query_params.get("line")
    # v0.2.42：只有网页自动起播（无显式 line）才竞速；App/iOS 经 media_range
    # 带来默认 line + auto=1 时直接用该线，不再为每条候选等待 gather 完成。
    auto_play = request.query_params.get("auto") == "1" and not explicit_line
    request.state._play_mg = mg  # 供探测复用播放列表构建、填充缓存


    # 起播即跳过已知坏线（用户显式选线除外），避免无谓探测延迟
    picked = _dodge_known_bad(picked, request)

    # 社区 v0.0.2.16 的 iOS from=mr 完整路径：只给真实清单 2.2s 就绪预算。
    # stream/list、stream 和 media/range 已启动的同一 _PLAYLIST_FUT 会被复用；
    # 超时绝不取消它，而是返回占位媒体清单，让 fncache/播放器继续轮询。
    if (request.query_params.get("ph") == "1"
            and _client_of(request).kind == clientmod.IOS):
        _warm_playlist(mg, picked, request)
        try:
            body = await asyncio.wait_for(
                asyncio.shield(_get_playlist_cached(mg, picked, request)),
                timeout=_IOS_READY_BUDGET)
        except asyncio.TimeoutError:
            return _placeholder_playlist_response(mg, request=request)
        except Exception:
            body = None
        if (body is not None and body is not _NOT_HLS
                and _playlist_has_segment(body)):
            return _m3u8_resp(body, request, {"Cache-Control": "no-cache"})

    async def _serve_normal(_p: dict):
        # 【自动起播秒播快路径】auto 起播时，先看本片本片是否已有预建好的真实清单：
        # 优先用预测/竞速冠军线；键错位（补线改名）时退而复用同片任一新鲜清单，直接秒播，
        # 不做任何上游竞速/抓取。用户显式选线(auto_play=False)绝不走这里。
        # 【播放中静默换更快线】auto 起播且当前线真实播放持续慢、同片另一条线
        # 明显更快（seg 端点实时分片测速判定）：播放器周期重拉 main 时直接返回更快线
        # 已建好的清单，不打断当前播放、只让后续分片走快线；带冷却防抖。手动选线不走。
        if auto_play and not _is_slow_line(_p):
            try:
                _faster = linepredict.pick_faster_line(
                    _p.get("online_guid", ""), int(_p.get("index", 0) or 0),
                    _p.get("line", ""))
                if _faster and _faster != _p.get("line"):
                    _fp = next((c for c in _episode_candidates(_p)
                                if c.get("line") == _faster
                                and not _line_is_bad(c)), None)
                    if _fp is not None:
                        _fbc = _PLAYLIST_CACHE.get(_playlist_cache_key(_fp))
                        if (_fbc and _fbc[1] and _fbc[1] is not _NOT_HLS
                                and _playlist_has_segment(_fbc[1])
                                and "_placeholder/" not in _fbc[1][:400]):
                            _log.info("播放中检测到慢线，静默切换 %s -> %s",
                                      _p.get("line"), _faster)
                            return _m3u8_resp(_fbc[1], request,
                                              {"Cache-Control": "no-cache"})
            except Exception:
                pass
        if auto_play:
            _fast = remembered_fast_line(_p)
            _ready = _cached_sibling_playlist(_p, prefer=_fast)
            if _ready is not None:
                return _m3u8_resp(_ready, request, {"Cache-Control": "no-cache"})
        # 线路健康探测 + 自动选最快线（含为胜者建清单，可能耗时）：必须在总预算内，
        # 否则自动竞速慢源时首个 main 仍可能超过客户端~3s 超时。
        if _autofail_on():
            _p = await _ensure_playable(_p, request, auto=auto_play)
            # 若自动换到了别的线路，后续 _pick_episode 仍按 query 的旧线解析；用换好的目标
            request.state._failover_picked = _p

        body = await _get_playlist_cached(mg, _p, request)
        if body is not None and body is not _NOT_HLS and not _playlist_has_segment(body):
            # 200 空/畸形清单（上游冷返回、广告过滤后无分片等）：等同抓流失败处理，
            # 避免播放器拿到无分片清单直接判“播放失败”。
            _log.info("清单无分片，按抓流失败处理: %s", _p.get("line"))
            body = None
        if body is None:
            # 当前线抓取失败：记忆并自动换一条已探测可用的线路重试一次
            if _autofail_on():
                _mark_line_bad(_p)
                alt = await _find_playable(_p, request, skip_current=True)
                if alt is not None:
                    _log.info("播放列表抓取失败，自动换线 %s -> %s",
                              _p.get("line"), alt.get("line"))
                    _p = alt
                    request.state._failover_picked = alt
                    body = await _get_playlist_cached(mg, _p, request)
        if body is None:
            # v0.2.42：普通 CMS 抓流失败直接报错，不返回假 HLS 造成无限占位；
            # 加固/爬虫等慢源仍保留占位自愈通道。
            if _is_slow_line(_p):
                return _placeholder_playlist_response(mg, request=request)
            return Response("fetch fail upstream", status_code=502)
        if body is _NOT_HLS:
            # 预判为 HLS、解析后实为 mp4：302 到直链代理（direct 复用已解析结果）
            q = urllib.parse.urlencode({"line": _p["line"], "index": _p["index"]})
            return RedirectResponse(f"{ONLINE_PREFIX}/{mg}/direct?{q}", status_code=302)
        # 清单活、分片死（如某源 CDN 删流）：验首片失败则标坏线 + 后台按片名全网回源。
        if _autofail_on() and not await _verify_rewritten_first_seg(body, request, _p):
            _mark_line_bad(_p)
            status = await _resurrect_start(_p, mg)
            if status == "ok":
                alt = _pick_episode(mg, request)
                if alt:
                    body2 = await _get_playlist_cached(mg, alt, request)
                    if body2 and body2 is not _NOT_HLS \
                            and _playlist_has_segment(body2):
                        return _m3u8_resp(body2, request, {"Cache-Control": "no-cache"})
            if status == "fail":
                return Response("暂无可播线路（该源分片已失效，且未找到其他可用源）",
                                status_code=502)
            if _is_slow_line(_p):
                return _placeholder_playlist_response(mg, request=request)
            # v0.2.42 running：让客户端 3 秒后重试，不返回占位视频。
            return Response("正在为你寻找可用线路…", status_code=503,
                            headers={"Retry-After": "3",
                                     "Access-Control-Allow-Origin": "*"})
        _sk = sourcehealth.source_key_of(_p.get("line"), _p)
        if _sk:
            sourcehealth.record(_sk, True)
        return _m3u8_resp(body, request, {"Cache-Control": "no-cache"})

    # 起播策略（复刻 v0.2.17 的秒播语义）：
    #  - 普通 CMS 直链：【同步等到真清单】，竞速 gather 各候选(单条≤4s)、胜者当场建清单，
    #    main 一次返回正片，尽量不提前回占位（这正是 0.2.17 “快且稳”的关键）。给 8s 宽
    #    预算：覆盖一轮竞速+建清单，仅在极端卡死时才兜底占位，避免早期 3.5s 截断导致大量
    #    本可一次出片的请求退化为“占位→轮询”，引入额外往返与不稳定。
    #  - 仅加固/爬虫/drpy/专有解码这类十几秒的慢源：短预算到点先回占位、后台自愈，
    #    播放器周期重拉转正片（全功能版相对公开 0.2.17 必须保留的兜底）。
    slow_source = _is_slow_line(picked)
    if not slow_source:
        # v0.2.42：普通 CMS 每次 main 独立执行。不要在外层再做单飞合并，
        # 否则前一次探测卡住时，后续重试全部挂在同一个 _serve_normal 上。
        return await _serve_normal(picked)
    # 仅慢源保留单飞与短预算自愈，避免后台重复启动昂贵转存/爬虫任务。
    bk = f"{mg}|{picked.get('line')}|{picked.get('index', 0)}"
    fut = _MAIN_SERVE_FUT.get(bk)
    if fut is None:
        fut = asyncio.ensure_future(_serve_normal(picked))
        _MAIN_SERVE_FUT[bk] = fut
        fut.add_done_callback(lambda _f: _MAIN_SERVE_FUT.pop(bk, None))
    try:
        return await asyncio.wait_for(asyncio.shield(fut),
                                      timeout=_budget_left(floor=0.2))
    except asyncio.TimeoutError:
        return _placeholder_playlist_response(mg, request=request)


def _cors_preflight() -> Response:
    """播放路径的 CORS 预检：移动/TV 等跨域客户端在拉 m3u8/seg/key 前可能先发
    OPTIONS。必须由本服务直接应答标准 CORS 头，不能兜底透传给官方后端（后者不带
    CORS 头，会导致客户端判定跨域失败、报 http error）。"""
    return Response(status_code=204, headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "*",
        "Access-Control-Max-Age": "3600",
        "Content-Length": "0",
    })


@app.options(f"{ONLINE_PREFIX}/{{rest:path}}")
async def hls_cors_preflight(rest: str):
    return _cors_preflight()


# ---- 线路未就绪占位视频（保持播放器存活、线路菜单可切，不弹“播放出错”）----
_PH_DIR = Path(__file__).resolve().parent / "assets" / "placeholder"
_PH_SEG_TS = "_placeholder/placeholder.ts"
_PH_SEG_DUR = 2.0
_PH_WIN = 3  # 直播式滑动窗口分片数（3×2s≈6s：缩短冷片占位后的转正重拉间隔）


def _placeholder_playlist_response(mg: str = "", live: bool = True,
                                   request: Request = None) -> Response:
    """返回循环提示 HLS（HTTP 200）。飞牛对 4xx/5xx 清单会弹“播放出错”并锁死
    线路菜单；200 的有效 HLS 让播放器停在提示画面、菜单仍可切换。

    用直播式滑动窗口（无 ENDLIST、带 MEDIA-SEQUENCE）：客户端只预取窗口内少数分片
    并周期性重拉 main，后台转存/搜索完成后下一次轮询即可自动切回正片。分片用相对
    路径，相对 /{mg}/main.m3u8 解析为 /{mg}/_placeholder/placeholder.ts。"""
    seq = int(time.time() // int(_PH_SEG_DUR))
    lines = ["#EXTM3U", "#EXT-X-VERSION:3",
             f"#EXT-X-TARGETDURATION:{int(_PH_SEG_DUR)}",
             f"#EXT-X-MEDIA-SEQUENCE:{seq}",
             "#EXT-X-DISCONTINUITY-SEQUENCE:0"]
    for i in range(_PH_WIN):
        lines.append(f"#EXTINF:{_PH_SEG_DUR:.3f},")
        lines.append(f"{_PH_SEG_TS}?n={seq + i}")
    body = "\n".join(lines) + "\n"
    headers = {"Cache-Control": "no-store",
               "Access-Control-Allow-Origin": "*",
               "X-fnmedia-Placeholder": "1"}
    if request is not None:
        # iOS 占位清单同样走统一出口：no-store + Connection close + 末尾换行。
        return _m3u8_resp(body.encode("utf-8"), request, headers)
    return Response(content=body, media_type="application/vnd.apple.mpegurl",
                    headers=headers)


def _placeholder_master_response(idx: int = 0, mg: str = "",
                                 request: Request = None) -> Response:
    """线路未就绪时的【master】占位。返回单变体，其 main 带 phwait=1，
    hls_main 见到该标记会持续返回占位媒体清单（不挑线路、不报 4xx/5xx），后台绑定/
    找线完成后由后续正常请求自动切回正片。保证任何情况下播放器都不弹“播放出错”、
    线路菜单不被锁死。变体与真实 master 一样使用 v1.1.0 的相对路径；
    带 request 时统一返回完整清单，忽略 fncache 的 Range 探测。"""
    q = urllib.parse.urlencode({"index": idx, "phwait": "1"})
    body = ("#EXTM3U\n#EXT-X-VERSION:3\n"
            '#EXT-X-STREAM-INF:BANDWIDTH=1000000,PROGRAM-ID=1,NAME="正在准备线路…"\n'
            f"main.m3u8?{q}\n")
    response = Response(content=body, media_type="application/vnd.apple.mpegurl",
                        headers={"Cache-Control": "no-store",
                                 "Access-Control-Allow-Origin": "*",
                                 "X-fnmedia-Placeholder": "1"})
    if request is not None:
        return _m3u8_resp(response.body, request, dict(response.headers))
    return response


def _segment_response_headers(request: Request, headers, drop=None) -> dict:
    """iOS 分片按社区已验证契约收敛响应头，其它端保持原有透传。"""
    if _client_of(request).kind != clientmod.IOS:
        return _safe_response_headers(headers, drop)
    blocked = {str(k).lower() for k in (drop or set())}
    out = {}
    for name in ("content-type", "content-range", "accept-ranges", "etag"):
        if name not in blocked and headers.get(name):
            out[name] = headers[name]
    out["Access-Control-Allow-Origin"] = "*"
    out["Cache-Control"] = "public, max-age=3600"
    # 新版 iOS mediaserverd 长时间占用分片连接；与社区修复一致，用完即关。
    out["Connection"] = "close"
    return out


def _placeholder_ts_response(request: Request = None) -> Response:
    p = _PH_DIR / "placeholder.ts"
    if not p.exists():
        return Response("not found", status_code=404)
    headers = {"Cache-Control": "public, max-age=86400",
               "Access-Control-Allow-Origin": "*"}
    if request is not None and _client_of(request).kind == clientmod.IOS:
        headers["Connection"] = "close"
    return FileResponse(p, media_type="video/mp2t", headers=headers)


@app.get(f"{ONLINE_PREFIX}/{{mg}}/_placeholder/placeholder.ts")
async def placeholder_ts(mg: str, request: Request):
    return _placeholder_ts_response(request)


@app.get(f"{ONLINE_PREFIX}/{{mg}}/seg")
async def hls_seg(mg: str, request: Request):
    u = request.query_params.get("u", "")
    try:
        src_url = b64d(u)
    except Exception:
        return Response("bad u", status_code=400)
    await _await_pending_chart(mg)
    picked = _pick_episode(mg, request)
    headers = picked["headers"] if picked else {}
    # 透传 Range（播放器 seek）
    fwd = dict(headers)
    # 域名解析为通用逻辑（公开版也需要，用于下方网盘 Cookie 判定），不放进私有块，
    # 否则剥离 GUARD 块后下方 _host 引用会 NameError。
    _host = urllib.parse.urlsplit(src_url).netloc.lower()
    # 加密 HLS 由本服务解密：不能按密文转发任意字节 Range，需完整拉取后回传纯 TS。
    if request.query_params.get("dec") == "1":
        fwd.pop("Range", None)
    if "range" in request.headers and request.query_params.get("dec") != "1":
        fwd["Range"] = request.headers["range"]
    if _client_of(request).kind == clientmod.IOS and request.query_params.get("dec") != "1":
        # fncache 会带条件请求；与社区 proxy_media 一致，仅 iOS 补传这两个头。
        for name in ("if-range", "if-none-match"):
            if request.headers.get(name):
                fwd[name] = request.headers[name]
    is_decrypt = request.query_params.get("dec") == "1"
    _need_pan_cookie = _host.endswith("drive.quark.cn") or _host.endswith(".quark.cn") \
        or _host.endswith(".uc.cn")
    _stream_transport = not is_decrypt and not _need_pan_cookie
    try:
        # 普通分片从 TCP 响应开始就是流式，不能再经 client.get() 预读整段。
        # AES/网盘 Cookie 路径维持原整段重试语义。
        if _stream_transport:
            r = await ext_get_stream_retry(request, src_url, fwd, tries=4, timeout=30.0)
        else:
            r = await ext_get_retry(request, src_url, fwd, tries=4, timeout=30.0)
    except Exception as exc:
        _log.warning("seg fetch fail %s %s", type(exc).__name__,
                     urllib.parse.urlsplit(src_url).netloc)
        return Response(f"seg fail {type(exc).__name__}", status_code=502)

    # 流式快路径：普通、无需服务端处理的分片【边收边发】，首字节不再等整段下完。
    # PNG 伪装分片在生成器里读首块嗅探，发现 PNG 头则转缓冲剥壳；非 identity
    # 编码先由 httpx 读完整并解码，避免 raw 流与响应头编码语义冲突。
    _content_encoding = (r.headers.get("content-encoding") or "identity").lower()
    _can_stream = (_stream_transport and r.status_code in (200, 206)
                   and _content_encoding in ("", "identity")
                   and hasattr(r, "aiter_raw"))
    _presniff = None
    _presniff_body = None
    _presniff_unwrapped = False
    if _can_stream and _client_of(request).kind == clientmod.IOS:
        # 响应头必须在首字节前确定：iOS 先嗅探首块，PNG 则收齐剥壳后按新实体
        # 返回；普通 TS 保留上游 Range/ETag/Content-Length 并继续流式发送。
        ait = r.aiter_raw(64 * 1024)
        try:
            first = await ait.__anext__()
        except StopAsyncIteration:
            first = b""
        if first[:8] == b"\x89PNG\r\n\x1a\n":
            chunks = [first]
            async for rest in ait:
                chunks.append(rest)
            raw = b"".join(chunks)
            await r.aclose()
            try:
                import quality as _q
                payload, _ = _q._unwrap_segment(raw)
                if payload is not None:
                    _presniff_body = payload
                    _presniff_unwrapped = True
            except Exception:
                pass
            if _presniff_body is None:
                _presniff_body = raw
            _can_stream = False
        else:
            _presniff = (ait, first)
    if not _can_stream and _stream_transport and _presniff_body is None:
        try:
            await r.aread()
        finally:
            await r.aclose()
    if _can_stream:
        # 播放中实时分片测速上下文（用于持续慢源静默换线）
        _tog = (picked.get("online_guid", "") if picked else "") or \
            store.online_guid_by_media(mg)
        _tidx = int((picked or {}).get("index", request.query_params.get("index", 0)) or 0)
        _tline = request.query_params.get("line") or \
            ((picked or {}).get("line", ""))
        _t0 = time.monotonic()

        async def _stream_seg():
            buf = b""
            sniffed = False
            nbytes = 0
            ait = _presniff[0] if _presniff is not None else r.aiter_raw(64 * 1024)
            try:
                if _presniff is not None:
                    first = _presniff[1]
                    sniffed = True
                    nbytes = len(first)
                    if first:
                        yield first
                async for chunk in ait:
                    nbytes += len(chunk)
                    if not sniffed:
                        sniffed = True
                        buf += chunk
                        if buf[:8] == b"\x89PNG\r\n\x1a\n":
                            # PNG 伪装分片：收齐后剥壳再发，退出流式改缓冲路径
                            async for rest in ait:
                                nbytes += len(rest)
                                buf += rest
                            try:
                                import quality as _q
                                payload, _ = _q._unwrap_segment(buf)
                                buf = payload if payload is not None else buf
                            except Exception:
                                pass
                            yield buf
                            return
                        if buf:
                            yield buf
                            buf = b""
                        continue
                    yield chunk
            finally:
                try:
                    await r.aclose()
                except Exception:
                    pass
                # 仅记录实际播放吞吐用于诊断，不参与自动选线或固定线切换。
                if _tog and _tline:
                    try:
                        linepredict.record_seg(
                            _tog, _tidx, _tline, time.monotonic() - _t0,
                            nbytes=nbytes)
                    except Exception:
                        pass

        hs = _segment_response_headers(request, r.headers, {"content-security-policy"})
        hs["Access-Control-Allow-Origin"] = "*"
        if _client_of(request).kind == clientmod.IOS:
            # 已完成首块嗅探且不会变换字节，可安全保留上游实体长度。
            if r.headers.get("content-length"):
                hs["Content-Length"] = r.headers["content-length"]
        else:
            hs.pop("content-length", None)  # 旧 PNG 嗅探路径可能改变长度
        hs.setdefault("Content-Type", "video/mp2t")
        if r.status_code in _RETRY_STATUS:
            _log.warning("seg upstream %s %s", r.status_code,
                         urllib.parse.urlsplit(src_url).netloc)
        return StreamingResponse(_stream_seg(),
                                 status_code=r.status_code, headers=hs)

    body = _presniff_body if _presniff_body is not None else r.content
    # 服务端解密 AES-128 HLS 分片：m3u8 已移除 EXT-X-KEY，这里把密文 TS 解成纯 TS，
    # 并强制按完整 200 内容返回（密文 206 不能直接解密/拼接）。
    decrypt_resp_status = r.status_code
    if request.query_params.get("dec") == "1":
        try:
            import quality as _quality
            key = bytes.fromhex(b64d(request.query_params.get("k", "")))
            ivhex = b64d(request.query_params.get("iv", ""))
            iv = bytes.fromhex(ivhex)
            if len(key) == 16 and len(iv) == 16:
                dec = await _quality._aes_cbc_decrypt(body, key, iv)
                if dec and len(dec) >= 188 and dec[0] == 0x47:
                    body = dec
                    decrypt_resp_status = 200
        except Exception as exc:
            _log.warning("seg decrypt fail: %s", type(exc).__name__)
    ctype = "video/mp2t" if _presniff_unwrapped else r.headers.get("content-type", "")
    unwrapped = _presniff_unwrapped
    # 部分源把真实 TS 分片伪装成「1×1 PNG 头 + TS」。剥掉 PNG 外壳
    # 还原成纯 TS，飞牛播放器才能正常解码（通用兼容，对所有源生效）
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        try:
            import quality
            payload, _ = quality._unwrap_segment(body)
            if payload is not body:
                body = payload
                ctype = "video/mp2t"
                unwrapped = True
        except Exception:
            pass
    drop = {"content-security-policy"}
    if request.query_params.get("dec") == "1":
        # 已在服务端解密并返回完整纯 TS：旧的 Range/content-range 必须移除，
        # 否则严格客户端会因 200 + Content-Range/Accept-Ranges 语义矛盾拒绝该分片。
        drop.update({"content-range", "accept-ranges"})
        if _client_of(request).kind == clientmod.IOS:
            drop.add("etag")
    if unwrapped:
        drop.add("content-type")
        if _client_of(request).kind == clientmod.IOS:
            # PNG 剥壳后字节与上游 ETag/Range 不再对应，必须按新的完整实体返回。
            drop.update({"etag", "content-range", "accept-ranges"})
            decrypt_resp_status = 200
    h = _segment_response_headers(request, r.headers, drop)
    h["Access-Control-Allow-Origin"] = "*"
    h["Content-Length"] = str(len(body))
    if unwrapped or "content-type" not in {k.lower() for k in h}:
        h["Content-Type"] = ctype or "video/mp2t"
    if r.status_code in _RETRY_STATUS:
        _log.warning("seg upstream %s %s", r.status_code,
                     urllib.parse.urlsplit(src_url).netloc)
    return Response(content=body, status_code=decrypt_resp_status, headers=h)


@app.get(f"{ONLINE_PREFIX}/{{mg}}/hls")
async def hls_compact(mg: str, request: Request):
    """紧凑分片：清单只带 r=<注册表ID>&i=<序号>，真实 CDN（夸克/UC 等）地址留
    在服务端。用于签名分片超长、清单过大的转码 HLS，规避外网网关 URL/体积限制。"""
    rid = request.query_params.get("r", "")
    try:
        idx = int(request.query_params.get("i", "0"))
    except ValueError:
        idx = 0
    src_url = _hls_reg_get(rid, idx)
    if not src_url:
        return Response("expired", status_code=410)
    fwd: dict = {}
    # 网盘 CDN 分片必须带登录 Cookie（裸取 412），按域名兜底注入
    if request.headers.get("range"):
        fwd["Range"] = request.headers["range"]
    if _client_of(request).kind == clientmod.IOS:
        for name in ("if-range", "if-none-match"):
            if request.headers.get(name):
                fwd[name] = request.headers[name]
    try:
        r = await ext_get_retry(request, src_url, fwd, tries=4, timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        _log.warning("hls compact seg fail %s", type(exc).__name__)
        return Response("seg fail", status_code=502)
    body = r.content
    ctype = r.headers.get("content-type", "")
    unwrapped = False
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        try:
            import quality
            payload, _ = quality._unwrap_segment(body)
            if payload is not body:
                body, ctype = payload, "video/mp2t"
                unwrapped = True
        except Exception:
            pass
    drop = {"content-security-policy"}
    response_status = r.status_code
    if unwrapped and _client_of(request).kind == clientmod.IOS:
        drop.update({"etag", "content-range", "accept-ranges"})
        response_status = 200
    h = _segment_response_headers(request, r.headers, drop)
    h["Access-Control-Allow-Origin"] = "*"
    h["Content-Length"] = str(len(body))
    h.setdefault("Content-Type", ctype or "video/mp2t")
    return Response(content=body, status_code=response_status, headers=h)


async def _serve_hls_short(mg: str | None, sid: str, request: Request):
    """从短 ID 恢复原端点；旧路径额外校验其中的 media guid。"""
    hit = hls_short.get_segment(sid)
    if (not hit or (mg is not None and hit[0] != mg)
            or hit[1] not in ("seg", "hls")):
        return Response("expired", status_code=404,
                        headers={"Cache-Control": "no-store"})
    mapped_mg, kind, query = hit
    endpoint = "seg" if kind == "seg" else "hls"
    path = f"{ONLINE_PREFIX}/{mapped_mg}/{endpoint}"
    scope = dict(request.scope)
    scope["path"] = path
    scope["raw_path"] = path.encode("utf-8")
    scope["query_string"] = query.encode("utf-8")
    scope["path_params"] = {"mg": mapped_mg}
    # 保留中间件写入的播放上下文，同时让 URL/query 按原分片解析。
    state = getattr(request.state, "_state", None)
    if state is not None:
        scope["state"] = state
    forwarded = Request(scope, receive=request.receive)
    if kind == "seg":
        return await hls_seg(mapped_mg, forwarded)
    return await hls_compact(mapped_mg, forwarded)


@app.get(f"{ONLINE_PREFIX}/seg/{{sid}}.ts")
async def hls_short_seg_root(sid: str, request: Request):
    """社区新版 iOS 契约：目标 guid 仅保存在服务端短 ID 映射中。"""
    return await _serve_hls_short(None, sid, request)


@app.get(f"{ONLINE_PREFIX}/{{mg}}/seg/{{sid}}.ts")
async def hls_short_seg(mg: str, sid: str, request: Request):
    """兼容本轮改动前已经下发的带 guid 短链。"""
    return await _serve_hls_short(mg, sid, request)


# ------------------------------------------------------------- 海报代理

def _decode_tok(tok: str) -> str:
    tok = tok.split(".", 1)[0]
    return b64d(tok)


def _decode_poster_tok(tok: str) -> tuple[str, int | None, int | None, bool]:
    """解码海报 token，返回 (图床URL, 健康等级, 速度档, 是否要 16:9 横幅)。

    兼容旧版纯 URL token 与 JSON{u,h,s,c} token。裁切标记必须写进 token 本身：
    客户端缓存按 URL 做键，追加 ?crop=16x9 时很多端会把查询串丢掉，拿到的仍是
    竖版原图，继续观看里就变成「竖图塞进 16:9 框」的左右黑边。"""
    raw = _decode_tok(tok)
    grade, speed = None, None
    crop = False
    url = raw
    if raw[:1] in ("{", "["):
        try:
            j = json.loads(raw)
            if isinstance(j, dict):
                url = j.get("u", "")
                if j.get("h") is not None:
                    grade = int(j["h"])
                if j.get("s") is not None:
                    speed = int(j["s"])
                crop = bool(j.get("c"))
        except Exception:
            url = raw
    return url, grade, speed, crop


# 字节 novel-pic 图床：红果 human/comic/ai 分类回的是 reading-sign.fqnovelpic.com
# 签名 HEIC 封面（带 x-expires/x-signature）——Web 端无法渲染 HEIC，签名到期还会
# 403。同一 novel-pic id 搬到 novel.byteimg.com 主机 + ~tplv-shrink 即得无签名、
# 永久有效的 JPEG（实测 p3/p6 可用、p9 403；直接改 fqnovelpic 后缀为 .jpeg 会 403，
# 因签名绑定 .heic 路径）。short 分类本就是 byteimg JPEG，不受影响。
_FQNOVEL_PIC_RE = re.compile(
    r"^https?://[^/]*fqnovelpic\.com/novel-pic/([0-9A-Za-z]+)")


def _normalize_poster_url(url: str) -> str:
    """把签名 HEIC 的 novel-pic 封面改写为无签名 byteimg JPEG；其它图床原样返回。

    在海报回源前调用，故已缓存 brief（token 内仍是旧 fqnovelpic URL）也立即生效，
    无需等页缓存过期，且对 Web/iOS/TV 统一。"""
    if not url or "fqnovelpic.com" not in url:
        return url
    m = _FQNOVEL_PIC_RE.match(url)
    if not m:
        return url
    return (f"https://p3-novel.byteimg.com/novel-pic/{m.group(1)}"
            "~tplv-shrink:640:0.image")


def _poster_fallback(crop: bool = False) -> Response:
    w, h = (640, 360) if crop else (300, 450)
    cx, cy = w // 2, int(h * 0.42)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
  <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#1f6feb"/><stop offset="1" stop-color="#7c3aed"/>
  </linearGradient></defs>
  <rect width="{w}" height="{h}" fill="url(#g)"/>
  <circle cx="{cx}" cy="{cy}" r="{max(28, h // 8)}" fill="rgba(255,255,255,.18)"/>
  <polygon points="{cx-18},{cy-22} {cx-18},{cy+22} {cx+26},{cy}" fill="#fff" opacity=".92"/>
  <text x="{cx}" y="{cy + max(60, h // 4)}" text-anchor="middle" fill="#fff"
    font-family="sans-serif" font-size="{26 if crop else 26}"
    font-weight="700">在线影视</text>
  <text x="{cx}" y="{cy + max(60, h // 4) + (34 if not crop else 26)}"
    text-anchor="middle" fill="rgba(255,255,255,.72)"
    font-family="sans-serif" font-size="15">影视扩展</text>
</svg>"""
    return Response(svg, media_type="image/svg+xml; charset=utf-8",
                    headers={"Cache-Control": "max-age=3600"})



_POSTER_NETWORK_ERRORS = (
    httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout,
    httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
    httpx.PoolTimeout,
)


async def _poster_fetch(request: Request, url: str, headers: dict,
                        host: str):
    """海报回源带一次短重试：直连出现连接级异常时，用全新短生命周期客户端再取一次，
    避免偶发 ConnectTimeout/ReadError 直接把整面海报墙变成占位图。正常 HTTP 错误不重试。"""
    r = None
    try:
        r = await _poster_http(request).get(url, headers=headers)
        if r.status_code == 200:
            return r
        if host != "image.tmdb.org":
            return r
    except _POSTER_NETWORK_ERRORS as first:
        _log.info("poster retry host=%s err=%s", host, type(first).__name__)
        try:
            # netutil 复用既有“直连失败按主机自动切代理”能力；未配置代理时
            # 也相当于一条全新直连，能避开失效连接/连接池中的异常连接。
            async with netutil.async_client(timeout=12.0) as cli:
                r = await cli.get(url, headers=headers)
                if r.status_code == 200 or host != "image.tmdb.org":
                    return r
        except Exception:
            if host != "image.tmdb.org":
                raise first
    # TMDB 官方图床直连被 DNS/路由阻断时，复用用户已配置的持久代理；
    # 目标仍是 image.tmdb.org 原始 URL，不改图床、不用第三方镜像。
    if host == "image.tmdb.org":
        try:
            px = str(config.get().get("source_proxy")
                     or config.get().get("update_proxy") or "").strip()
            if px:
                async with httpx.AsyncClient(proxy=px, trust_env=False,
                                             timeout=12.0) as cli:
                    return await cli.get(url, headers=headers)
        except Exception:
            pass
    # 非 TMDB 图床保持原回退语义；TMDB 所有通道失败时让调用方回占位。
    if r is not None:
        return r
    raise RuntimeError("poster fetch failed")


async def _serve_online_poster(tok_path: str, request: Request) -> Response:
    # 兼容 /online/<token>.jpg 与官方图片前缀 /v/api/v1/sys/img/online/<token>.jpg
    # 机制对齐 v0.2.42：纯透传 + 浏览器 max-age 强缓存，服务端不做任何内存/磁盘缓存，
    # 事件循环零额外缓存逻辑，海报墙瞬载。
    tok_path = tok_path.lstrip("/")
    marker = "online/"
    if marker in tok_path:
        tok_path = tok_path.split(marker, 1)[1]
    q_crop = request.query_params.get("crop", "") in ("16x9", "1", "landscape")
    try:
        u, health_grade, _speed_grade, tok_crop = _decode_poster_tok(tok_path)
    except Exception:
        return _poster_fallback(q_crop)
    # 播放历史横幅：token 内 c=1（或旧式 ?crop=16x9）时中心裁切成 16:9。
    want_landscape = tok_crop or q_crop
    if not u.startswith("http"):
        return _poster_fallback(want_landscape)
    # 签名 HEIC 封面（红果 human/comic/ai）→ 无签名 byteimg JPEG，Web 可渲染且不过期。
    u = _normalize_poster_url(u)
    want_badge = health_grade is not None
    headers = {"User-Agent": "Mozilla/5.0"}
    host = urllib.parse.urlsplit(u).netloc.lower()
    # 豆瓣图床需要带豆瓣 Referer，否则可能 403
    if host.endswith("doubanio.com") or host.endswith("douban.com") or \
            host.endswith("doubanio.viki.moe"):
        headers["Referer"] = "https://movie.douban.com/"
    try:
        r = await _poster_fetch(request, u, headers, host)
        ctype = (r.headers.get("content-type") or "").lower()
        if r.status_code != 200 or not r.content:
            return _poster_fallback(want_landscape)
        # 部分图床给 webp/jpg 标成 application/octet-stream，按魔数嗅探真实类型
        sniff = ""
        head = r.content[:12]
        if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
            sniff = "image/webp"
        elif head[:8] == b"\x89PNG\r\n\x1a\n":
            sniff = "image/png"
        elif head[:3] == b"\xff\xd8\xff":
            sniff = "image/jpeg"
        elif head[:6] in (b"GIF87a", b"GIF89a"):
            sniff = "image/gif"
        if not (ctype.startswith("image/") or sniff):
            return _poster_fallback(want_landscape)
        ctype = ctype if ctype.startswith("image/") else sniff
    except Exception as exc:
        # 诊断海报回源异常：原实现直接吞异常回占位，无法区分连接超时、读超时、
        # 连接池耗尽或证书问题。只记录类型与摘要，不改变原有回退行为。
        _log.info("poster upstream failed host=%s err=%s: %s",
                  host, type(exc).__name__, str(exc)[:180])
        return _poster_fallback(want_landscape)

    # 在海报上烧角标（源健康点）。GIF 不动，合成失败回退原图。
    out_bytes, out_type = r.content, (ctype or "image/jpeg")
    if want_badge and "gif" not in out_type:
        try:
            import posterbadge
            if posterbadge.available():
                badged = await asyncio.to_thread(
                    posterbadge.badge, r.content, health_grade)
                if badged:
                    out_bytes, out_type = badged, "image/jpeg"
        except Exception:  # noqa: BLE001
            pass
    # 横幅裁切（播放历史 backdrop）：中心裁成 16:9，GIF 不动，失败回退原图。
    if want_landscape and "gif" not in out_type:
        try:
            import posterbadge
            if posterbadge.available():
                cropped = await asyncio.to_thread(posterbadge.landscape, out_bytes)
                if cropped:
                    out_bytes, out_type = cropped, "image/jpeg"
        except Exception:  # noqa: BLE001
            pass
    return Response(content=out_bytes, status_code=200,
                    media_type=out_type,
                    headers={"Cache-Control": "max-age=86400",
                             "Access-Control-Allow-Origin": "*"})


@app.get("/online/{tok_path:path}")
async def online_poster_short(tok_path: str, request: Request):
    return await _serve_online_poster(tok_path, request)


@app.get("/v/api/v1/sys/img/online/{tok_path:path}")
async def online_poster(tok_path: str, request: Request):
    return await _serve_online_poster(tok_path, request)


# ------------------------------------------------- 红果短剧：播放转发与扩展接口
# 客户端只访问接管层 /hgmedia/ 下的地址；内核端口与 api-key 全部留在服务端。
# 清单里的分片地址会被改写回本插件，因此内核即便只监听 127.0.0.1 也能正常播放。


def _hg_kernel_root() -> str:
    try:
        return hongguo_mod.load_settings(config.get()).root
    except Exception:
        _log.debug("读取红果内核地址失败", exc_info=True)
        return ""


def _hg_b64(raw: str) -> str:
    return base64.urlsafe_b64encode(str(raw).encode("utf-8")).decode("ascii").rstrip("=")


def _hg_unb64(tok: str) -> str:
    pad = "=" * (-len(tok) % 4)
    try:
        return base64.urlsafe_b64decode((tok + pad).encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _hg_abs(url: str, base: str) -> str:
    """把内核清单里的相对地址补成绝对地址（分片与子清单都要）。"""
    u = str(url or "").strip()
    if not u:
        return ""
    low = u.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return u
    if low.startswith("//"):
        return "https:" + u
    if not base:
        return ""
    return base.rstrip("/") + u if u.startswith("/") else base.rstrip("/") + "/" + u


def _hg_seg_path(url: str) -> str:
    return f"{hgi.MEDIA_PREFIX}seg/{_hg_b64(url)}"


def _hg_rewrite_playlist(text: str, base: str) -> str:
    """改写 HLS 清单：分片、子清单、EXT-X-KEY 的 URI 全部指回接管层。"""
    out: list[str] = []
    for line in str(text).splitlines():
        s = line.strip()
        if not s:
            out.append(line)
            continue
        if s.startswith("#"):
            if 'URI="' in line:
                line = re.sub(
                    r'URI="([^"]+)"',
                    lambda m: 'URI="%s"' % _hg_seg_path(_hg_abs(m.group(1), base)),
                    line)
            out.append(line)
            continue
        target = _hg_abs(s, base)
        out.append(_hg_seg_path(target) if target else line)
    return "\n".join(out) + "\n"


def _hg_pick_url(box) -> str:
    """内核偶尔用 JSON 包壳返回真实地址，递归取出第一个可用 URL。"""
    if isinstance(box, dict):
        for key in ("url", "stream_url", "play_url", "link", "src"):
            val = box.get(key)
            if isinstance(val, str) and val.lower().startswith(("http://", "https://", "/")):
                return val
        for val in box.values():
            got = _hg_pick_url(val)
            if got:
                return got
    elif isinstance(box, list):
        for val in box:
            got = _hg_pick_url(val)
            if got:
                return got
    return ""


def _hg_playlist_response(text: str, base: str) -> Response:
    return Response(_hg_rewrite_playlist(text, base),
                    media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": "no-store"})


async def _hg_relay(url: str, request: Request, headers: dict):
    """向内核取内容：清单改写后回灌，裸分片流式透传。"""
    if not url.lower().startswith(("http://", "https://")):
        return Response("hongguo relay target invalid", status_code=404)
    hdrs = dict(headers or {})
    rng = request.headers.get("range")
    if rng:
        hdrs["Range"] = rng
    client = ext_client(request)
    try:
        resp = await client.send(client.build_request("GET", url, headers=hdrs),
                                 stream=True)
    except Exception:
        _log.warning("红果播放转发失败 url=%s", url, exc_info=True)
        return Response("hongguo kernel unreachable", status_code=502)

    ctype = (resp.headers.get("content-type") or "").lower()
    is_playlist = "mpegurl" in ctype or url.split("?")[0].lower().endswith(".m3u8")
    if is_playlist:
        try:
            text = (await resp.aread()).decode("utf-8", "replace")
        finally:
            await resp.aclose()
        if text.lstrip().startswith("{"):
            try:
                box = json.loads(text)
            except ValueError:
                box = None
            nxt = _hg_pick_url(box)
            if nxt:
                return await _hg_relay(_hg_abs(nxt, url), request, headers)
        return _hg_playlist_response(text, url)

    # 内核的错误响应（415 BVC2_ONLY / 404 集号不存在 / 500）此前被一律改写成 200，
    # 于是播放器把一段 JSON 当视频流吃下去，只能报「链接失效」——而手机是唯一
    # 走这条直连路的端，于是「网页和电视都好了，只有手机全炸」。这里如实回传，
    # 并把内核的原话留进面板，下一次出问题不用再猜。
    if resp.status_code not in (200, 206) or "json" in ctype:
        try:
            raw = (await resp.aread())[:400]
        finally:
            await resp.aclose()
        text = raw.decode("utf-8", "replace").strip()
        _log.warning("红果取流失败 status=%s ctype=%s url=%s body=%s",
                     resp.status_code, ctype, url, text[:200])
        try:
            hgtrans.note_direct(resp.status_code or 502, ctype, 0,
                                "取流失败：" + text[:100], request)
        except Exception:  # noqa: BLE001
            pass
        status = resp.status_code if resp.status_code >= 400 else 502
        return Response(text or "hongguo kernel error", status_code=status,
                        media_type="text/plain; charset=utf-8")


    async def _iter():
        try:
            async for chunk in resp.aiter_raw():
                if chunk:
                    yield chunk
        finally:
            await resp.aclose()

    out_headers = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
    for _k in ("content-range", "content-length"):
        _v = resp.headers.get(_k)
        if _v:
            out_headers[_k.title()] = _v
    return StreamingResponse(
        _iter(),
        status_code=resp.status_code if resp.status_code in (200, 206) else 200,
        media_type=ctype or "application/octet-stream",
        headers=out_headers)

@app.get(hgi.MEDIA_PREFIX + "seg/{token:path}")
async def hongguo_seg(token: str, request: Request):
    """分片/子清单转发：仅对内核地址补鉴权头，外部 CDN 一律不带 api-key。"""
    target = _hg_unb64(token)
    root = _hg_kernel_root()
    headers = await hgi.relay_headers() if root and target.startswith(root) else {}
    return await _hg_relay(target, request, headers)


@app.get(hgi.MEDIA_PREFIX + "{name}")
async def hongguo_media(name: str, request: Request):
    """红果短剧播放入口：解析自解释 token，向内核取流并改写回灌客户端。"""
    if not _hg_on():
        return Response("hongguo disabled", status_code=404)
    relay = hgi.parse_media_path(hgi.MEDIA_PREFIX + name)
    root = _hg_kernel_root()
    if relay is None or not root:
        return Response("hongguo relay target missing", status_code=404)
    headers = await hgi.relay_headers()
    url = relay.kernel_url(root)
    # 转不转，载荷出口已经定过了，答案就在地址里（token 第四位）。这里照办，
    # 不再拿取流请求的 UA 重判一次——播放器取流用的是它自己的网络栈，UA 常常是
    # stagefright/ExoPlayer，认不出是电视，勾了「电视/盒子」也会被当场降级成
    # 直连（面板上「运行 0 路」、电视拿到 HEVC 原流一顿一顿，就是这么来的）。
    # 老地址没有这一位（None）才回退到按 UA 判。
    want = relay.transcode
    if want is None:
        want = _hg_want_transcode(request, relay)
    if want and not hgtrans.enabled_total():
        # 播放中途把总开关关了：这次按直连发，地址也改写成直连，
        # 否则 302 回来读到的还是「转码」，来回跳。
        want = False
        _off = hgi.media_path(relay.guid, relay.quality, "mp4", transcode=False)
        if _off:
            return RedirectResponse(_absolute_media_url(request, _off),
                                    status_code=302)
    hgtrans.note_media_request(request, relay, want)
    # 旧链接纠正：这次不转码，却拿着以前生成的 `.m3u8` 地址来取流 —— 我们手里
    # 只有 MP4 字节，交给播放器它按清单解析就报「链接失效」。先 302 到同一个
    # token 的 `.mp4`，让后缀和实际内容对上。
    if not want:
        _fix = _mp4_dest(str(request.url.path), str(request.url.query or ""))
        if _fix:
            return RedirectResponse(_absolute_media_url(request, _fix),
                                   status_code=302)
    if not want:
        hgtrans.note_media_result("该端没勾「服务端转码」→ 直通原始流")
        hgtrans.note_direct(0, "", 0, "直连取流（未转码）", request)
        # 这一路在播：先记下来，后台的整集拷贝会等它播完再动（别抢盘）。
        _hg_mark_direct_play()
        # 直连就是「拿到就发」，请求里不做任何检查、不等待。
        # 唯一例外：这一集的容器已经整理好了（上次播放的后台任务 / 上一集预取），
        # 直接给整理好的文件 —— 文件就在盘上，零等待，而且能播。
        _hot = hgtrans.remux_ready(relay)
        if _hot is not None:
            hgtrans.note_media_result("直连 + 已整理好的容器（原画质）")
            _hg_prefetch_next_direct(relay, root)
            return FileResponse(
                str(_hot), media_type="video/mp4",
                headers={"Cache-Control": "no-store", "Accept-Ranges": "bytes"})
        # 没有现成的就原样发出去：整理（探测 + 必要时无损重封装）和下一集的预取
        # 都丢到后台，绝不占播放器的等待时间。
        _hg_bg_tidy(relay, root)
        _hg_prefetch_next_direct(relay, root)
        return await _hg_relay(url, request, headers)
    if want:
        # 交付方式按设备定：mp4 = 整集转完给一个普通 MP4（不认直播清单的老
        # 播放器，否则会「秒切下一集」）；hls = 边转边给清单。
        # 地址后缀是更可靠的证据：播放器取流用的网络栈 UA 经常不带 com.trim.tv，
        # 按 UA 会判成「网页」而改回 HLS，于是又把清单塞进 .mp4 地址 —— 转了一圈
        # 又回到秒切。只要是「h264 档 + .mp4 后缀」，就按整集 MP4 交付。
        delivery = _hg_delivery(request)
        if relay.quality == hgi.PREFER_H264 and \
                str(request.url.path).endswith(".mp4"):
            delivery = "mp4"
        if delivery == "mp4":
            # 先把「已经转好的」直接给出去（预热/上一集留下的缓存），一个字节
            # 都不用等；没有就只等一小会儿。绝不在 HTTP 请求里干等整集：
            # 播放器的等待窗口只有十几秒，等久了它直接报「无法播放」。
            hot = hgtrans.mp4_file_of_path(hgi.MEDIA_PREFIX + name)
            if hot:
                hgtrans.note_media_result("整集 MP4 已就绪（缓存）")
                return FileResponse(
                    hot, media_type="video/mp4",
                    headers={"Cache-Control": "no-store",
                             "Accept-Ranges": "bytes"})
            # 等多久：电视这类能退回清单的端只等一小会儿；网页没有退路
            # （它的 <video> 不认清单），宁可让它转完，也别退回一份它放不了的东西。
            _wait = _HG_MP4_INLINE
            try:
                if _client_of(request).kind == clientmod.WEB:
                    _wait = hgtrans._MP4_TIMEOUT
            except Exception:  # noqa: BLE001
                pass
            path, why = await hgtrans.ensure_mp4(relay, url, headers,
                                                 wait=_wait)
            if path:
                hgtrans.note_media_result(why)
                _hg_prefetch_next(relay, root)
                return FileResponse(
                    path, media_type="video/mp4",
                    headers={"Cache-Control": "no-store",
                             "Accept-Ranges": "bytes"})
            # 整集还没来得及转完：退回 HLS 清单先让它播起来（转码在后台继续，
            # 播完这一集或下次进这一集就是完整的 MP4）；HLS 也起不来再退回原始流。
            hgtrans.note_media_result(why + " → 先给 HLS 清单顶住")
        sid, why, already = await _hg_convert(relay, url, headers, request)
        if not sid and already:
            # 不是「转不起来」，是**不用转**：这条源本来就是 H.264。
            # 勾了转码只是说「解不动 HEVC 的话帮我转」，源本身就能播，发原流
            # 才是对的，不能算失败（否则这种源会在电视/浏览器上直接 502）。
            # 地址仍要改写成直连那一版：手里给的是 MP4 字节，`.m3u8` 后缀的
            # 地址会让播放器按清单解析。
            _off = hgi.media_path(relay.guid, relay.quality, "mp4",
                                  transcode=False)
            if _off:
                hgtrans.note_media_result(why + "，按直连发原流")
                return RedirectResponse(_absolute_media_url(request, _off),
                                        status_code=302)
            hgtrans.note_media_result(why + "，按直连发原流")
            return await _hg_relay(url, request, headers)
        if sid:
            # 分片地址按「本次清单请求的 origin」拼绝对地址，播放器不会跑偏。
            base = _absolute_media_url(request, "/").rstrip("/")
            # 首选：已知这一集多长 → 直接给「一次性声明整集」的 VOD 清单。
            # 播放器开头就知道总片数，会顺序取到片尾，不会读了头几片就判播完
            # （秒切下一集就是这么来的）；还没转出来的片由分片接口等着补上。
            # 时长要「真实」才敢写死片数。先问源流（最可信：容器自己报的），
            # 拿不到再用剧集元数据。片数写多了，播放器取到片尾就是 404 →
            # 屏幕上「播放出错」；写少了只是提前几秒收尾。
            total = await _hg_ensure_duration(relay, root)
            dur_from = "源流实测" if hgi.known_duration(relay.guid) > 0 else "剧集元数据"
            if total > 0:
                # 也告诉转码会话「这一集该多长」：后面万一退回 EVENT 清单，
                # 判断「整集是否转完」就不会被 20 秒下限骗过、提前补 ENDLIST。
                hgtrans.note_expected(sid, total)
            style = ""
            text = ""
            if total > 0:
                text = hgtrans.playlist_text_vod(sid, base, total)
                if text:
                    style = (f"VOD 清单（整集 {total:.0f} 秒 / "
                             f"{max(1, math.ceil(total / hgtrans._HLS_TIME))} 片，"
                             f"时长来自{dur_from}）")
                else:
                    # 已产出的片数已经超过声明片数 → 说明这个时长被低估了，
                    # 照它写清单必然提前收尾（就是「播 2 秒跳下一集」），
                    # 宁可退回 EVENT 也不发一份注定短命的 VOD。
                    dur_from += "（片数已超声明，判为不可信）"
            if not text:
                text = await _hg_playlist_ready(sid, base)
                if text:
                    style = "EVENT 清单（时长未知，播放器可能提前收尾）"
            if text:
                # 回的是 HLS 清单，但客户端手里的地址后缀若是 .mp4，播放器会按
                # MP4 解析、把清单当视频流解，只能报「无法播放」。302 到同一个
                # token 的 .m3u8 地址，让最终 URL 和后缀对上（播放器跟随后缀
                # 选解析器，跟它播在线源时 302 到 preset.m3u8 是同一套路）。
                dest = _hls_dest(request.url.path, request.url.query)
                if dest:
                    hgtrans.note_media_result((style or why) + "，302 到 .m3u8")
                    # Location 用绝对地址：部分播放器（尤其老盒子）不吃相对
                    # Location，跟不动就停在原地报「播放错误」。
                    return RedirectResponse(_absolute_media_url(request, dest),
                                            status_code=302,
                                            headers={"Cache-Control": "no-store"})
                hgtrans.note_media_result(style or why)
                return Response(text,
                                media_type="application/vnd.apple.mpegurl",
                                headers={"Cache-Control": "no-store"})
            why = f"转码会话 {sid} 的清单还没生成"
        # 转码这次确实没起来（「不用转」那种上面已经按直连发了）。
        # 浏览器百分之百解不动 HEVC，回原流只是把「播放出错」换个说法，对它
        # 如实报错；其余端（电视/盒子/手机）本来就能硬解，回原流至少还在放，
        # 原因写进面板，比屏幕上弹个错强 —— 这也正是 1.4.122 里电视一直稳的原因。
        if _client_of(request).kind == clientmod.WEB:
            hgtrans.note_media_result(why + "（勾了转码但没转起来）")
            return Response(f"hongguo transcode unavailable: {why}",
                            status_code=502,
                            media_type="text/plain; charset=utf-8")
        hgtrans.note_media_result(why + "（勾了转码但没转起来，先发原流）")
        _raw = hgi.media_path(relay.guid, relay.quality, "mp4",
                              transcode=False)
        if _raw:
            return RedirectResponse(_absolute_media_url(request, _raw),
                                    status_code=302)
        return await _hg_relay(url, request, headers)
    # 走到这里说明这次没勾转码（直连分支在上面已经 return 了）。
    return await _hg_relay(url, request, headers)


async def _hg_playlist_ready(sid: str, base: str = "") -> str:
    """等清单长出足够多分片再交给播放器（最多等 ~8 秒）。

    「短剧播 2 秒就自动下一集」的根因就是一开始只交了一个分片：播放器要么按
    ENDLIST 当完整点播收尾，要么一次拉完就结束。先攒够 3 片（约 6 秒画面）
    再回，顺带把起播卡顿也吃掉；整集转完（带 ENDLIST）则立刻返回。
    """
    deadline = time.monotonic() + 8.0
    text = ""
    while True:
        text = hgtrans.playlist_text(sid, base)
        if text:
            if "#EXT-X-ENDLIST" in text or text.count("#EXTINF") >= 3:
                return text
        if time.monotonic() >= deadline:
            return text
        await asyncio.sleep(0.2)


def _hls_dest(path: str, query: str = "") -> str:
    """把 .mp4/.ts 结尾的播放地址换成 .m3u8；已经是 .m3u8 则返回空串（不再跳）。"""
    p = str(path or "")
    if not p or p.endswith(".m3u8"):
        return ""
    p = re.sub(r"\.(mp4|ts)$", "", p)
    if not p.startswith("/"):
        return ""
    return p + ".m3u8" + (f"?{query}" if query else "")


def _mp4_dest(path: str, query: str = "") -> str:
    """反向：这次不转码却拿着 .m3u8 地址来取流 → 换成 .mp4（已经是 .mp4 返回空）。"""
    p = str(path or "")
    if not p or not p.endswith(".m3u8"):
        return ""
    p = p[: -len(".m3u8")]
    if not p.startswith("/"):
        return ""
    return p + ".mp4" + (f"?{query}" if query else "")


async def _hg_convert(relay, url: str, headers: dict,
                      request: Request) -> tuple[str, str, bool]:
    """确保转码会话存在。返回 (sid, 原因, 是否本来就不用转)。

    第三位专指「探到了 H.264，本来就不需要转」——那不是失败，原流谁都能播。
    把它和「转不起来」混成同一个空 sid，会让这种源在勾了转码的端上直接报错。

    这里只为判断编码取**首 1MB**（Range），不整集下载。早先是整集 GET 再
    当文本搜编码：一场几十 MB，每次起播都等于把整集重新下一遍，还占着共享
    连接池和磁盘读；TV 与网页同开一集时，这条多余的大流量和正在播的那条流
    抢带宽，起播窗口被拖过 16 秒就判超时，表现出来就是「TV 一开，网页也卡」。
    判断不出编码时 should_convert 仍返回 True（照常转码），语义不变。
    """
    p = hgtrans.probe()
    if not p.get("ready"):
        return "", f"转码器不可用（{p.get('note') or '未找到 ffmpeg'}）", False
    reused = hgtrans.ready_sid(relay)
    if reused:
        return reused, f"复用转码会话 {reused}", False
    text = ""
    cli = ext_client(request)
    probe_headers = dict(headers or {})
    probe_headers["Range"] = "bytes=0-1048575"
    try:
        resp = await cli.send(
            cli.build_request("GET", url, headers=probe_headers), stream=True)
        try:
            if resp.status_code in (200, 206):
                buf = bytearray()
                async for chunk in resp.aiter_raw():
                    buf.extend(chunk)
                    if len(buf) >= 1024 * 1024:
                        break
                text = bytes(buf[:1024 * 1024]).decode("utf-8", "ignore")
        finally:
            await resp.aclose()
    except Exception:  # noqa: BLE001
        text = ""
    if text and not hgtrans.should_convert(text):
        return "", "源本身已是 H.264，不需要转码", True
    try:
        sid = await hgtrans.ensure_session(relay, url, headers)
    except Exception:  # noqa: BLE001
        _log.warning("红果转码会话启动失败", exc_info=True)
        return "", "转码会话异常退出", False
    if sid:
        return sid, f"服务端转码 {sid}", False
    detail = hgtrans.last_failure_line()
    return "", "转码起不来" + (f"：{detail}" if detail else ""), False


# ------------------------------------------- 红果内核独立更新（须早于通配路由注册）
# 路径前缀 /v/api/ext/hongguo{rest:path} 会吞掉该前缀下的一切路径，因此内核更新
# 接口必须注册在通配路由之前。内核更新源是上游 hongguo-web 的 Release，与扩展
# 本体更新（yujian0815/fnmedia-ext）完全独立。
@app.get(hgtrans.SEG_PREFIX + "/{sid}/{name}")
@app.get(hgtrans.SEG_PREFIX_LEGACY + "/{sid}/{name}")
async def hgtrans_segment(sid: str, name: str):
    """红果转码切片：直接回本地文件，不经内核、不再触发转码。

    两个前缀都接：新清单发 /v/api/v1/sys/hgtrans/（飞牛网关必转），老清单
    里的 /v/api/ext/hgtrans/ 继续可用。
    """
    path = await hgtrans.wait_segment(sid, name)
    if path is None:
        return Response("not found", status_code=404)
    return FileResponse(str(path), media_type="video/mp2t",
                        headers={"Cache-Control": "no-store"})


@app.get("/v/api/ext/hongguo/transcode/diag")
async def hg_transcode_diag(request: Request):
    """诊断当前这一集：真跑 20 秒转码，回报片数/时长/退出码/日志尾。

    面板状态只说「触发没触发」，说不清「为什么只出 2 秒」。这个接口是给
    「再出一次问题就一眼看清」准备的，不用再来回猜。
    """
    lm = hgtrans.last_media() or {}
    root = _hg_kernel_root()
    if not root:
        return {"code": 1, "msg": "内核地址未知"}
    series = str(request.query_params.get("series") or lm.get("series_id") or "")
    ep = str(request.query_params.get("ep") or lm.get("episode") or "")
    if not series or not ep:
        return {"code": 1, "msg": "还没有播放记录，先在电视上点播一集再来诊断"}
    try:
        relay = hgi.relay_of(hgi.hg.media_guid(hgi.hg.episode_guid(series, int(ep))),
                             lm.get("quality") or "")
    except Exception:  # noqa: BLE001
        relay = None
    if relay is None:
        return {"code": 1, "msg": "这一集的地址解析失败"}
    headers = await hgi.relay_headers()
    rep = await hgtrans.diagnose(relay, relay.kernel_url(root), headers)
    return {"code": 0, "msg": "", "data": rep}


@app.get("/v/api/ext/hongguo/transcode/status")
async def hg_transcode_status():
    """红果转码状态：ffmpeg/QSV 探测结果 + 运行中的会话。"""
    return {"code": 0, "msg": "", "data": hgtrans.stats()}


@app.get("/v/api/ext/hongguo/kernel/update/check")
async def hg_kernel_update_check(request: Request):
    force = request.query_params.get("force") in ("1", "true", "yes")
    return await kernel_updater.check(force=force)


@app.get("/v/api/ext/hongguo/kernel/update/status")
async def hg_kernel_update_status():
    return kernel_updater.status()


@app.post("/v/api/ext/hongguo/kernel/update/now")
async def hg_kernel_update_now(request: Request):
    # 具备系统级副作用（替换内核目录并重启服务），要求显式确认 + 自定义头，
    # 跨站简单请求无法携带该头，起到 CSRF 防护作用。
    try:
        body = await request.json()
    except Exception:
        body = {}
    if (request.headers.get("x-fnmedia-admin") != "1"
            or body.get("confirm") is not True):
        return JSONResponse({"code": 403,
                             "msg": "需要在管理页显式确认后才能更新内核"},
                            status_code=403)
    return await kernel_updater.start_update()

@app.api_route("/v/api/ext/hongguo{rest:path}",
               methods=["GET", "POST", "PUT", "DELETE"])
async def ext_hongguo(rest: str, request: Request):
    """红果扩展接口：状态、热榜、最新、搜索、缓存清理等（管理台/排障用）。"""
    raw = await request.body()
    body = None
    if raw:
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
    data = await hgi.dispatch(request.method, request.url.path,
                              request.query_params, body)
    if data is None:
        return JSONResponse({"code": -404, "msg": "unknown hongguo action",
                             "data": None}, status_code=404)
    return JSONResponse(data)


# ------------------------------------------------ 红果短剧：内核网页版透传（独立页）
# 管理台「红果短剧」独立页整页嵌入内核网页版（与社区 hongguo-ext 同源界面），
# 因此这里做一层透明反向代理：/v/hg/<任意路径> -> 内核根 <任意路径>。
# 内核端口与 api_key 全部留在服务端：页面侧把 API 前缀指到本前缀（localStorage.hg_api），
# /api-key 由内核自身下发。仅放行网页版所需路径，内核管理接口（/admin*）一律拒绝。

HG_UI_PREFIX = "/v/hg"
_HG_PROXY_METHODS = ["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"]
_HG_REQ_HEADERS = ("accept", "accept-language", "content-type", "range",
                   "if-range", "user-agent")
_HG_RES_HEADERS = ("content-type", "content-length", "content-range",
                   "accept-ranges", "last-modified", "etag", "cache-control",
                   "content-disposition")
_HG_BLOCK_TAIL = ("admin", "/admin")

_HG_UI_OFF_HTML = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<body style="margin:0;display:flex;align-items:center;justify-content:center;height:100vh;
font-family:system-ui,-apple-system,'Segoe UI',sans-serif;background:#faf8f5;color:#4a4136">
<div style="text-align:center;padding:24px">
<div style="font-size:15px;font-weight:600;margin-bottom:8px">红果短剧当前已关闭</div>
<div style="font-size:13px;color:#8a8072">把上方「启用红果短剧」开关打开后即可使用本站页面</div>
</div></body></html>"""


@app.api_route(HG_UI_PREFIX, methods=_HG_PROXY_METHODS)
async def hg_ui_root(request: Request):
    seed = (request.url.query or "")
    loc = HG_UI_PREFIX + "/ui/" + (("?" + seed) if seed else "")
    return Response(status_code=307, headers={"location": loc})


@app.api_route(HG_UI_PREFIX + "/{path:path}", methods=_HG_PROXY_METHODS)
async def hg_ui_proxy(path: str, request: Request):
    """红果内核网页版的透明反向代理（管理台独立页 iframe 用）。"""
    if not _hg_on():
        return Response(_HG_UI_OFF_HTML, media_type="text/html; charset=utf-8")
    tail = "/" + str(path or "").lstrip("/")
    if tail.strip("/") in _HG_BLOCK_TAIL or tail.startswith("/admin/"):
        return Response("forbidden", status_code=403)
    # 内核静态层只在根下取文件（/ui 是入口，页内资源全是相对路径），
    # 因此 /ui/xxx 一律折回根下 /xxx，避免 /ui/app.js 这类请求 404。
    if tail == "/ui/":
        tail = "/ui"
    elif tail.startswith("/ui/"):
        tail = tail[3:]
    root = _hg_kernel_root()
    if not root:
        return Response("红果内核未就绪", status_code=503, media_type="text/plain")
    qs = request.url.query
    url = root.rstrip("/") + tail + (("?" + qs) if qs else "")
    headers = {k: v for k, v in request.headers.items()
               if k.lower() in _HG_REQ_HEADERS}
    try:
        headers.update(await hgi.relay_headers())
    except Exception:  # noqa: BLE001
        _log.debug("红果网页版透传取鉴权头失败", exc_info=True)
    body = await request.body()
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=180.0))
    try:
        upstream = await client.send(
            client.build_request(request.method, url, headers=headers,
                                 content=body),
            stream=True)
    except Exception as exc:  # noqa: BLE001
        await client.aclose()
        return Response(f"红果内核不可达：{exc}", status_code=502,
                        media_type="text/plain")
    out = {k: v for k, v in upstream.headers.items()
           if k.lower() in _HG_RES_HEADERS}

    async def _pump():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            try:
                await upstream.aclose()
            finally:
                await client.aclose()

    return StreamingResponse(_pump(), status_code=upstream.status_code,
                             headers=out,
                             media_type=upstream.headers.get("content-type"))


@app.get("/_ext/healthz")
async def healthz():
    return {"ok": True, "service": "movie-ext", "upstream": _up_status()}


def _up_status() -> str:
    return "unknown"


# ------------------------------------------------------------- 管理 API

@app.get("/v/api/ext/whoami")
async def ext_whoami(request: Request):
    """回显当前请求被判定为哪种客户端，供在出问题的设备上打开管理台自检。"""
    cl = _client_of(request)
    return {"code": 0, "msg": "", "data": {
        "kind": cl.kind, "label": cl.label, "is_tv": cl.is_tv,
        "is_mobile": cl.is_mobile, "is_web": cl.is_web,
        "strict_card": cl.strict_card,
        "ua": request.headers.get("user-agent", "")}}


@app.get("/v/api/ext/live")
async def ext_live(request: Request):
    """实时播放诊断：各端最近请求、当前播放会话、转发来源与错误。"""
    return {"code": 0, "msg": "", "data": livemod.snapshot()}


@app.post("/v/api/ext/live/clear")
async def ext_live_clear(request: Request):
    livemod.reset()
    return {"code": 0, "msg": "", "data": True}


@app.get("/v/api/ext/titles-cache")
async def ext_titles_cache(request: Request):
    """在线资源缓存 titles.json 的条数/字节（管理页性能卡，issue #42）。
    文件超过配置字节上限时，顺手调度一次后台裁剪落盘（重启后打开管理页即自动瘦身）。"""
    try:
        p = store._state
        size = p.stat().st_size if p.exists() else 0
    except Exception:
        size = 0
    with store._lock:
        entries = len(store._titles)
        dirty = bool(store._dirty)
    try:
        import store as _storemod
        _, max_bytes, _ = _storemod._cache_cfg()
        if max_bytes > 0 and size > max_bytes and not dirty:
            with store._lock:
                store._dirty = True
            store._schedule_flush()
    except Exception:
        pass
    return {"code": 0, "entries": entries, "bytes": size, "dirty": dirty}


@app.post("/v/api/ext/titles-cache/clear")
async def ext_titles_cache_clear(request: Request):
    """清空在线资源缓存并重启服务（慢盘用户搜索退化时一键回到冷态，issue #42）。"""
    try:
        store.close()
        with store._lock:
            store._titles, store._orig = {}, {}
            store._ep_index, store._media_index = {}, {}
            store._dirty = False
        try:
            store._state.unlink(missing_ok=True)
        except Exception:
            pass
    except Exception as exc:
        return {"code": 5000, "msg": f"清空失败：{exc}"}

    def _restart():
        import os
        time.sleep(1.2)
        os.system("systemctl restart movie-ext >/dev/null 2>&1 &")

    threading.Thread(target=_restart, daemon=True).start()
    return {"code": 0, "msg": "已清空，服务重启中"}


def _cache_sizes() -> dict:
    """各类可清缓存的体积/条数（管理页缓存管理卡）。"""
    out = {}
    try:
        p = store._state
        out["titles"] = {"bytes": p.stat().st_size if p.exists() else 0,
                         "entries": len(store._titles), "label": "在线资源缓存"}
    except Exception:
        out["titles"] = {"bytes": 0, "entries": 0, "label": "在线资源缓存"}
    try:
        cp = chartmod.STATE
        out["charts"] = {"bytes": cp.stat().st_size if cp.exists() else 0,
                         "label": "热门榜单缓存"}
    except Exception:
        out["charts"] = {"bytes": 0, "label": "热门榜单缓存"}
    with catalog._lock:
        out["catalog"] = {"routes": len(catalog._routes),
                          "pages": len(catalog._page_cache),
                          "label": "海量库分类/分页缓存"}
    try:
        out["search"] = {"entries": len(_search_cache), "label": "搜索结果内存缓存"}
    except Exception:
        out["search"] = {"entries": 0, "label": "搜索结果内存缓存"}
    try:
        out["health"] = {"entries": len(sourcehealth.snapshot())
                         if hasattr(sourcehealth, "snapshot") else 0,
                         "label": "源健康画像"}
    except Exception:
        out["health"] = {"entries": 0, "label": "源健康画像"}
    return out


@app.get("/v/api/ext/cache")
async def ext_cache_status(request: Request):
    return {"code": 0, "data": _cache_sizes()}


@app.post("/v/api/ext/cache/clear")
async def ext_cache_clear(request: Request):
    """一键清除指定缓存。targets: search/charts/catalog/titles/health 的子集；
    省略或 ["all"] 清前四项（health 默认保留，避免冷启动选源退化）。"""
    body = await request.json()
    targets = body.get("targets")
    if not targets or targets == ["all"]:
        targets = ["search", "charts", "catalog", "titles"]
    targets = {str(t) for t in targets}
    done, need_restart = [], False
    if "search" in targets:
        _search_cache.clear(); _AGG_CACHE.clear(); done.append("search")
    if "charts" in targets:
        try:
            chart_cache.reset(); done.append("charts")
        except Exception:
            pass
    if "catalog" in targets:
        try:
            catalog.reset(); done.append("catalog")
            _schedule_routes_refresh()
        except Exception:
            pass
    if "health" in targets:
        try:
            sourcehealth.reset(); done.append("health")
        except Exception:
            pass
    if "titles" in targets:
        need_restart = True
        done.append("titles")

        def _clear_titles_restart():
            import os
            try:
                store.close()
                with store._lock:
                    store._titles, store._orig = {}, {}
                    store._ep_index, store._media_index = {}, {}
                    store._dirty = False
                store._state.unlink(missing_ok=True)
            except Exception:
                pass
            time.sleep(1.0)
            os.system("systemctl restart movie-ext >/dev/null 2>&1 &")

        threading.Thread(target=_clear_titles_restart, daemon=True).start()
    return {"code": 0, "data": {"cleared": done, "restart": need_restart},
            "msg": "已清除：" + "、".join(done) + ("，服务重启中" if need_restart else "")}


def _schedule_takeover_disable() -> None:
    """在独立 systemd 单元中停服，避免本进程随请求一起被终止。"""
    import shutil
    import subprocess

    if not shutil.which("systemd-run") or not shutil.which("systemctl"):
        raise RuntimeError("当前系统不支持 systemd 服务管理")
    cmd = [
        "systemd-run", "--no-block", "--unit", "movie-ext-disable", "--collect",
        "--description", "movie-ext disable takeover",
        "--property=Type=oneshot", "/bin/sh", "-c",
        "sleep 2 && exec systemctl disable --now movie-ext.service",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=10)


@app.post("/v/api/ext/takeover/disable")
async def ext_takeover_disable(request: Request):
    """显式关闭接管；supervise 退出时负责恢复官方 socket。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if request.headers.get("x-fnmedia-admin") != "1" or body.get("confirm") is not True:
        return JSONResponse({"ok": False, "code": 403,
                             "msg": "需要在管理页显式确认后才能关闭接管"},
                            status_code=403)
    try:
        await asyncio.to_thread(_schedule_takeover_disable)
    except Exception as exc:
        return JSONResponse({"ok": False, "code": 503,
                             "msg": f"调度关闭接管失败：{exc}"},
                            status_code=503)
    return {"ok": True, "accepted": True, "restore": "app_center"}


def _app_version() -> str:
    """当前应用版本号（供前端展示，读不到时回退 0.0.0）。"""
    try:
        return updater.current_version() or "0.0.0"
    except Exception:
        return "0.0.0"


_BOOT_TS = time.time()


@app.get("/v/api/ext/ping")
async def ext_ping():
    """最轻的自检口：不读配置、不加锁、不碰转码器。

    用来回答「应用到底活着没有」——管理页整屏「读取中」时，浏览器直接打开
    /v/api/ext/ping：能看到 JSON 就是后端活着（问题在某个具体接口），打不开
    或者超时就是进程没起来。
    """
    return {"ok": True, "version": _app_version(),
            "uptime_s": round(time.time() - _BOOT_TS, 1)}


@app.get("/v/api/ext/status")
async def ext_status(request: Request):
    overrides = config.get().get("source_priority") or {}
    priorities = {s["id"]: providers.source_priority(s, overrides)
                  for s in config.all_sources()}
    return {"ok": True,
            "takeover_active": True,
            "version": _app_version(),
            "config": {k: v for k, v in config.get().items() if k != "admin_token"},
            "source_priority": priorities,
            "cached_titles": len(store._titles),
            "hot": hot_cache.status(),
            "charts": chart_cache.status(),
            "catalog": catalog.status()}


# --------------------------------------------------------------- 版本更新
@app.get("/v/api/ext/update/check")
async def ext_update_check(request: Request):
    force = request.query_params.get("force") in ("1", "true", "yes")
    return await updater.check(force=force)


@app.get("/v/api/ext/update/status")
async def ext_update_status(request: Request):
    return updater.status()


@app.post("/v/api/ext/update/channel")
async def ext_update_channel(request: Request):
    """切换更新通道（stable=正式版 / beta=含预发布）并立即按新通道重新检查。
    Moo 商店始终只推正式版；beta 通道由本更新器直连 GitHub Release 提供。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    ch = str(body.get("channel", "")).strip().lower()
    if ch not in ("stable", "beta"):
        return JSONResponse({"code": 400, "msg": "channel 须为 stable 或 beta"},
                            status_code=400)
    if config.get().get("update_channel") != ch:
        config.save({"update_channel": ch})
    return await updater.check(force=True)


@app.get("/v/api/ext/tmdb/test")
async def ext_tmdb_test(request: Request):
    """测试 TMDB 连接与 key 有效性（官方 API 搜索一部已知影片）。"""
    import tmdb
    if not tmdb._key():
        return {"code": 1, "msg": "未配置 TMDB API Key"}
    res = await asyncio.to_thread(tmdb._get, "/search/movie",
                                  {"query": "Inception"})
    if res and res.get("results"):
        return {"code": 0, "msg": "TMDB 连接正常",
                "enabled": tmdb.enabled()}
    return {"code": 1, "msg": "TMDB 连接失败或 Key 无效"}


@app.get("/v/api/ext/douban/test")
async def ext_douban_test(request: Request):
    """测试豆瓣移动公开接口（免 Key，仅官方 subject_suggest）。"""
    import douban
    import urllib.parse

    def _test():
        with douban._new_client() as cli:
            return douban._get(
                cli, douban._SUGGEST + "?" + urllib.parse.urlencode(
                    {"q": "Inception"}), "https://movie.douban.com/")
    rows = await asyncio.to_thread(_test)
    if isinstance(rows, list) and rows:
        return {"code": 0, "msg": "豆瓣连接正常（免 Key）",
                "enabled": douban.enabled()}
    return {"code": 1, "msg": "豆瓣连接失败"}


@app.post("/v/api/ext/update/now")
async def ext_update_now(request: Request):
    # 仅管理台显式触发；下载校验后交给 fnOS 应用中心正规升级（会短暂重启服务）。
    # 该动作具备系统级副作用，要求显式确认 + 自定义头（跨站简单请求无法携带，
    # 起到 CSRF 防护作用）；只读的检查/状态接口不加此限制。
    try:
        body = await request.json()
    except Exception:
        body = {}
    if request.headers.get("x-fnmedia-admin") != "1" or body.get("confirm") is not True:
        return JSONResponse({"code": 403,
                             "msg": "需要在管理页显式确认后才能执行更新"},
                            status_code=403)
    return await updater.start_update()


@app.post("/v/api/ext/source/priority")
async def ext_source_priority(request: Request):
    body = await request.json()
    mapping = body.get("priority") if isinstance(body.get("priority"), dict) else body
    ok, msg = config.set_source_priority(mapping if isinstance(mapping, dict) else {})
    if "prefer_quality_source" in body:
        config.save({"prefer_quality_source": bool(body["prefer_quality_source"])})
    return {"code": 0 if ok else 400, "msg": msg,
            "data": {"source_priority": config.source_priorities()}}


def _hg_vlib_count():
    """红果短剧库真实条目数：优先 hgi 聚合快照总量，其次各板块计数缓存之和。

    取不到真实数据时返回 None（管理台条目列显示「—」），绝不谎报 0。
    只有「红果数据源一个都没开」这种明确无内容的情况才返回 0。
    """
    try:
        rows = hgi._SRC_AGG.get("rows") or []
        if rows:
            return len(rows)
    except Exception:  # noqa: BLE001
        pass
    # 聚合快照缺失（冷启动 / 预热超时）时退到各板块计数缓存之和
    total = 0
    try:
        for _st in list(hgi._SRC_COUNTS.values()):
            try:
                total += int((_st or {}).get("n") or 0)
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        total = 0
    if total > 0:
        return total
    try:
        if not hgi.enabled_sources():
            return 0  # 红果数据源全部关闭：确实没有条目
    except Exception:  # noqa: BLE001
        pass
    return None  # 有数据源但本轮没取到数：按未知处理，不显示 0


def _standalone_vlib_count(src: dict):
    """单源独立库真实条目数：按该源跨四类累加 catalog 只读缓存的路由总量。

    纯读缓存，不发起任何网络预热；没有任何可用路由数据（或累加结果为 0）
    时返回 None（管理台条目列显示「—」），绝不谎报 0，异常不外抛。
    """
    scope = str((src or {}).get("id") or "")
    if not scope:
        return None
    try:
        if not catalog.standalone_available(scope):
            return None  # 该源四类都没有路由缓存：条目未知
        pool = list(catalogmod.CATALOG_CATEGORIES)
        if features.ADULT and src.get("adult"):
            pool = pool + [(catalogmod.ADULT_CAT, "", "")]
        total = 0
        for cat, _t, _c in pool:
            if not catalog.available(cat, scope):
                continue
            try:
                total += int(catalog.total(cat, scope) or 0)
            except Exception:  # noqa: BLE001
                continue
        return total or None
    except Exception:  # noqa: BLE001
        return None


def _virtual_lib_list() -> list[dict]:
    """供管理台展示的虚拟媒体库清单（榜单/海量/单源/加固/网盘），含显隐与排序。"""
    out = []
    out.append({"guid": T4_LIB_GUID, "key": "t4", "title": T4_LIB_TITLE,
                "kind": "t4", "group": "t4", "group_on": bool(_t4_sources()),
                "count": len(_t4_sources())})
    # 榜单四库
    for cat, title, _c in chartmod.CHART_CATEGORIES:
        out.append({"guid": CHART_LIB_GUIDS[cat],
                    "key": vlibs.make_key(vlibs.K_CHART, cat),
                    "title": title, "kind": "chart",
                    "group_on": charts_enabled(),
                    "count": len(chart_cache.items(cat))})
    # 海量四库
    for cat, title, _c in catalogmod.CATALOG_CATEGORIES:
        out.append({"guid": CATALOG_LIB_GUIDS[cat],
                    "key": vlibs.make_key(vlibs.K_CATALOG, cat),
                    "title": title, "kind": "catalog",
                    "group_on": catalog_enabled() and catalog.available(cat),
                    "count": catalog.total(cat) if catalog.available(cat) else 0})
    # 单源独立库
    for s in standalone_sources_active():
        out.append({"guid": standalone_lib_guid(s["id"]),
                    "key": vlibs.make_key(vlibs.K_STANDALONE, s["id"]),
                    "title": standalone_lib_name(s), "kind": "standalone",
                    "group_on": True, "source": s["id"],
                    "count": _standalone_vlib_count(s)})

    # 红果短剧：只有一张库卡；六个数据源是库内内容开关，不再各成一张库
    out.append({"guid": hgi.LIB_GUID, "key": vlibs.K_HONGGUO,
                "title": hgi.lib_title(), "kind": "hongguo",
                "group": "hongguo", "group_on": _hg_on(),
                "count": _hg_vlib_count(),
                "source": "short_play", "source_name": "短剧"})
    for _cl in customlibs.libs():
        out.append({"guid": _cl["guid"],
                    "key": vlibs.make_key(vlibs.K_CUSTOM, _cl["id"]),
                    "title": _cl["title"], "kind": "custom",
                    "group": "custom", "group_on": True,
                    "count": _cl_count(_cl), "cid": _cl["id"],
                    "cat": _cl["cat"], "mode": _cl["mode"]})
    hidden = vlibs.hidden_libs()
    pinned = config.pinned_lib_guids()
    order = vlibs.lib_order()
    for d in out:
        d["hidden"] = d["key"] in hidden
        d["pinned"] = d["guid"] in pinned
        try:
            d["order"] = order.index(d["key"])
        except ValueError:
            d["order"] = -1
    # 默认顺序输出（管理端可据 order 自行排）
    return out


@app.get("/v/api/ext/libs")
async def ext_libs(request: Request):
    # 管理台库列表要显示真实条目：红果合并快照做一次短超时预热（有缓存则秒回），
    # 自建库的目录路由按需后台补建，避免冷启动条目列一直是 0。
    if _hg_on():
        try:
            await asyncio.wait_for(hgi.lib_pool_all(limit=200), timeout=2.5)
        except Exception:  # noqa: BLE001
            pass
    if catalog_enabled() and catalog.routes_stale() and not catalog._refreshing:
        asyncio.create_task(catalog.refresh_routes(config.enabled_sources()))
    return {"code": 0, "msg": "", "data": {
        "hot_enabled": charts_enabled(),
        "catalog_enabled": catalog_enabled(),
        "placement": vlibs.lib_placement_default(),
        "anchor": vlibs.lib_anchor(),
        "order": vlibs.lib_order(),
        "libs": _virtual_lib_list()}}


@app.get("/v/api/ext/lib/custom")
async def ext_lib_custom_list():
    """自建「影视分类」库清单 + 可选分类/来源。"""
    items = []
    for d in customlibs.libs():
        d = dict(d)
        d["count"] = _cl_count(d)
        d["target_guid"] = _cl_target_guid(d)
        d["key"] = vlibs.make_key(vlibs.K_CUSTOM, d["id"])
        d["hidden"] = vlibs.is_hidden(d["key"])
        items.append(d)
    data = customlibs.options()
    data["items"] = items
    return {"code": 0, "msg": "", "data": data}


@app.post("/v/api/ext/lib/custom/create")
async def ext_lib_custom_create(request: Request):
    """新建：{title, cat, mode}。cat=movie/tv/anime/variety，mode=chart/catalog。"""
    body = await request.json()
    ok, res = customlibs.create(body.get("title"), body.get("cat"), body.get("mode"))
    if not ok:
        return JSONResponse({"code": 400, "msg": str(res), "data": None})
    res = dict(res)
    res["target_guid"] = _cl_target_guid(res)
    _log.info("自建分类库已创建 id=%s title=%s cat=%s mode=%s",
              res["id"], res["title"], res["cat"], res["mode"])
    return {"code": 0, "msg": "", "data": res}


@app.post("/v/api/ext/lib/custom/rename")
async def ext_lib_custom_rename(request: Request):
    """改名：{id, title}"""
    body = await request.json()
    ok, msg = customlibs.rename(str(body.get("id") or ""), body.get("title"))
    if not ok:
        return JSONResponse({"code": 400, "msg": msg, "data": None})
    return {"code": 0, "msg": "", "data": {"title": msg}}


@app.post("/v/api/ext/lib/custom/delete")
async def ext_lib_custom_delete(request: Request):
    """删除：{id}（只删库卡与配置，不动内建榜单/海量库，也不碰官方媒体库）"""
    body = await request.json()
    cid = str(body.get("id") or "")
    lib = customlibs.get_by_id(cid)
    if not lib or not customlibs.delete(cid):
        return JSONResponse({"code": 400, "msg": "分类库不存在", "data": None})
    try:
        vlibs.set_hidden(vlibs.make_key(vlibs.K_CUSTOM, cid), False)
    except Exception:  # noqa: BLE001
        pass
    _log.info("自建分类库已删除 id=%s title=%s", cid, lib.get("title"))
    return {"code": 0, "msg": "", "data": {"id": cid}}


@app.get("/v/api/ext/lib/live")
async def ext_lib_live():
    """媒体库页「最近同步 / 状态」数据：每张虚拟库的真实访问时间与失败原因。"""
    try:
        snap = libsync.snapshot()
        summ = libsync.summary()
    except Exception:  # noqa: BLE001
        snap, summ = {}, {"last_sync": 0, "libs": 0}
    return {"code": 0, "msg": "", "data": {"libs": snap, "summary": summ}}


@app.post("/v/api/ext/lib/sync")
async def ext_lib_sync(request: Request):
    """对单张虚拟库触发同步：榜单刷缓存、海量重建路由、其余标记时间戳。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    key = str((body or {}).get("key") or "").strip()
    if not key:
        return {"code": -1, "msg": "缺少库键", "data": None}
    kind, _, ident = key.partition(":")
    err = ""
    hg_n = None  # 红果同步实测到的条目数；None=没取到数
    libsync.mark_syncing(key, True)
    try:
        if kind == vlibs.K_CHART:
            await chart_cache.refresh(force=True)
        elif kind == vlibs.K_CATALOG:
            await asyncio.wait_for(
                catalog.refresh_routes(config.enabled_sources()), timeout=90)
        elif kind == vlibs.K_CUSTOM:
            _cl = customlibs.get_by_id(ident) or {}
            if (_cl.get("mode") or "chart") == "catalog":
                await asyncio.wait_for(
                    catalog.refresh_routes(config.enabled_sources()), timeout=90)
            else:
                await chart_cache.refresh(force=True)
        elif kind == vlibs.K_HONGGUO:
            # 红果库无独立预取接口：进入一次库列表即完成预热（与影视端打开库同效）。
            # 客户端画像必须真实传入：_hg_library_list 内 normalize_cards 依赖它，
            # 传 None 会抛 'NoneType' object has no attribute 'strict_card'。
            try:
                hg_client = _client_of(request)
            except Exception:  # noqa: BLE001
                hg_client = None
            if hg_client is None:
                hg_client = clientmod.Client(
                    kind=clientmod.TV, is_tv=True, strict_card=True)
            try:
                hg_n = len(await hgi.lib_pool_all(limit=200) or [])
            except Exception:  # noqa: BLE001
                hg_n = None
            await asyncio.wait_for(_hg_library_list(
                request, {"page": 1, "page_size": 20}, hg_client,
                ident or "short_play"), timeout=30)
        # t4 / standalone / guard 类：无主动预取接口，仅记录一次同步时间
    except asyncio.TimeoutError:
        err = "同步超时"
    except Exception as exc:  # noqa: BLE001
        err = str(exc) or "同步失败"
    if err:
        libsync.mark_error(key, err)
        return {"code": -1, "msg": err, "data": libsync.get(key)}
    libsync.mark_access(key)
    # 回带真实条目数，让管理台的「同步完成」提示能直接反映同步结果
    msg = "已更新"
    if kind == vlibs.K_HONGGUO:
        _n = hg_n if hg_n is not None else _hg_vlib_count()
        if _n:
            msg = f"{_n} 个条目"
        elif _n == 0:
            msg = "未取到条目，请确认红果数据源已开启"
        else:
            msg = "已提交同步，条目数稍后刷新"
    elif kind == vlibs.K_CUSTOM:
        _n = _cl_count(customlibs.get_by_id(ident) or {})
        msg = f"{_n} 个条目" if _n else "分类路由仍在建立，稍后重试"
    return {"code": 0, "msg": msg, "data": libsync.get(key)}


@app.post("/v/api/ext/lib/visibility")
async def ext_lib_visibility(request: Request):
    """单库显示开关：{key, hidden:true|false}"""
    body = await request.json()
    key = str(body.get("key") or "").strip()
    if not key:
        return JSONResponse({"code": 400, "msg": "缺少 key", "data": None})
    vlibs.set_hidden(key, bool(body.get("hidden")))
    return {"code": 0, "msg": "",
            "data": {"hidden": sorted(vlibs.hidden_libs())}}


@app.post("/v/api/ext/lib/order")
async def ext_lib_order(request: Request):
    """调整虚拟库顺序与相对本地库位置。

    入参：{order:[key...], placement:"front"|"back"}（均可选）
    """
    body = await request.json()
    if isinstance(body.get("order"), list):
        vlibs.set_order([str(x) for x in body["order"]])
    placement = str(body.get("placement") or "").strip()
    if placement in ("front", "back", "after"):
        patch = {"lib_placement": placement}
        if "anchor" in body:
            patch["lib_anchor"] = str(body.get("anchor") or "")[:120]
        config.save(patch)
    return {"code": 0, "msg": "", "data": {
        "order": vlibs.lib_order(),
        "placement": vlibs.lib_placement_default(),
        "anchor": vlibs.lib_anchor()}}


@app.get("/v/api/ext/local-libs")
async def ext_local_libs(request: Request):
    """飞牛本地媒体库清单（复用当前浏览器登录态向官方查询），供排序锚点选择。"""
    try:
        up = await forward_upstream(request)
        payload = await _json_from_upstream(up)
        rows = (payload or {}).get("data")
        virt = _all_virtual_guids()
        out = []
        if isinstance(rows, list):
            for d in rows:
                if d.get("guid") in virt:
                    continue
                out.append({"guid": d.get("guid"), "title": d.get("title") or ""})
        return {"code": 0, "msg": "", "data": out}
    except Exception as exc:
        return {"code": 0, "msg": "", "data": [], "note": str(exc)[:120]}


def _all_virtual_guids() -> set:
    g = set(CHART_LIB_GUIDS.values()) | set(CATALOG_LIB_GUIDS.values()) | \
        {standalone_lib_guid(s["id"]) for s in config.all_sources()}
    return g


# ------------------------------------------------------------ 子账号授权
@app.get("/v/api/ext/accounts")
async def ext_accounts(request: Request):
    """列出飞牛影视账号及其库授权，供管理页配置。"""
    users = fnusers.list_users()
    acl = vlibs._acl()
    for u in users:
        u["acl"] = acl.get(u["guid"])  # None=默认；[]=全禁
    return {"code": 0, "msg": "", "data": {
        "users": users,
        "default_visible": bool(config.get().get("acl_default_visible", True)),
        "default_online": bool(config.get().get("acl_default_online", True)),
        "libs": [{"key": d["key"], "title": d["title"]}
                 for d in _virtual_lib_list()]}}


@app.post("/v/api/ext/account/acl")
async def ext_account_acl(request: Request):
    """设置账号授权：{guid, allow:[key...含可选 __online__]|null, default_visible?, default_online?}"""
    body = await request.json()
    guid = str(body.get("guid") or "").strip()
    if guid:
        try:
            if any(u.get("guid") == guid and u.get("is_admin")
                   for u in fnusers.list_users()):
                return JSONResponse({"code": 403,
                                     "msg": "管理员账号始终可见，无需单独授权",
                                     "data": None})
        except Exception:
            _log.warning("acl: 校验管理员身份失败", exc_info=True)
        allow = body.get("allow")
        if allow is None:
            vlibs.set_account_acl(guid, None)
        elif isinstance(allow, list):
            vlibs.set_account_acl(guid, [str(x) for x in allow])
        else:
            return JSONResponse({"code": 400, "msg": "allow 须为数组或 null",
                                 "data": None})
    patch = {}
    if "default_visible" in body:
        patch["acl_default_visible"] = bool(body["default_visible"])
    if "default_online" in body:
        patch["acl_default_online"] = bool(body["default_online"])
    if patch:
        config.save(patch)
    return {"code": 0, "msg": "", "data": {"acl": vlibs._acl()}}


@app.post("/v/api/ext/lib/pin")
async def ext_lib_pin(request: Request):
    body = await request.json()
    guid = str(body.get("guid") or "")
    on = bool(body.get("pinned"))
    ok, msg = config.set_lib_pinned(guid, on)
    return {"code": 0 if ok else 400, "msg": msg,
            "data": {"pinned_libs": sorted(config.pinned_lib_guids())}}


@app.post("/v/api/ext/hot/refresh")
async def ext_hot_refresh(request: Request):
    await chart_cache.refresh(force=True)
    try:
        if catalog.routes_stale():
            await asyncio.wait_for(
                catalog.refresh_routes(config.enabled_sources()), timeout=90)
    except Exception:
        pass
    return {"code": 0, "msg": "", "data": chart_cache.status()}


@app.get("/v/api/ext/online")
async def ext_online(q: str = "", limit: int = 200):
    items = []
    for g, b in store._titles.items():
        items.append({
            "guid": g, "title": b.get("title"), "year": b.get("year"),
            "area": b.get("area"), "remarks": b.get("remarks"),
            "score": b.get("score"), "provider": b.get("online_id", "").split(":")[0],
            "episodes": sum(len(e) for e in b.get("lines", {}).values()),
            "poster": b.get("poster"),
        })
    items.sort(key=lambda x: x.get("year") or "", reverse=True)
    if q:
        items = [x for x in items if q.lower() in (x["title"] or "").lower()]
    return {"code": 0, "data": items[:limit]}


@app.post("/v/api/ext/config")
async def ext_set_config(request: Request):
    body = await request.json()
    allowed = {
        "max_per_keyword", "filter_junk", "junk_keywords", "online_first",
        "hot_library_enabled", "hot_library_title", "hot_limit",
        "hot_per_source", "hot_pages_per_source", "hot_refresh_interval",
        "titles_cache_max_entries", "titles_cache_max_mb",
        "titles_flush_debounce",
        "catalog_library_enabled",
        "t4_library_enabled",
        "hongguo_enabled",
        "hongguo_library_title",
        "hongguo_host", "hongguo_port",
        "hongguo_quality",
        "hongguo_transcode", "hongguo_transcode_clients",
        "hongguo_transcode_height", "hongguo_transcode_bitrate",
        "hongguo_transcode_cache_mb",
        "hongguo_transcode_auto",
        "hongguo_transcode_list", "hongguo_direct_list",
        "hongguo_tv_delivery",
        "hongguo_search_limit", "hongguo_page_size",
        "hongguo_timeout",
        "hongguo_throttle_ms", "hongguo_cache_ttl", "hongguo_cover_proxy",
        "prefer_quality_source",
        "auto_best_source",
        "line_fastest", "line_fastest_max", "line_fastest_timeout",
        "line_fastest_prefer", "line_fastest_budget", "main_ready_budget",
        "line_autofail",
        "browse_fill_lines_enabled",
        "prewarm_mode",
        "direct_play_enabled", "direct_play_probe",
        "update_proxy", "update_channel",
        "tmdb_enabled", "tmdb_api_key", "tmdb_libs", "douban_enabled",
    }
    patch = {k: v for k, v in body.items() if k in allowed}
    # —— 红果短剧接管参数钳制：库名/内核地址/端口/画质/并入上限/超时/节流/缓存 ——
    if "hongguo_library_title" in patch:
        # 只存可读名称文字，🍎 前缀由 hginject.build_lib_title 统一强制拼接
        import hginject as _hgi
        _rawname = str(patch["hongguo_library_title"]).strip()[:20]
        patch["hongguo_library_title"] = (
            _hgi._strip_leading_icon(_rawname) or _hgi.DEFAULT_LIB_NAME)
    if "hongguo_host" in patch:
        hh = str(patch["hongguo_host"]).strip()[:64]
        patch["hongguo_host"] = (
            hh if re.fullmatch(r"[0-9A-Za-z_.:-]{1,64}", hh) else "127.0.0.1")
    for _hk, _hlo, _hhi, _hcast in (
            ("hongguo_port", 1, 65535, int),
            ("hongguo_search_limit", 1, 100, int),
            ("hongguo_page_size", 1, 200, int),
            ("hongguo_throttle_ms", 0, 5000, int),
            ("hongguo_timeout", 2.0, 60.0, float),
            ("hongguo_cache_ttl", 0.0, 86400.0, float)):
        if _hk in patch:
            try:
                patch[_hk] = _hcast(max(_hlo, min(_hhi, _hcast(patch[_hk]))))
            except (TypeError, ValueError):
                patch.pop(_hk, None)
    if "hongguo_port" in patch:
        patch["hongguo_port"] = int(patch["hongguo_port"])
    if "hongguo_quality" in patch:
        hq = str(patch["hongguo_quality"]).strip().lower()
        patch["hongguo_quality"] = (
            hq if hq in hgi.QUALITY_CHOICES else hgi.PREFER_H264)
    if "hongguo_transcode" in patch:
        patch["hongguo_transcode"] = bool(patch["hongguo_transcode"])
    if "hongguo_transcode_clients" in patch:
        raw = patch.get("hongguo_transcode_clients") or []
        if isinstance(raw, str):
            raw = raw.replace("，", ",").split(",")
        got = [str(x).strip().lower() for x in raw]
        # 一个都不勾是合法状态＝全部直连；不能再兜成 ["tv"]，那等于偷偷替用户转码。
        patch["hongguo_transcode_clients"] = [
            g for g in got if g in hgtrans.KIND_GROUPS]
    if "hongguo_transcode_height" in patch:
        try:
            patch["hongguo_transcode_height"] = max(
                360, min(1080, int(patch["hongguo_transcode_height"] or 720)))
        except (TypeError, ValueError):
            patch["hongguo_transcode_height"] = 720
    if "hongguo_transcode_bitrate" in patch:
        try:
            patch["hongguo_transcode_bitrate"] = max(
                400, min(8000, int(patch["hongguo_transcode_bitrate"] or 1800)))
        except (TypeError, ValueError):
            patch["hongguo_transcode_bitrate"] = 1800
    if "hongguo_transcode_cache_mb" in patch:
        try:
            patch["hongguo_transcode_cache_mb"] = max(
                64, min(8192, int(patch["hongguo_transcode_cache_mb"] or 1024)))
        except (TypeError, ValueError):
            patch["hongguo_transcode_cache_mb"] = 1024
    if "hongguo_cover_proxy" in patch:
        patch["hongguo_cover_proxy"] = bool(patch["hongguo_cover_proxy"])
    if "hongguo_transcode_auto" in patch:
        patch["hongguo_transcode_auto"] = bool(patch["hongguo_transcode_auto"])
    if "hongguo_tv_delivery" in patch:
        raw = str(patch["hongguo_tv_delivery"] or "").strip().lower()
        patch["hongguo_tv_delivery"] = (
            raw if raw in ("auto", "hls", "mp4") else "auto")
    for _lk in ("hongguo_transcode_list", "hongguo_direct_list"):
        if _lk in patch:
            raw = patch[_lk]
            if isinstance(raw, str):
                raw = raw.replace("，", ",").replace("\n", ",").split(",")
            got = [str(x).strip()[:48] for x in (raw or []) if str(x).strip()]
            patch[_lk] = got[:16]
    if "prewarm_mode" in patch:
        # 只允许两种预热方式，非法值回退默认 realtime（方案A）
        patch["prewarm_mode"] = "persist" if str(patch["prewarm_mode"]) == "persist" else "realtime"
    if "hot_library_title" in patch:
        patch["hot_library_title"] = str(patch["hot_library_title"]).strip()[:20] or HOT_DEFAULT_TITLE
    if "hot_limit" in patch:
        patch["hot_limit"] = max(60, min(800, int(patch["hot_limit"])))
    if "hot_per_source" in patch:
        patch["hot_per_source"] = max(20, min(240, int(patch["hot_per_source"])))
    if "hot_pages_per_source" in patch:
        patch["hot_pages_per_source"] = max(1, min(10, int(patch["hot_pages_per_source"])))
    if "hot_refresh_interval" in patch:
        patch["hot_refresh_interval"] = max(1 * 3600, min(24 * 3600,
                                                          int(patch["hot_refresh_interval"])))
    # issue #42：titles.json 缓存策略钳制（非法输入忽略该项）
    try:
        if "titles_cache_max_entries" in patch:
            patch["titles_cache_max_entries"] = max(
                100, min(20000, int(patch["titles_cache_max_entries"])))
        if "titles_cache_max_mb" in patch:
            patch["titles_cache_max_mb"] = max(
                0, min(512, float(patch["titles_cache_max_mb"])))
        if "titles_flush_debounce" in patch:
            patch["titles_flush_debounce"] = max(
                0, min(120, float(patch["titles_flush_debounce"])))
    except (TypeError, ValueError):
        for k in ("titles_cache_max_entries", "titles_cache_max_mb",
                  "titles_flush_debounce"):
            patch.pop(k, None)
    if "update_proxy" in patch:
        pu = str(patch["update_proxy"]).strip()[:300]
        patch["update_proxy"] = pu if re.match(r"^(https?|socks5h?)://", pu) else ""
    if "update_channel" in patch:
        ch = str(patch["update_channel"]).strip().lower()
        if ch in ("stable", "beta"):
            patch["update_channel"] = ch
        else:
            patch.pop("update_channel", None)
    if "tmdb_enabled" in patch:
        patch["tmdb_enabled"] = bool(patch["tmdb_enabled"])
    if "douban_enabled" in patch:
        patch["douban_enabled"] = bool(patch["douban_enabled"])
    if "tmdb_api_key" in patch:
        tk = str(patch["tmdb_api_key"]).strip()[:64]
        patch["tmdb_api_key"] = tk if re.match(r"^[0-9a-fA-F]{32}$", tk) or tk == "" else ""
    if "tmdb_libs" in patch:
        # TMDB 识别库白名单：字符串数组（库类型或具体库键）；非法输入忽略该项。
        # 空数组合法=所有库都不识别；后期管理页按库开关写这里。
        vl = patch["tmdb_libs"]
        if isinstance(vl, list):
            patch["tmdb_libs"] = [str(x).strip()[:80] for x in vl
                                  if isinstance(x, str) and str(x).strip()][:200]
        else:
            patch.pop("tmdb_libs", None)
    for _bk in ("direct_play_enabled", "direct_play_probe",
                "browse_fill_lines_enabled"):
        if _bk in patch:
            patch[_bk] = bool(patch[_bk])
    # 红果短剧独立开关：与资源站列表并列的“第二类虚拟内容”总闸，
    # 变化时需刷新虚拟库路由注册（与 sources 变更同等处理）。
    hg_changed = False
    if "hongguo_enabled" in patch:
        patch["hongguo_enabled"] = bool(patch["hongguo_enabled"])
        hg_changed = bool(config.get().get("hongguo_enabled", True)) != \
            patch["hongguo_enabled"]
    sources_changed = False
    if "sources" in body and isinstance(body["sources"], list):
        cur = {s["id"]: s for s in config.all_sources()}
        for ch in body["sources"]:
            sid = ch.get("id")
            if sid in cur:
                if isinstance(ch.get("enabled"), bool) and \
                        cur[sid].get("enabled") != ch["enabled"]:
                    if sid.startswith("drpy-sub-") and features.DRPY:
                        import drpy as _drpy_sync
                        if not _drpy_sync.set_remote_enabled(
                                sid[len("drpy-sub-"):], ch["enabled"]):
                            return JSONResponse(
                                {"code": 409, "msg": "JS 规则脚本未就绪，无法启用",
                                 "data": None}, status_code=409)
                    cur[sid]["enabled"] = ch["enabled"]
                    sources_changed = True
                if isinstance(ch.get("standalone"), bool) and \
                        bool(cur[sid].get("standalone")) != ch["standalone"]:
                    cur[sid]["standalone"] = ch["standalone"] and cur[sid].get("kind") != "t4"
                    sources_changed = True
                if isinstance(ch.get("loose_filter"), bool):
                    cur[sid]["loose_filter"] = ch["loose_filter"]
                if isinstance(ch.get("adult"), bool):
                    cur[sid]["adult"] = ch["adult"] and bool(cur[sid].get("standalone"))
        patch["sources"] = list(cur.values())
    config.save(patch)
    _search_cache.clear(); _AGG_CACHE.clear()
    # 方案B 开关切换：即时启用/停用冠军线记忆持久化
    if "prewarm_mode" in patch:
        try:
            linepredict.set_persist(patch["prewarm_mode"] == "persist")
        except Exception:
            pass
    if sources_changed or hg_changed:
        _schedule_routes_refresh()
    return {"code": 0, "msg": "saved"}


@app.post("/v/api/ext/subscription-proxy")
async def ext_set_subscription_proxy(request: Request):
    """设置/清空「仅拉取订阅资源」的代理（订阅配置与 DRPY JavaScript 规则）。

    播放、搜索、CMS 探测不走此代理。body: {"proxy":"http://user:pass@host:port"或""}
    会即时保存并用该代理探测一次（拉一个轻量 URL），返回连通结果。
    """
    body = await request.json()
    px = str(body.get("proxy", "") or "").strip()
    ok, msg = config.set_subscription_proxy(px)
    if not ok:
        return JSONResponse({"code": 400, "msg": msg}, status_code=400)
    # 实测连通：经该代理拉一个小资源（默认 GitHub generate_204），失败也保存但提示
    test_ok, test_msg = False, ""
    import subfetch
    if px:
        try:
            import httpx as _httpx
            with _httpx.Client(trust_env=False, verify=False, timeout=12,
                               **subfetch._proxy_kwargs(px)) as cli:
                rr = cli.get("https://www.gstatic.com/generate_204")
                test_ok = rr.status_code in (200, 204)
                test_msg = f"HTTP {rr.status_code}"
        except Exception as exc:  # noqa: BLE001
            test_msg = f"{type(exc).__name__}: {str(exc)[:100]}"
    return {"code": 0, "msg": "",
            "data": {"proxy": subfetch.subscription_proxy(),
                     "test_ok": (True if not px else test_ok),
                     "test_msg": ("直连（未设置代理）" if not px else test_msg)}}


@app.post("/v/api/ext/source-proxy")
async def ext_set_source_proxy(request: Request):
    """设置/清空「访问资源站取源」专用代理（搜索/分类/测速/解析；视频流仍直连）。

    issue #30：部分运营商直连资源站超时/被墙。保存后即时用该代理对一个内置源做
    一次轻量测速，返回连通结果（失败也保存，由用户自行决定）。"""
    body = await request.json()
    px = str(body.get("proxy", "") or "").strip()
    ok, msg = config.set_source_proxy(px)
    if not ok:
        return JSONResponse({"code": 400, "msg": msg}, status_code=400)
    # 代理模式：off/on/auto（缺省保持不变）
    if body.get("mode") is not None:
        mok, mmsg = config.set_source_proxy_mode(str(body.get("mode")))
        if not mok:
            return JSONResponse({"code": 400, "msg": mmsg}, status_code=400)
    mode = config.source_proxy_mode()
    # 切换模式或改代理时，清空 auto 学习到的"需代理主机"，避免旧判断残留
    netutil.clear_proxy_hosts()
    test_ok, test_msg = False, ""
    if px:
        try:
            import time as _t
            src = next((s for s in config.enabled_sources()
                        if s.get("api", "").startswith("http")), None)
            api = (src or {}).get("api", "")
            t0 = _t.monotonic()
            async with netutil.async_client(timeout=10.0, px=px) as cli:
                rr = await cli.get(api, params={"ac": "list", "pg": 1},
                                   headers={"User-Agent": "Mozilla/5.0"})
            ms = int((_t.monotonic() - t0) * 1000)
            test_ok = rr.status_code == 200
            test_msg = f"{(src or {}).get('name', api[:30])} HTTP {rr.status_code} / {ms}ms"
        except Exception as exc:  # noqa: BLE001
            test_msg = f"{type(exc).__name__}: {str(exc)[:100]}"
    return {"code": 0, "msg": "",
            "data": {"proxy": netutil.source_proxy(),
                     "mode": mode,
                     "test_ok": (True if not px else test_ok),
                     "test_msg": ("直连（未设置代理）" if not px else test_msg)}}


@app.post("/v/api/ext/junk-keywords")
async def ext_junk_keywords(request: Request):
    body = await request.json()
    if body.get("reset"):
        kws = config.reset_junk_keywords()
    else:
        kws = config.set_junk_keywords(body.get("keywords", []))
    _search_cache.clear(); _AGG_CACHE.clear()
    return {"code": 0, "msg": "saved", "data": {"junk_keywords": kws}}


def _schedule_routes_refresh():
    try:
        if not catalog._refreshing:
            asyncio.create_task(catalog.refresh_routes(config.enabled_sources()))
    except Exception:
        pass


@app.post("/v/api/ext/source/add")
async def ext_source_add(request: Request):
    body = await request.json()
    ok, info = config.add_source(body.get("name", ""), body.get("api", ""),
                                 bool(body.get("enabled", True)),
                                 bool(body.get("standalone", False)))
    if not ok:
        return JSONResponse({"code": 400, "msg": info}, status_code=400)
    _search_cache.clear(); _AGG_CACHE.clear()
    if body.get("standalone"):
        _schedule_routes_refresh()
    return {"code": 0, "msg": "added", "data": {"id": info}}


@app.post("/v/api/ext/source/update")
async def ext_source_update(request: Request):
    """编辑资源站名称 / 订阅(API)链接。自定义源可改链接（id 随地址哈希重建），
    内置源仅允许改名。改后清搜索缓存并刷新海量库路由。"""
    body = await request.json()
    sid = str(body.get("id", ""))
    cur = next((s for s in config.all_sources() if s["id"] == sid), None)
    if not cur:
        return JSONResponse({"code": 404, "msg": "源不存在"}, status_code=404)
    name = body.get("name") if body.get("name") is not None else None
    api = body.get("api") if body.get("api") is not None else None
    if api is not None and cur.get("guard"):
        return JSONResponse({"code": 400, "msg": "加固源订阅请在「TVBox 加固」页管理"},
                            status_code=400)
    try:
        ok, info = config.update_source(sid, name=name, api=api)
    except Exception as exc:
        return JSONResponse({"code": 500, "msg": str(exc)}, status_code=500)
    if not ok:
        return JSONResponse({"code": 400, "msg": info}, status_code=400)
    _search_cache.clear(); _AGG_CACHE.clear()
    _schedule_routes_refresh()
    return {"code": 0, "msg": "ok", "data": {"id": info}}


@app.post("/v/api/ext/source/standalone")
async def ext_source_standalone(request: Request):
    body = await request.json()
    sid = body.get("id", "")
    on = bool(body.get("standalone"))
    target = next((s for s in config.all_sources() if s["id"] == sid), None)
    ok, info = config.set_standalone(sid, on)
    if not ok:
        return JSONResponse({"code": 404, "msg": info}, status_code=404)
    _schedule_routes_refresh()
    return {"code": 0, "msg": "ok"}


@app.post("/v/api/ext/source/loose-filter")
async def ext_source_loose(request: Request):
    body = await request.json()
    sid = body.get("id", "")
    on = bool(body.get("loose_filter"))
    ok, info = config.set_loose_filter(sid, on)
    if not ok:
        return JSONResponse({"code": 404, "msg": info}, status_code=404)
    # 放宽规则变化要清掉该源作用域的页缓存，旧的过滤结果才不会残留
    try:
        with catalog._lock:
            stale = [k for k in catalog._page_cache if k[0] == sid]
        for k in stale:
            catalog._page_cache.pop(k, None)
            for buf in (catalog._dense, catalog._seen_guids,
                        catalog._scanned_page, catalog._dense_count):
                buf.pop(catalog._scope_key(sid, k[1]), None)
    except Exception:
        pass
    _schedule_routes_refresh()
    return {"code": 0, "msg": "ok"}


@app.post("/v/api/ext/source/adult")
async def ext_source_adult(request: Request):
    """标记/取消 18+ 独立库。仅 features.ADULT 开启且源已建独立库时生效。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    sid = str(body.get("id", ""))
    on = bool(body.get("adult"))
    if not features.ADULT:
        return JSONResponse({"code": 403, "msg": "当前构建未启用该特性"},
                            status_code=403)
    if not any(s["id"] == sid for s in config.all_sources()):
        return JSONResponse({"code": 404, "msg": "源不存在"}, status_code=404)
    ok, info = config.set_adult(sid, on)
    if not ok:
        return JSONResponse({"code": 400, "msg": info}, status_code=400)
    # 归属变化会影响分类库与搜索可见性，需清缓存并重建路由
    _search_cache.clear(); _AGG_CACHE.clear()
    _schedule_routes_refresh()
    return {"code": 0, "msg": "ok"}




@app.post("/v/api/ext/source/delete")
async def ext_source_delete(request: Request):
    body = await request.json()
    ok, info = config.remove_source(body.get("id", ""))
    if not ok:
        return JSONResponse({"code": 404, "msg": info}, status_code=404)
    _search_cache.clear(); _AGG_CACHE.clear()
    _schedule_routes_refresh()
    return {"code": 0, "msg": "deleted"}


@app.post("/v/api/ext/source/restore")
async def ext_source_restore(request: Request):
    config.restore_builtin()
    _search_cache.clear(); _AGG_CACHE.clear()
    return {"code": 0, "msg": "restored"}


@app.post("/v/api/ext/source/test")
async def ext_source_test(request: Request):
    body = await request.json()
    api = (body.get("api") or "").strip()
    sid = body.get("id")
    src = next((s for s in config.all_sources() if s["id"] == sid), None)
    if not api and sid:
        if not src:
            return JSONResponse({"code": 404, "msg": "源不存在"}, status_code=404)
        api = src["api"]
    keyword = (body.get("keyword") or "庆余年").strip()
    if src and config._is_android_source(src):
        return {"code": 0, "msg": "", "data": {
            "ok": False, "skipped": True, "error": "安卓运行时已移除，该源不可测试"}}
    if src and src.get("drpy"):
        return {"code": 0, "msg": "", "data": {
            "ok": False, "skipped": True, "error": "DRPY 请在「订阅与 JS 源」使用批量探活"}}
    if src and src.get("catvod"):
        return {"code": 0, "msg": "", "data": {
            "ok": False, "skipped": True, "error": "CATVOD 源暂不支持连接测试"}}
    result = await providers.probe_source(api, keyword=keyword, source=src)
    return {"code": 0, "msg": "", "data": result}


@app.post("/v/api/ext/source/test-all")
async def ext_source_test_all(request: Request):
    """并发探测全部源，返回 [{id,name,...result}]（对齐 v0.2.42 管理台）。"""
    sem = asyncio.Semaphore(4)  # 有界并发，避免一次性打爆多个源站

    async def one(s):
        async with sem:
            try:
                r = None
                if config._is_android_source(s):
                    r = {"ok": False, "skipped": True, "error": "安卓源不可用"}
                elif s.get("drpy"):
                    r = {"ok": False, "skipped": True, "error": "请使用 DRPY 批量探活"}
                elif s.get("catvod"):
                    r = {"ok": False, "skipped": True, "error": "CATVOD 源暂不支持连接测试"}
                if r is None:
                    r = await providers.probe_source(
                        s["api"], keyword="庆余年", source=s)
                if not isinstance(r, dict):
                    r = {}
                r.update(id=s["id"], name=s["name"],
                         enabled=bool(s.get("enabled")),
                         builtin=bool(s.get("builtin")))
                return r
            except Exception:
                return {"id": s.get("id"), "name": s.get("name"),
                        "ok": False, "error": "探测异常",
                        "enabled": bool(s.get("enabled")),
                        "builtin": bool(s.get("builtin"))}
    results = await asyncio.gather(
        *[one(s) for s in config.all_sources()], return_exceptions=True)
    out = [r for r in results if isinstance(r, dict)]
    return {"code": 0, "msg": "", "data": out}


@app.post("/v/api/ext/source/health-check")
async def ext_source_health_check(request: Request):
    """用常见热门关键词批量检测纯 CMS 资源站有效性。

    任一热门词搜到结果即有效；全部搜不到才判失效，并把失效源写入源健康画像
    （record False 累积触发熔断），起播/竞速自动跳过。仅检测纯苹果 CMS 源，
    加固/爬虫等专有源不走此检测。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    # 限制并发，避免一次性打爆源站
    try:
        concurrency = max(1, min(8, int(body.get("concurrency") or 4)))
    except (TypeError, ValueError):
        concurrency = 4
    targets = [s for s in config.all_sources() if _is_pure_cms(s)]
    sem = asyncio.Semaphore(concurrency)

    async def one(s):
        async with sem:
            try:
                r = await providers.probe_source_alive(s)
            except Exception as exc:  # noqa: BLE001
                r = {"alive": False, "ok": False, "status": 0,
                     "elapsed_ms": 0, "count": 0, "sample": "",
                     "error": type(exc).__name__, "hit": "", "tried": []}
            sk = sourcehealth.source_key_of(s.get("id"), s) or s.get("id", "")
            # 回写源健康：仅明确的有效/失效才累计；可访问但无基准热门命中
            # （alive=None）不进入播放熔断，避免误伤小众正常源。
            if sk and r.get("alive") is not None:
                sourcehealth.record(sk, bool(r.get("alive")),
                                    (r.get("elapsed_ms") or 0) / 1000.0)
            return {
                "id": s.get("id"), "name": s.get("name", ""),
                "alive": bool(r.get("alive")), "hit": r.get("hit", ""),
                "tried": r.get("tried", []), "count": r.get("count", 0),
                "elapsed_ms": r.get("elapsed_ms", 0),
                "status": r.get("status", 0), "error": r.get("error", ""),
                "dead": sourcehealth.is_dead(sk) if sk else False,
            }

    results = await asyncio.gather(*[one(s) for s in targets])
    alive_n = sum(1 for r in results if r["alive"])
    return {"code": 0, "msg": "", "data": {
        "total": len(results), "alive": alive_n,
        "dead": len(results) - alive_n,
        "keywords": list(providers.PROBE_HOT_KEYWORDS),
        "results": results}}


@app.post("/v/api/ext/source/probe/start")
async def ext_source_probe_start(request: Request):
    """启动可取消的 CMS 源批量探活（默认并发 4，实时进度）。"""
    import source_probe as _probe
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        concurrency = max(1, min(8, int(body.get("concurrency") or 4)))
    except (TypeError, ValueError):
        concurrency = 4
    targets = [s for s in config.all_sources() if _is_pure_cms(s)]
    return {"code": 0, "msg": "", "data": await _probe.start(
        targets, concurrency=concurrency)}


@app.get("/v/api/ext/source/probe/status")
async def ext_source_probe_status():
    import source_probe as _probe
    return {"code": 0, "msg": "", "data": _probe.status()}


@app.post("/v/api/ext/source/probe/cancel")
async def ext_source_probe_cancel():
    import source_probe as _probe
    return {"code": 0, "msg": "", "data": _probe.cancel()}


def _is_pure_cms(s: dict) -> bool:
    """纯苹果 CMS 源（非 jar 爬虫 / 加固 / dduo / DRPY / T4）。"""
    if s.get("guard") or s.get("spider_src") or s.get("catvod") \
            or s.get("xsrc") or s.get("drpy") or s.get("t4"):
        return False
    if str(s.get("id", "")).startswith(("spider-", "guard-", "drpy-", "t4-")):
        return False
    return bool(str(s.get("api", "")).startswith(("http://", "https://")))


@app.get("/v/api/ext/source/export")
async def ext_source_export():
    """导出纯 CMS 源为可移植 JSON（只含名称/接口/启用/独立库/非过滤等通用字段，
    不含 id/内置标记，便于跨设备导入；jar/加固等不属本页范围）。"""
    out = []
    for s in config.all_sources():
        if not _is_pure_cms(s):
            continue
        out.append({
            "name": s.get("name", ""),
            "api": s.get("api", ""),
            "enabled": bool(s.get("enabled", True)),
            "standalone": bool(s.get("standalone", False)),
            "loose_filter": bool(s.get("loose_filter", False)),
            "adult": bool(s.get("adult", False)) and bool(s.get("standalone", False)),
        })
    return {"code": 0, "msg": "", "data": {"version": 1, "sources": out}}


@app.post("/v/api/ext/source/import-file")
async def ext_source_import_file(request: Request):
    """从导出的 JSON（或含 sources 数组的兼容结构）批量导入纯 CMS 源。
    自动去重（按规范化 API），返回新增/跳过计数；jar/爬虫/加固条目忽略并计数。"""
    body = await request.json()
    raw = body.get("sources")
    if raw is None and isinstance(body.get("data"), dict):
        raw = body["data"].get("sources")
    if not isinstance(raw, list):
        return JSONResponse({"code": 400, "msg": "JSON 需含 sources 数组"},
                            status_code=400)
    added, skipped, noncms = 0, 0, 0
    for it in raw:
        if not isinstance(it, dict):
            continue
        api = str(it.get("api", "")).strip()
        name = str(it.get("name", "")).strip()
        if not api.startswith(("http://", "https://")):
            noncms += 1
            continue
        # 兼容 TVBox 形态：带 jar/csp/type!=0/1 的不当作纯 CMS
        if it.get("jar") or str(it.get("type", "")).strip() not in ("", "0", "1", 0, 1):
            noncms += 1
            continue
        ok, _info = config.add_source(
            name, api, bool(it.get("enabled", True)),
            bool(it.get("standalone", False)))
        if ok:
            added += 1
            if it.get("loose_filter") or it.get("adult"):
                try:
                    sid = config.make_custom_id(api)
                    patch = {}
                    if it.get("loose_filter"):
                        patch["loose_filter"] = True
                    if it.get("adult") and it.get("standalone"):
                        patch["adult"] = True
                    if patch:
                        config.save({sid: patch})
                except Exception:
                    pass
        else:
            skipped += 1
    _search_cache.clear(); _AGG_CACHE.clear()
    if added:
        _schedule_routes_refresh()
    return {"code": 0, "msg": "", "data": {"added": added, "skipped": skipped,
                                            "ignored_noncms": noncms}}



@app.post("/v/api/ext/source/import-tvbox")
async def ext_import_tvbox(request: Request):
    """导入 TVBox 配置中的 CMS 与远程 T4 源。

    入参：{url?} 或 {text?}，外加 standalone（可选）。对候选源做轻量探测，
    CMS 探测通过后导入；T4 只登记来源，不预运行插件。
    """
    import tvbox as tvboxmod
    body = await request.json()
    standalone = bool(body.get("standalone"))
    try:
        if body.get("url"):
            sites, _subs = await tvboxmod.load_remote(str(body["url"]).strip())
        elif body.get("text"):
            cfg = tvboxmod.parse_config_text(str(body["text"]))
            if not cfg:
                return JSONResponse({"code": 400, "msg": "无法解析配置（需为 JSON 或其 base64）"},
                                    status_code=400)
            sites = tvboxmod.extract_sites(cfg)
        else:
            return JSONResponse({"code": 400, "msg": "缺少 url 或 text"}, status_code=400)
    except Exception as exc:
        return JSONResponse({"code": 502, "msg": f"获取配置失败：{type(exc).__name__}"},
                            status_code=502)

    candidates: list[dict] = []
    t4_candidates: list[dict] = []
    seen_api: set[str] = set()
    skipped: list[str] = []
    for s in sites:
        status, norm = tvboxmod.classify_site(s)
        if status == "add_t4":
            t4_candidates.append(norm)
            continue
        if not norm:
            nm = str(s.get("name") or s.get("key") or s.get("api") or "未命名")
            if nm not in skipped:
                skipped.append(nm[:20])
            continue
        key = norm["api"].rstrip("/").lower()
        if key in seen_api:
            continue
        seen_api.add(key)
        candidates.append(norm)

    existing = {s.get("api", "").rstrip("/").lower() for s in config.all_sources()}
    added_names, dup = [], 0
    # 并发探测，最多导入 40 个可用源，避免一次性拉爆
    sem = asyncio.Semaphore(8)

    async def check(c):
        async with sem:
            try:
                probe = await asyncio.wait_for(
                    providers.probe_source(c["api"], timeout=8.0), timeout=10)
            except Exception:
                probe = {"ok": False}
            return c, probe

    checked = await asyncio.gather(*[check(c) for c in candidates[:60]])
    for c, probe in checked:
        key = c["api"].rstrip("/").lower()
        if key in existing:
            dup += 1
            continue
        if not probe.get("ok"):
            skipped.append(c["name"][:20])
            continue
        ok, info = config.add_source(c["name"], c["api"], True, standalone)
        if ok:
            added_names.append(c["name"])
            existing.add(key)
        else:
            dup += 1
        if len(added_names) >= 40:
            break
    t4_report = config.import_t4_sources(t4_candidates)
    if added_names or t4_report["added"]:
        _search_cache.clear(); _AGG_CACHE.clear()
        if standalone:
            _schedule_routes_refresh()
        else:
            # 新源加入后也刷新一次聚合路由，便于海量库覆盖
            _schedule_routes_refresh()
    return {"code": 0, "msg": "", "data": {
        "scanned": len(sites),
        "candidates": len(candidates),
        "added": len(added_names) + t4_report["added"],
        "added_names": added_names + t4_report["added_names"],
        "t4": t4_report,
        "duplicate": dup,
        "skipped": len(skipped),
        "skipped_detail": skipped[:40],
    }}


@app.post("/v/api/ext/source/import-subscription")
async def ext_import_subscription(request: Request):
    """统一导入 TVBox / 影视仓 / OK影视 订阅（一个入口，自动分类、导入即可用）。

    入参：{url?} 或 {text?}，可选 standalone（CMS 源是否同时作独立媒体库）
    与订阅刷新周期。旧客户端传入的 enable_guard 仅为兼容而忽略。

    一份订阅一次解析，按当前主线支持的运行时分流：
      - 标准苹果CMS（type 0/1）与 T4：按既有流程登记/探测；
      - 远程 DRPY JS：由本地 Node 运行时执行，不依赖安卓；
      - csp_*Guard 与普通 csp_ jar：主线已无安卓运行时，只返回识别报告，
        不写库、不启用、不下载 jar，也不探测或启动安卓运行时。
    """
    import tvbox as tvboxmod
    body = await request.json()
    standalone = bool(body.get("standalone"))
    sniffed = False

    try:
        if body.get("builtin"):
            # 内置推荐订阅（如一键导入饭太硬）：在 tvbox 内完成多镜像尝试与解密。
            _builtin = str(body["builtin"]).strip().lower()
            if _builtin == "fantaiying":
                raw_sites, _spider, _base, _used = await tvboxmod.load_fantaiying()
                _subs, _rules = 0, []
            elif _builtin in ("cat_lite", "catlite", "mao_lite"):
                # 内置轻量猫源：纯苹果CMS，无 jar/爬虫，零运行时，full/lite 通用。
                raw_sites, _spider, _base, _used = tvboxmod.load_cat_lite_sync()
                _subs, _rules = 0, []
            else:
                return JSONResponse({"code": 400, "msg": f"未知内置订阅：{_builtin}"},
                                    status_code=400)
        elif body.get("url"):
            raw_sites, _subs, _spider, _base, _rules = await tvboxmod.load_subscription_full(
                url=str(body["url"]).strip())
        elif body.get("text"):
            raw_sites, _subs, _spider, _base, _rules = await tvboxmod.load_subscription_full(
                text=str(body["text"]))
        else:
            return JSONResponse({"code": 400, "msg": "缺少 url 或 text"},
                                status_code=400)
    except Exception as exc:
        # 兜底：用户把「CMS 采集接口地址」当订阅粘进来（形如
        # .../api.php/provide/vod/?ac=list|detail）。它不是订阅配置，解析必然失败，
        # 这里识别成单源后继续走下面的 CMS 登记与探测流程。
        sn = await tvboxmod.sniff_cms_api(str(body.get("url") or body.get("text") or ""))
        if not sn:
            detail = str(exc)[:200]
            # 网络层原因（域名不存在/超时/连不上）直接透出，不再套「格式无法识别」。
            if isinstance(exc, RuntimeError) and "地址无法访问" in detail:
                return JSONResponse({"code": 502, "msg": detail}, status_code=502)
            return JSONResponse({"code": 502,
                                 "msg": f"获取/解析订阅失败：{type(exc).__name__}: {detail}"},
                                status_code=502)
        _log.info("import-subscription: fallback to cms api source %s", sn["api"][:160])
        raw_sites, _subs, _spider, _base, _rules = [sn], 0, {}, "", []
        sniffed = True

    # 采集接口被当成「空配置」解析时不会抛异常，只会得到空 sites，同样兜底一次。
    if not raw_sites:
        sn = await tvboxmod.sniff_cms_api(str(body.get("url") or body.get("text") or ""))
        if sn:
            _log.info("import-subscription: empty config, cms api source %s", sn["api"][:160])
            raw_sites, _subs, _spider, _base, _rules = [sn], 0, {}, "", []
            sniffed = True

    # 合并订阅自带的 m3u8 去广告规则（TVBox/OK影视 Pro rules），去重持久化
    ad_rules_added = 0
    try:
        import adfilter as _adfilter
        ad_rules_added = _adfilter.merge_subscription_rules(_rules or [])
    except Exception:
        _log.info("merge ad rules failed", exc_info=True)

    groups = tvboxmod.classify_subscription(raw_sites, _spider, _base)
    t4_report = config.import_t4_sources(groups.get("t4", []))
    cms_cands = groups["cms"]
    guard_sites = groups["guard"]
    csp_items = groups.get("csp", [])
    drpy_items = groups.get("drpy", [])
    skipped = list(groups["skipped"])

    # ---------- 苹果 CMS：并发探测，通过即加入并启用 ----------
    def _src_key(api: str) -> str:
        """去重键：采集基址 + 传输格式。

        同一套接口会以 at/json、at/xml/、?ac=list、?ac=detail 等写法出现，
        按字符串比会把它们当成不同源，造成影库重复；但 JSON 与 XML 两种
        传输要保留各自一条，所以格式仍参与判重。
        """
        low = (api or "").lower()
        try:
            cands = providers.api_base_candidates(api) or []
            base = cands[0] if cands else api
        except Exception:
            base = api
        base = (base or api or "").rstrip("/").lower()
        fmt = "xml" if re.search(r"at/xml|format=xml", low) else "json"
        return base + "|" + fmt

    existing = {_src_key(s.get("api", "")) for s in config.all_sources()}
    cms_added, cms_dup = [], 0
    cms_failed: list[str] = []
    sem = asyncio.Semaphore(8)

    async def _probe(c):
        async with sem:
            try:
                pr = await asyncio.wait_for(
                    providers.probe_source(c["api"], timeout=8.0), timeout=10)
            except Exception:
                pr = {"ok": False}
            return c, pr

    checked = await asyncio.gather(*[_probe(c) for c in cms_cands[:80]])
    for c, pr in checked:
        key = _src_key(c["api"])
        if key in existing:
            cms_dup += 1
            continue
        if not pr.get("ok"):
            cms_failed.append(c["name"][:20])
            continue
        ok, _info = config.add_source(c["name"], c["api"], True, standalone)
        if ok:
            cms_added.append(c["name"])
            existing.add(key)
        else:
            cms_dup += 1
        if len(cms_added) >= 60:
            break
    for nm in cms_failed:
        tag = nm + "|探测不可达"
        if not any(x.get("name") == nm and x.get("reason") == "探测不可达"
                   for x in skipped):
            skipped.append({"name": nm, "reason": "探测不可达"})

    # ---------- 安卓依赖源：只报告，不接入 ----------
    # Guard 与普通 csp_ 都必须由 Android 执行。主线已移除该运行时，不能再把
    # 这些源登记成“已启用但无数据”的死源，也不能在导入/自动刷新时下载 jar。
    def _unsupported_android_report(items: list[dict]) -> dict | None:
        if not items:
            return None
        report_items = [{
            "key": str(s.get("key") or s.get("api") or ""),
            "name": str(s.get("name") or s.get("key") or "未命名"),
            "enabled": False,
            "reason": "主线已移除安卓运行时",
        } for s in items]
        return {"skipped_runtime": True, "added": 0, "updated": 0,
                "enabled_count": 0, "items": report_items}

    guard_report = _unsupported_android_report(guard_sites)
    csp_report = _unsupported_android_report(csp_items)
    runtime = ({"feature": False, "ready": False, "reason": "主线已移除安卓运行时"}
               if guard_sites or csp_items else None)
    drpy_report = None

    if cms_added or t4_report["added"] or (drpy_report and drpy_report.get("added")):
        _search_cache.clear(); _AGG_CACHE.clear()
        _schedule_routes_refresh()

    sub_url = str(body.get("url") or "").strip()
    if sub_url and not sniffed:
        # 注意别覆盖 _subs：它是 load_subscription_full 返回的子订阅计数，
        # 覆盖成模块会让响应序列化直接 500。
        import subscriptions as _subsmod
        _subsmod.register(sub_url, name=str(body.get("name") or ""),
                          refresh_days=body.get("refresh_days", 1))

    return {"code": 0, "msg": "", "data": {
        "scanned": len(raw_sites),
        "subscriptions": _subs,
        "t4": t4_report,
        "cms": {
            "candidates": len(cms_cands),
            "added": len(cms_added),
            "added_names": cms_added,
            "duplicate": cms_dup,
            "probe_truncated": max(0, len(cms_cands) - 80),
            "add_truncated": max(0, len(cms_cands) - 60),
        },
        "guard": guard_report,
        "csp": csp_report,
        "drpy": drpy_report,
        "runtime": runtime,
        "skipped": len(skipped),
        "skipped_detail": skipped[:60],
        "ad_rules_added": ad_rules_added,
    }}


@app.get("/v/api/ext/subscriptions")
async def ext_subscriptions_list():
    import subscriptions as _subs
    return {"code": 0, "msg": "", "data": _subs.list_subscriptions()}


@app.post("/v/api/ext/subscriptions/refresh-days")
async def ext_subscriptions_refresh_days(request: Request):
    import subscriptions as _subs
    body = await request.json()
    url = str(body.get("url") or "").strip()
    if not url:
        return JSONResponse({"code": 400, "msg": "缺少 url", "data": None},
                            status_code=400)
    return {"code": 0, "msg": "", "data": _subs.set_refresh_days(
        url, body.get("refresh_days", 0))}


@app.post("/v/api/ext/subscriptions/refresh")
async def ext_subscriptions_refresh_now():
    import subscriptions as _subs
    # 与后台调度共用同一导入路径；手动成功会清除失败暂停状态。
    async def _refresh(url: str):
        class _Req:
            async def json(self):
                return {"url": url}
        resp = await ext_import_subscription(_Req())
        if resp.get("code") != 0:
            raise RuntimeError(resp.get("msg") or "订阅刷新失败")
    return {"code": 0, "msg": "", "data": await _subs.refresh_due(_refresh)}


@app.get("/v/api/ext/adfilter/status")
async def ext_adfilter_status():
    """m3u8 去广告状态：总开关 + 动态检测 + 已合并的订阅规则组数/域名数。"""
    import adfilter as _adf
    st = _adf.stats()
    st["dynamic"] = _adf._dynamic_enabled()
    st["cross"] = _adf.cross_stats()
    st["head_skip"] = _adf.head_skip_seconds()
    # 附带各规则组的名称/域名，便于管理页展示
    st["groups"] = [{"name": g.get("name", ""),
                     "hosts": g.get("hosts", []),
                     "regex": len(g.get("regex", []))}
                    for g in _adf._load_rules()]
    return {"code": 0, "msg": "", "data": st}


@app.post("/v/api/ext/adfilter/toggle")
async def ext_adfilter_toggle(request: Request):
    """开关 m3u8 去广告。body: {"enabled":bool} / {"dynamic":bool} / {"cross":bool}"""
    import adfilter as _adf
    body = await request.json()
    if "dynamic" in body:
        config.save({"ad_filter_dynamic": bool(body.get("dynamic"))})
    if "cross" in body:
        config.save({"ad_filter_cross": bool(body.get("cross"))})
    if "head_skip" in body:
        try:
            _n = max(0.0, min(float(body.get("head_skip") or 0), 300.0))
        except (TypeError, ValueError):
            _n = 0.0
        config.save({"ad_filter_head_skip": _n})
    if "enabled" in body:
        _adf.set_enabled(bool(body.get("enabled")))
    return {"code": 0, "msg": "",
            "data": {"enabled": _adf.enabled(),
                     "dynamic": _adf._dynamic_enabled(),
                     "cross": _adf.cross_stats(),
                     "head_skip": _adf.head_skip_seconds()}}


@app.post("/v/api/ext/adfilter/cross/reset")
async def ext_adfilter_cross_reset():
    """清空跨集广告指纹库（管理页「清空指纹库」）。"""
    import adfilter as _adf
    _adf.reset_cross_library()
    return {"code": 0, "msg": "", "data": _adf.cross_stats()}


@app.post("/v/api/ext/adfilter/rules")
async def ext_adfilter_replace_rules(request: Request):
    """整体替换去广告规则（高级）。body: {"rules":[{name,hosts[],regex[]}]}"""
    import adfilter as _adf
    body = await request.json()
    n = _adf.replace_rules(body.get("rules") or [])
    return {"code": 0, "msg": "", "data": {"groups": n}}


@app.get("/v/online-admin")
async def admin_page():
    from admin_ui import ADMIN_HTML
    return Response(
        ADMIN_HTML,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate",
                 "Pragma": "no-cache", "Expires": "0"})


@app.get("/v/ext/alipay-qr")
async def alipay_qr():
    """关于页支付宝收款码（随包静态图，full/lite 通用）。"""
    qr = Path(__file__).resolve().parent / "assets" / "alipay.jpg"
    if not qr.exists():
        return JSONResponse({"code": 404, "msg": "no qr"}, status_code=404)
    return FileResponse(qr, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/v/ext/wechat-qr")
async def wechat_qr():
    """关于页微信赞赏码（随包静态图，full/lite 通用）。"""
    qr = Path(__file__).resolve().parent / "assets" / "wechat-qr.jpg"
    if not qr.exists():
        return JSONResponse({"code": 404, "msg": "no qr"}, status_code=404)
    return FileResponse(qr, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})









# ---------------- 在线源健康画像（成功率/延迟，自动降权，通用能力） ----------------
@app.get("/v/api/ext/source-health")
async def source_health():
    snap = sourcehealth.snapshot()
    # 按健康等级、成功率、延迟排序输出，便于管理页展示
    rows = sorted(
        snap.values(),
        key=lambda s: (s.get("grade", 1),
                       -s.get("success_rate", 0),
                       s.get("avg_latency", 99)))
    return JSONResponse({"code": 0, "data": {"sources": rows}})


@app.post("/v/api/ext/source-health/reset")
async def source_health_reset(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    sourcehealth.reset((body or {}).get("key"))
    return JSONResponse({"code": 0})


# ---------------- 本片线路预测（linepredict）：海报预热→本片最快线→秒播 ----------------
@app.get("/v/api/ext/linepredict")
async def linepredict_status():
    """返回当前已预测的本片最快线数与在途预热数（调试/管理页用）。"""
    return JSONResponse({"code": 0, "data": {
        "remembered": linepredict.count(),
        "inflight": linepredict.inflight_count(),
        "recent": [dict(r, title=(store.get_title_by_guid(r.get("og", "")) or {}
                                  ).get("title", r.get("og", "")[:12]))
                   for r in linepredict.snapshot(40)],
        "config": {
            "enabled": bool(config.get().get("linepredict_enabled", True)),
            "max_lines": int(config.get().get("linepredict_max_lines", 2) or 2),
            "ttl_min": int(config.get().get("linepredict_ttl_min", 30) or 30),
            "prewarm_mode": str(config.get().get("prewarm_mode", "realtime")),
            "chart_bindings": chartbind.bind_store.status()}}})


@app.post("/v/api/ext/linepredict/config")
async def linepredict_config(request: Request):
    body = await request.json()
    patch = {}
    if "enabled" in body:
        patch["linepredict_enabled"] = bool(body["enabled"])
    if "max_lines" in body:
        try:
            patch["linepredict_max_lines"] = min(3, max(1, int(body["max_lines"])))
        except (TypeError, ValueError):
            pass
    if patch:
        config.save(patch)
    return JSONResponse({"code": 0, "data": patch})


@app.post("/v/api/ext/linepredict/reset")
async def linepredict_reset():
    linepredict.reset()
    _LINE_FAST.clear()
    return JSONResponse({"code": 0})


# ---------------- drpyS JS 爬虫（Node sidecar） ----------------
if features.DRPY:
    import drpy as _drpy

    def _drpy_src(sid: str):
        for s in config.all_sources():
            if s.get("drpy") and s.get("id") == sid:
                return s
        return None

    def _drpy_guard():
        if not _drpy.available():
            return JSONResponse(
                {"code": 503, "msg": "JS 爬虫运行时不可用（缺 Node/规则脚本）", "data": None},
                status_code=503)
        return None

    @app.get("/v/api/ext/drpy/status")
    async def drpy_status():
        sites = [{"id": s.get("id"), "name": s.get("name"),
                  "enabled": bool(s.get("enabled"))}
                 for s in config.all_sources() if s.get("drpy")]
        return JSONResponse({"code": 0, "msg": "", "data": {
            "available": _drpy.available(), "sites": sites}})

    @app.get("/v/api/ext/drpy/home")
    async def drpy_home(sid: str):
        g = _drpy_guard()
        if g:
            return g
        src = _drpy_src(sid)
        if not src:
            return JSONResponse({"code": 404, "msg": "未知 JS 源"}, status_code=404)
        try:
            site = providers._drpy_site(src)
            home = await asyncio.to_thread(_drpy.home, site)
            return JSONResponse({"code": 0, "msg": "", "data": {
                "classes": home.get("class", []), "filters": home.get("filters", {})}})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"code": 500, "msg": str(exc)[:200], "data": None})

    @app.get("/v/api/ext/drpy/category")
    async def drpy_category(sid: str, tid: str, pg: int = 1):
        g = _drpy_guard()
        if g:
            return g
        src = _drpy_src(sid)
        if not src:
            return JSONResponse({"code": 404, "msg": "未知 JS 源"}, status_code=404)
        try:
            res = await asyncio.to_thread(_drpy.category, providers._drpy_site(src), tid, pg)
            return JSONResponse({"code": 0, "msg": "", "data": res})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"code": 500, "msg": str(exc)[:200], "data": None})

    @app.get("/v/api/ext/drpy/detail")
    async def drpy_detail(sid: str, vid: str):
        g = _drpy_guard()
        if g:
            return g
        src = _drpy_src(sid)
        if not src:
            return JSONResponse({"code": 404, "msg": "未知 JS 源"}, status_code=404)
        try:
            det = await asyncio.to_thread(_drpy.detail, providers._drpy_site(src), vid)
            eps = _drpy.parse_episodes(det)
            return JSONResponse({"code": 0, "msg": "",
                                 "data": {"vod": det, "episodes": eps}})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"code": 500, "msg": str(exc)[:200], "data": None})

    @app.get("/v/api/ext/drpy/play")
    async def drpy_play(sid: str, vid: str, flag: str = ""):
        g = _drpy_guard()
        if g:
            return g
        src = _drpy_src(sid)
        if not src:
            return JSONResponse({"code": 404, "msg": "未知 JS 源"}, status_code=404)
        try:
            res = await asyncio.to_thread(_drpy.play, providers._drpy_site(src), flag, vid)
            return JSONResponse({"code": 0, "msg": "", "data": res})
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"code": 500, "msg": str(exc)[:200], "data": None})

    @app.post("/v/api/ext/drpy/import-file")
    async def drpy_import_file(request: Request):
        """导入本地 drpy2 单文件 JS 规则；内容哈希去重并同步资源列表。"""
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"code": 400, "msg": "请求需为 JSON"}, status_code=400)
        text = body.get("text")
        if not isinstance(text, str):
            return JSONResponse({"code": 400, "msg": "缺少 JS 文件内容"}, status_code=400)
        name = str(body.get("name") or "")[:80]
        try:
            res = await asyncio.to_thread(_drpy.import_script_text, text, name)
        except ValueError as exc:
            return JSONResponse({"code": 400, "msg": str(exc)}, status_code=400)
        except Exception as exc:  # noqa: BLE001
            _log.info("DRPY 文件导入失败", exc_info=True)
            return JSONResponse({"code": 500, "msg": "JS 文件导入失败", "data": None},
                                status_code=500)
        config.load()
        _search_cache.clear(); _AGG_CACHE.clear()
        return JSONResponse({"code": 0, "msg": "", "data": res})

    @app.get("/v/api/ext/drpy/remote")
    async def drpy_remote_list():
        return JSONResponse({"code": 0, "msg": "",
                             "data": {"available": _drpy.available(),
                                      "sites": await asyncio.to_thread(_drpy.remote_status)}})

    @app.post("/v/api/ext/drpy/remote-toggle")
    async def drpy_remote_toggle(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        key, on = str(body.get("key", "")), bool(body.get("enabled"))
        ok = await asyncio.to_thread(_drpy.set_remote_enabled, key, on)
        if not ok:
            return JSONResponse(
                {"code": 409, "msg": "规则脚本未就绪，无法启用（可先重试下载）"},
                status_code=409)
        # registry 与资源配置保持同一启用态；随后 load 会同步 DEFAULT_SOURCES。
        cfg = config.get()
        changed = False
        for source in cfg.get("sources", []):
            if source.get("id") == "drpy-sub-" + key and source.get("enabled") != on:
                source["enabled"] = on
                changed = True
        if changed:
            config.save({"sources": cfg["sources"]})
        else:
            config.load()
        return JSONResponse({"code": 0, "msg": "", "data": {"key": key, "enabled": on}})

    @app.post("/v/api/ext/drpy/remote-remove")
    async def drpy_remote_remove(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        key = str(body.get("key", ""))
        if not key or not await asyncio.to_thread(_drpy.remove_remote, key):
            return JSONResponse({"code": 404, "msg": "未知远程 JS 源"}, status_code=404)
        config.load()
        return JSONResponse({"code": 0, "msg": "", "data": {"key": key}})

    @app.post("/v/api/ext/drpy/remote-retry")
    async def drpy_remote_retry(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        key = str(body.get("key", ""))
        res = await asyncio.to_thread(_drpy.retry_remote_script, key)
        if not res.get("ok"):
            return JSONResponse({"code": 502, "msg": res.get("error", "下载失败")},
                                status_code=502)
        config.load()
        return JSONResponse({"code": 0, "msg": "", "data": res})

    @app.post("/v/api/ext/drpy/probe")
    async def drpy_probe(request: Request):
        """启动远程 JS 源批量探活（后台线程，立即返回当前状态）。"""
        try:
            body = await request.json()
        except Exception:
            body = {}
        kw = str(body.get("keyword") or "庆余年")[:20]
        try:
            limit = int(body.get("limit") or 0)
        except (TypeError, ValueError):
            limit = 0
        state = await asyncio.to_thread(_drpy.start_probe, kw, limit)
        return JSONResponse({"code": 0, "msg": "", "data": state})

    @app.get("/v/api/ext/drpy/probe")
    async def drpy_probe_status():
        """查询批量探活进度与结果。"""
        return JSONResponse({"code": 0, "msg": "",
                             "data": await asyncio.to_thread(_drpy.probe_status)})


# ------------------------------------------------------------- MoviePilot 兼容层
# 「插件管理 + 工作流」兼容层（proxy/mpcompat）。必须注册在下方 catch_all 之前，
# 否则 /mp/api/v1/* 会被兜底透传到上游视频源。
# 用 try/except 包住：兼容层任何异常都不允许影响主程序与播放链路启动。
try:
    from mpcompat import register as _register_mpcompat

    _register_mpcompat(app)
except Exception as _mpcompat_exc:  # noqa: BLE001
    logging.getLogger("movie-ext").warning(
        "mpcompat 未启用：%s", _mpcompat_exc, exc_info=True
    )


# ------------------------------------------------------------- 兜底透传

@app.api_route("/{full_path:path}",
               methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
async def catch_all(request: Request, full_path: str):
    # 本地视频/文件等大响应必须流式透传（不缓冲整文件），避免打满内存拖死系统；
    # 该函数内部对普通 JSON 自动回落到缓冲透传。
    return await forward_upstream_streaming(request)
