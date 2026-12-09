#!/usr/bin/env python3
"""真实热门榜单（方案 B）：展示与播放解耦。

思路对齐 LibreTV：
- 展示层的数据来自真实热榜（豆瓣周榜，经 60s API 免 key 转发；辅以豆瓣官方
  tag 推荐接口补足数量/动漫），只提供 片名/海报/评分/年份 等元数据；
- 播放层不在刷新时解析：榜单条目带稳定的 chart guid，用户点进详情/播放时
  才用片名去苹果 CMS 源聚合搜索（复用 online_search 的跨源合并与相关性过滤），
  命中后把可播放 brief 挂到该 chart guid，复用现有整条播放链。

后台定时刷新榜单元数据到 state/charts.json，失败保留旧缓存；榜单只读、秒开。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import hashlib
from pathlib import Path
from typing import Any

import httpx
import stateio

_log = logging.getLogger(__name__)

STATE = Path(__file__).resolve().parent.parent / "state" / "charts.json"
REFRESH_TIMEOUT = 60.0

# ── 数据源策略（2026-12-03 起）：全部使用豆瓣官方接口 ─────────────────
# 放弃 60s 第三方转发（备实例长期 429）与 B 站番剧索引，四库统一走豆瓣，
# 字段与归一化规则一致，便于维护与排障。
#   1) search_subjects：豆瓣官方 tag 推荐。粗粒度 tag（热门/综艺/韩剧）仍有效，
#      细分 tag（美剧/国产剧/日剧/真人秀/脱口秀/日本动画）已大量返回空。
#   2) subject_collection：豆瓣官方榜单集合（实时热门/口碑榜/近期热门XX），稳定可用。
#   3) recommend：豆瓣官方推荐流，按细分 tag 可翻页，用来补 1) 已失效的区域细分类。
DOUBAN_SUBJECTS = "https://movie.douban.com/j/search_subjects"
DOUBAN_REXXAR = "https://m.douban.com/rexxar/api/v2/subject_collection"
DOUBAN_RECOMMEND = "https://m.douban.com/rexxar/api/v2"
# 以下两源已停用，仅保留常量供旧函数与回滚使用（配方中不再引用）。
SIXTY_BASES = ("https://60s.crystelf.top", "https://60s.viki.moe")
BILI_BANGUMI_INDEX = "https://api.bilibili.com/pgc/season/index/result"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"

# chart key -> (媒体库展示名, fnos MediaDB category)
CHART_CATEGORIES = [
    ("movie", "🎬热门电影", "Movie"),
    ("tv", "📺热门剧集", "TV"),
    ("anime", "🌸动漫新番", "Mix"),
    ("variety", "🎤热门综艺", "Mix"),
]

# 每个库的取数配方，全部为豆瓣官方接口（pages 为翻页数，每页 20 条）。
# 去重合并：按配方顺序拼接，先出现的保留。
# kind:
#   rexxar = 豆瓣榜单集合 subject_collection/<coll>
#   rec    = 豆瓣推荐流 <type>/recommend?tags=<tag>（补已失效的区域细分 tag）
#   tag    = 豆瓣官方 search_subjects（粗粒度 tag 仍有效，留作兜底）
_CHART_RECIPES: dict[str, list[dict]] = {
    "movie": [
        {"kind": "rexxar", "coll": "movie_showing", "pages": 2},
        {"kind": "rexxar", "coll": "movie_hot", "pages": 2},
        {"kind": "rexxar", "coll": "movie_real_time_hotest", "pages": 1},
        {"kind": "rexxar", "coll": "movie_weekly_best", "pages": 1},
        {"kind": "rexxar", "coll": "movie_top250", "pages": 2},
        {"kind": "rec", "type": "movie", "tag": "豆瓣高分", "pages": 2},
        {"kind": "rec", "type": "movie", "tag": "华语", "pages": 2},
        {"kind": "rec", "type": "movie", "tag": "欧美", "pages": 2},
        {"kind": "tag", "type": "movie", "tag": "热门", "pages": 4},
    ],
    "tv": [
        {"kind": "rexxar", "coll": "tv_real_time_hotest", "pages": 1},
        {"kind": "rexxar", "coll": "tv_chinese_best_weekly", "pages": 1},
        {"kind": "rexxar", "coll": "tv_global_best_weekly", "pages": 1},
        {"kind": "rexxar", "coll": "tv_hot", "pages": 3},
        {"kind": "rexxar", "coll": "tv_domestic", "pages": 2},
        {"kind": "rexxar", "coll": "tv_american", "pages": 2},
        {"kind": "rexxar", "coll": "tv_japanese", "pages": 1},
        {"kind": "rexxar", "coll": "tv_korean", "pages": 2},
        {"kind": "rec", "type": "tv", "tag": "国产剧", "pages": 2},
        {"kind": "rec", "type": "tv", "tag": "美剧", "pages": 2},
        {"kind": "tag", "type": "tv", "tag": "热门", "pages": 4},
    ],
    "anime": [
        {"kind": "rec", "type": "tv", "tag": "动画", "pages": 8},
        {"kind": "rexxar", "coll": "tv_animation", "pages": 2},
        {"kind": "tag", "type": "tv", "tag": "日本动画", "pages": 2},
    ],
    "variety": [
        {"kind": "rexxar", "coll": "show_chinese_best_weekly", "pages": 1},
        {"kind": "rexxar", "coll": "show_domestic", "pages": 2},
        {"kind": "rexxar", "coll": "show_foreign", "pages": 2},
        {"kind": "rec", "type": "tv", "tag": "综艺", "pages": 3},
        {"kind": "rec", "type": "tv", "tag": "真人秀", "pages": 2},
        {"kind": "rec", "type": "tv", "tag": "脱口秀", "pages": 2},
        {"kind": "tag", "type": "tv", "tag": "综艺", "pages": 6},
    ],
}

# provider 熔断：某配方连续失败（异常或返回空）达到阈值后进入冷却，期间直接跳过，
# 避免每次刷新都在已失效的接口上白等到超时。
_PROV_FAIL: dict[str, dict] = {}
_PROV_DEAD_AFTER = 2
_PROV_COOLDOWN = 4 * 3600


# 每个库最终保留的条数（去重后截断）
CHART_LIMIT = 160
# 榜单落盘结构版本。1.4.53 修复了 rec 海报取错（pic.large/normal），
# 旧缓存里的 cover 已错，升级后必须丢弃重抓，否则要等自然过期才恢复。
CHART_SCHEMA = 2
TAG_PAGE_SIZE = 20
# 豆瓣同一 host 的请求并发上限，避免触发限流
_TAG_CONCURRENCY = 4

_IS_TV_LIB = {"tv", "anime", "variety"}


def chart_guid(cat: str, douban_id: str) -> str:
    return hashlib.md5(f"fnmedia-chart:{cat}:{douban_id}".encode()).hexdigest()


def chart_cat_title(cat: str) -> str:
    for c, title, _ in CHART_CATEGORIES:
        if c == cat:
            return title
    return "🌐在线热门"


def chart_cat_mdb(cat: str) -> str:
    for c, _, mdb in CHART_CATEGORIES:
        if c == cat:
            return mdb
    return "Mix"


CHART_GUID_CAT: dict[str, str] = {}  # 运行期由缓存数据反填；也提供静态命名空间判断
_CHART_NS = "fnmedia-chart:"


def is_chart_namespace_guid(guid: str) -> bool:
    """guid 本身是 md5 无法反解，需查缓存索引（见 ChartCache.get_guid）。"""
    return False


def _year_from_subtitle(sub: str) -> str:
    m = re.search(r"(19|20)\d{2}", sub or "")
    return m.group(0) if m else ""


async def _get_json(client: httpx.AsyncClient, url: str, *,
                    referer: str = "", timeout: float = 10.0) -> Any:
    headers = {"User-Agent": _UA, "Accept": "application/json"}
    if referer:
        headers["Referer"] = referer
    r = await client.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()


async def _fetch_weekly(client: httpx.AsyncClient, path: str) -> list[dict]:
    """60s 豆瓣周榜。依次尝试各实例。"""
    last = None
    for base in SIXTY_BASES:
        try:
            j = await _get_json(client, f"{base}/v2/douban/weekly/{path}")
            data = j.get("data") if isinstance(j, dict) else None
            if isinstance(data, list) and data:
                return data
        except Exception as exc:  # noqa: BLE001
            last = exc
    if last:
        raise last
    return []


async def _fetch_tag(client: httpx.AsyncClient, typ: str, tag: str,
                     pages: int = 1) -> list[dict]:
    """豆瓣官方 tag 推荐，可翻多页（每页 TAG_PAGE_SIZE）。某页失败/为空即停。"""
    out: list[dict] = []
    for pg in range(max(1, int(pages))):
        params = {"type": typ, "tag": tag, "sort": "recommend",
                  "page_limit": TAG_PAGE_SIZE, "page_start": pg * TAG_PAGE_SIZE}
        try:
            r = await client.get(
                DOUBAN_SUBJECTS, params=params,
                headers={"User-Agent": _UA,
                         "Referer": "https://movie.douban.com/",
                         "Accept": "application/json"}, timeout=10)
            r.raise_for_status()
            subjects = (r.json() or {}).get("subjects") or []
        except Exception:
            break
        if not subjects:
            break
        for s in subjects:
            if not s.get("title") or not s.get("cover"):
                continue
            out.append({
                "id": str(s.get("id")),
                "title": s.get("title"),
                "rating": _to_float(s.get("rate")),
                "cover": s.get("cover"),
                "card_subtitle": (s.get("episodes_info") or "").strip(),
                "is_tv": typ == "tv",
                "origin": "douban-tag",
                "tag": tag,
            })
    return out


async def _fetch_bili(client: httpx.AsyncClient, order: int = 3,
                      pages: int = 1, area: int = -1,
                      season_status: int = -1) -> list[dict]:
    """B 站番剧索引（season_type=1 番剧）。

    order: 1 更新时间 / 3 追番人数 / 4 最高评分 / 5 开播时间（最新在前）
    area: 1 国产 / 2 日本 / 3 欧美；season_status: 1 连载中 / 2 已完结
    """
    out: list[dict] = []
    for pg in range(1, max(1, int(pages)) + 1):
        params = {
            "season_type": 1, "order": int(order), "sort": 0,
            "page": pg, "page_size": TAG_PAGE_SIZE, "type": 1, "st": 1,
            "season_version": 1, "spoken_language_type": -1,
            "area": int(area), "is_finish": -1, "copyright": -1,
            "season_status": int(season_status),
            "season_month": -1, "year": -1,
        }
        try:
            r = await client.get(
                BILI_BANGUMI_INDEX, params=params,
                headers={"User-Agent": _UA,
                         "Referer": "https://www.bilibili.com/",
                         "Accept": "application/json"}, timeout=12)
            r.raise_for_status()
            j = r.json() or {}
        except Exception:
            break
        data = j.get("data") or {}
        rows = data.get("list") or []
        if not rows:
            break
        out.extend(rows)
        if not data.get("has_next"):
            break
    return out


async def _fetch_rexxar(client: httpx.AsyncClient, coll: str,
                        pages: int = 1) -> list[dict]:
    """豆瓣新版集合接口，每页 20 条。"""
    out: list[dict] = []
    for pg in range(max(1, int(pages))):
        url = f"{DOUBAN_REXXAR}/{coll}/items"
        params = {"start": pg * TAG_PAGE_SIZE, "count": TAG_PAGE_SIZE}
        try:
            r = await client.get(
                url, params=params,
                headers={"User-Agent": _UA,
                         "Referer": "https://m.douban.com/tv/",
                         "Accept": "application/json"}, timeout=12)
            r.raise_for_status()
            j = r.json() or {}
        except Exception:
            break
        rows = j.get("subject_collection_items") or []
        if not rows:
            break
        out.extend(rows)
    return out


async def _fetch_rec(client: httpx.AsyncClient, typ: str, tag: str,
                     pages: int = 1) -> list[dict]:
    """豆瓣官方推荐流 <typ>/recommend?tags=<tag>，可翻页（每页 TAG_PAGE_SIZE）。

    返回体与 subject_collection 同构（id/title/pic/card_subtitle/rating），
    归一化复用 _normalize_rexxar。用于补 search_subjects 已失效的区域细分 tag。
    """
    out: list[dict] = []
    for pg in range(max(1, int(pages))):
        url = f"{DOUBAN_RECOMMEND}/{typ}/recommend"
        params = {"tags": tag, "start": pg * TAG_PAGE_SIZE, "count": TAG_PAGE_SIZE}
        try:
            r = await client.get(
                url, params=params,
                headers={"User-Agent": _UA,
                         "Referer": f"https://m.douban.com/{typ}/",
                         "Accept": "application/json"}, timeout=12)
            r.raise_for_status()
            j = r.json() or {}
        except Exception:
            break
        rows = j.get("items") or []
        if not rows:
            break
        out.extend(rows)
        if len(rows) < TAG_PAGE_SIZE:
            break
    return out


def _normalize_bili(raw: dict, cat: str) -> dict | None:
    sid = str(raw.get("season_id") or raw.get("media_id") or "")
    title = (raw.get("title") or "").strip()
    cover = raw.get("cover") or ""
    subtitle = (raw.get("index_show") or "").strip()
    if not sid or not title or not cover:
        return None
    # 索引里混有剧场版/已下档条目（index_show 形如“2024年8月9日上映”），不适合“新番”库
    if "上映" in subtitle:
        return None
    return {
        "id": f"bili{sid}",
        "title": title,
        "rating": _to_float(raw.get("score")),
        "cover": cover,
        "subtitle": subtitle,
        "year": "",
        "desc": "",
        "tags": ["番剧"],
        "url": raw.get("link") or f"https://www.bilibili.com/bangumi/play/ss{sid}",
        "is_tv": True,
        "origin": "bilibili",
    }


def _normalize_rexxar(raw: dict, cat: str) -> dict | None:
    did = str(raw.get("id") or "")
    title = (raw.get("title") or "").strip()
    # 豆瓣 rec/rexxar 的 pic 是 {"large": ..., "normal": ...} 对象；
    # 旧逻辑只认 pic["url"]，取不到就退回 photos[0]（剧照/花絮），
    # 于是动漫新番出现“标题是 A、海报是 B”的错位。优先取真正的海报。
    pic = raw.get("pic") or raw.get("cover")
    cover = ""
    if isinstance(pic, str):
        cover = pic
    elif isinstance(pic, dict):
        cover = pic.get("large") or pic.get("normal") or pic.get("url") or ""
    if not cover:
        photos = raw.get("photos") or []
        if photos and isinstance(photos[0], dict):
            cover = photos[0].get("url") or ""
        elif photos:
            cover = photos[0]
    cover = cover or ""
    if not did or not title or not cover:
        return None
    rating = raw.get("rating")
    if isinstance(rating, dict):
        rating = rating.get("value")
    return {
        "id": did,
        "title": title,
        "rating": _to_float(rating),
        "cover": cover,
        "subtitle": (raw.get("card_subtitle") or "").strip(),
        "year": _year_from_subtitle(raw.get("card_subtitle") or ""),
        "desc": "",
        "tags": ["动画"] if cat == "anime" else (["综艺"] if cat == "variety" else []),
        "url": f"https://movie.douban.com/subject/{did}/",
        "is_tv": cat != "movie",
        "origin": "douban-rexxar",
    }


def _normalize_tag(raw: dict, cat: str) -> dict | None:
    did = str(raw.get("id") or "")
    title = (raw.get("title") or "").strip()
    cover = raw.get("cover") or ""
    if not did or not title or not cover:
        return None
    return {
        "id": did,
        "title": title,
        "rating": _to_float(raw.get("rating")),
        "cover": cover,
        "subtitle": (raw.get("card_subtitle") or "").strip(),
        "year": _year_from_subtitle(raw.get("card_subtitle") or ""),
        "desc": "",
        "tags": [raw["tag"]] if raw.get("tag") else [],
        "url": f"https://movie.douban.com/subject/{did}/",
        "is_tv": cat != "movie",
        "origin": "douban-tag",
    }


def _to_float(v) -> float:
    try:
        f = float(v)
        return f if f > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _normalize_weekly(raw: dict, cat: str) -> dict | None:
    did = str(raw.get("id") or "")
    title = (raw.get("title") or "").strip()
    cover = raw.get("cover") or raw.get("cover_proxy") or ""
    if not did or not title or not cover:
        return None
    return {
        "id": did,
        "title": title,
        "rating": _to_float(raw.get("rating")),
        "cover": cover,
        "subtitle": (raw.get("card_subtitle") or "").strip(),
        "year": _year_from_subtitle(raw.get("card_subtitle") or ""),
        "desc": (raw.get("description") or "").strip(),
        "tags": raw.get("tags") or [],
        "url": raw.get("url") or f"https://movie.douban.com/subject/{did}/",
        "is_tv": cat != "movie",
        "origin": "douban-weekly",
    }


def _prov_key(cat: str, rc: dict) -> str:
    """配方唯一标识（cat:kind:目标），用于熔断计数。"""
    tail = rc.get("coll") or rc.get("tag") or rc.get("path") or ""
    return f'{cat}:{rc.get("kind")}:{tail}'


def _mark_prov(key: str, ok: bool) -> None:
    """记录 provider 成败；连续失败达阈值进入冷却（期间刷新直接跳过）。"""
    st = _PROV_FAIL.setdefault(key, {"n": 0, "until": 0.0})
    if ok:
        st["n"] = 0
        st["until"] = 0.0
        return
    st["n"] = int(st.get("n") or 0) + 1
    if st["n"] >= _PROV_DEAD_AFTER:
        st["until"] = time.time() + _PROV_COOLDOWN
        _log.warning("chart provider 熔断 %s（连续失败 %s 次，冷却 %ss）",
                     key, st["n"], _PROV_COOLDOWN)


def _prov_dead() -> list[str]:
    now = time.time()
    return sorted(k for k, v in _PROV_FAIL.items()
                  if float(v.get("until") or 0) > now)


async def collect_charts() -> dict[str, Any]:
    """并发拉取所有配方，去重合并为 4 个库。返回可持久化结构。"""
    sem = asyncio.Semaphore(8)
    tag_sem = asyncio.Semaphore(_TAG_CONCURRENCY)  # 豆瓣 search_subjects 限流
    provider_ok = 0
    provider_total = 0

    async def run_weekly(coro):
        async with sem:
            return await coro

    async def run_tag(coro):
        # 周榜走 60s 实例，豆瓣 tag 直连 movie.douban.com，分别限流
        async with tag_sem:
            return await coro

    async with httpx.AsyncClient(follow_redirects=True, trust_env=False) as client:
        # 收集 cat -> 配方结果
        recipe_jobs: dict[str, list[asyncio.Task]] = {}
        recipe_meta: dict[asyncio.Task, tuple[str, dict]] = {}
        now = time.time()
        for cat, recipes in _CHART_RECIPES.items():
            for rc in recipes:
                provider_total += 1
                pkey = _prov_key(cat, rc)
                st = _PROV_FAIL.get(pkey) or {}
                if float(st.get("until") or 0) > now:
                    # 熔断冷却中：跳过，避免在已失效接口上反复等超时
                    _log.debug("chart provider 冷却跳过 %s", pkey)
                    continue
                if rc["kind"] == "rexxar":
                    t = asyncio.ensure_future(
                        run_tag(_fetch_rexxar(client, rc["coll"],
                                              pages=int(rc.get("pages", 1)))))
                elif rc["kind"] == "rec":
                    t = asyncio.ensure_future(
                        run_tag(_fetch_rec(client, rc["type"], rc["tag"],
                                           pages=int(rc.get("pages", 1)))))
                else:
                    t = asyncio.ensure_future(
                        run_tag(_fetch_tag(client, rc["type"], rc["tag"],
                                           pages=int(rc.get("pages", 1)))))
                recipe_jobs.setdefault(cat, []).append(t)
                recipe_meta[t] = (cat, rc)

        raw_by_cat: dict[str, list[dict]] = {c: [] for c, _, _ in CHART_CATEGORIES}
        await asyncio.gather(*[t for ts in recipe_jobs.values() for t in ts],
                             return_exceptions=True)
        for t, (cat, rc) in recipe_meta.items():
            pkey = _prov_key(cat, rc)
            if t.cancelled() or isinstance(t.exception(), Exception):
                _mark_prov(pkey, False)
                continue
            rows = t.result()
            got = 0
            for raw in rows:
                kind = rc["kind"]
                if kind == "weekly":
                    item = _normalize_weekly(raw, cat)
                elif kind == "bili":
                    item = _normalize_bili(raw, cat)
                elif kind in ("rexxar", "rec"):
                    item = _normalize_rexxar(raw, cat)
                else:
                    item = _normalize_tag(raw, cat)
                if item:
                    raw_by_cat[cat].append(item)
                    got += 1
            _mark_prov(pkey, got > 0)
            if got:
                provider_ok += 1

    charts: dict[str, list[dict]] = {}
    for cat, _, _ in CHART_CATEGORIES:
        seen: set[str] = set()
        merged: list[dict] = []
        for it in raw_by_cat.get(cat, []):
            did = str(it["id"])
            if did in seen:
                continue
            seen.add(did)
            it = dict(it)
            it["guid"] = chart_guid(cat, did)
            it["cat"] = cat
            merged.append(it)
        # 周榜在前（已按 rank），tag 在后；整体按 (周榜优先, 评分) 稳定排序：
        # 保持首次出现顺序即可（周榜配方排在 tag 前），评分作为同分稳定参考。
        charts[cat] = merged[:CHART_LIMIT]

    return {
        "schema": CHART_SCHEMA,
        "updated_at": int(time.time()),
        "provider_ok": provider_ok,
        "provider_total": provider_total,
        "charts": charts,
        "dead_providers": _prov_dead(),
    }


def _guard_refresh_charts(new_charts: dict, old_charts: dict):
    """防止一次异常空响应/缩水响应覆盖旧榜单。

    老库 ≥20 条时，新结果不足一半且少于 10 条视为异常；小库则只在被清零时
    保留。返回 (可用 charts, 被保留的[(cat, 旧数, 新数)])。纯展示层，不触碰播放。
    """
    out: dict[str, list[dict]] = {}
    preserved: list[tuple[str, int, int]] = []
    for cat, _, _ in CHART_CATEGORIES:
        new_rows = list(new_charts.get(cat) or [])
        old_rows = list(old_charts.get(cat) or [])
        if len(old_rows) >= 20:
            shrink = len(new_rows) < max(10, len(old_rows) // 2)
        else:
            shrink = bool(old_rows) and not new_rows
        if shrink:
            out[cat] = old_rows
            preserved.append((cat, len(old_rows), len(new_rows)))
        else:
            out[cat] = new_rows
    return out, preserved


class ChartCache:
    def __init__(self):
        self._lock = threading.RLock()
        self._meta: dict[str, Any] = {"updated_at": 0, "provider_ok": 0,
                                      "provider_total": 0, "last_error": "尚未刷新"}
        self._charts: dict[str, list[dict]] = {}
        self._index: dict[str, dict] = {}
        self._refreshing = False
        self._task: asyncio.Future | None = None
        self.load()

    def load(self):
        with self._lock:
            try:
                j = json.loads(stateio.read_text(STATE))
                if isinstance(j, dict) and isinstance(j.get("charts"), dict):
                    self._apply(j)
                    # 旧 schema 的 cover 是 photos[0]（错图）；先保留展示避免库瞬间空白，
                    # 但把 updated_at 归零，让启动刷新立即重抓并覆盖。
                    if j.get("schema") != CHART_SCHEMA:
                        self._meta["updated_at"] = 0
                        self._meta["last_error"] = "榜单海报缓存待重建"
                    return
            except Exception:
                pass
            self._charts = {c: [] for c, _, _ in CHART_CATEGORIES}
            self._index = {}

    def _apply(self, data: dict[str, Any]):
        self._charts = {c: list((data.get("charts") or {}).get(c) or [])
                        for c, _, _ in CHART_CATEGORIES}
        self._index = {it["guid"]: it for lst in self._charts.values()
                       for it in lst if it.get("guid")}
        self._meta = {
            "updated_at": data.get("updated_at", 0),
            "provider_ok": data.get("provider_ok", 0),
            "provider_total": data.get("provider_total", 0),
            "last_error": data.get("last_error", ""),
            "dead_providers": data.get("dead_providers") or [],
        }

    def items(self, cat: str) -> list[dict]:
        with self._lock:
            return list(self._charts.get(cat, ()))

    def reset(self) -> None:
        """清空榜单缓存（管理页一键清缓存）：内存置空并删除落盘文件，
        下次访问由后台任务重新抓取。"""
        with self._lock:
            self._charts = {c: [] for c, _, _ in CHART_CATEGORIES}
            self._index = {}
            self._meta = {"updated_at": 0, "provider_ok": 0,
                          "provider_total": 0, "last_error": "已手动清空"}
            try:
                STATE.unlink(missing_ok=True)
            except Exception:
                pass

    def get_guid(self, guid: str) -> dict | None:
        with self._lock:
            return self._index.get(guid)

    def is_chart_guid(self, guid: str) -> bool:
        with self._lock:
            return guid in self._index

    def cat_of(self, guid: str) -> str | None:
        it = self.get_guid(guid)
        return it.get("cat") if it else None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "refreshing": self._refreshing,
                "updated_at": self._meta.get("updated_at", 0),
                "provider_ok": self._meta.get("provider_ok", 0),
                "provider_total": self._meta.get("provider_total", 0),
                "last_error": self._meta.get("last_error", ""),
                "dead_providers": self._meta.get("dead_providers") or [],
                "counts": {c: len(self._charts.get(c, []))
                           for c, _, _ in CHART_CATEGORIES},
            }

    def stale(self, interval: float) -> bool:
        with self._lock:
            ts = float(self._meta.get("updated_at") or 0)
        return (not ts) or (time.time() - ts) >= interval

    def _persist(self, data: dict[str, Any]):
        tmp = STATE.with_suffix(".tmp")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        stateio.write_text(tmp, json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        tmp.replace(STATE)

    async def refresh(self, force: bool = False) -> dict[str, Any]:
        if self._refreshing and not force and self._task and not self._task.done():
            return await self._task
        loop = asyncio.get_running_loop()
        self._refreshing = True
        self._task = loop.create_future()
        result: dict[str, Any] = {}
        try:
            data = await asyncio.wait_for(collect_charts(), timeout=REFRESH_TIMEOUT)
            charts = data.get("charts") or {}
            total = sum(len(v) for v in charts.values())
            if data.get("provider_ok", 0) == 0 or total == 0:
                raise RuntimeError("榜单全部获取失败/为空，保留旧缓存")
            # 某分类异常腰斩/清零时保留该分类旧数据；全部异常则整个刷新失败。
            charts, preserved = _guard_refresh_charts(charts, self._charts)
            if preserved and len(preserved) == len(CHART_CATEGORIES):
                raise RuntimeError("本次榜单全部分类异常缩水，保留旧缓存")
            data["charts"] = charts
            data["last_error"] = (
                "部分榜单异常缩水，已保留旧数据：" + ", ".join(
                    f"{cat} {new}/{old}" for cat, old, new in preserved)
                if preserved else "")
            for cat, old, new in preserved:
                _log.warning("chart shrink rejected cat=%s new=%d old=%d",
                             cat, new, old)
            try:
                # 落盘约 200KB JSON：放线程执行，避免阻塞事件循环
                await asyncio.to_thread(self._persist, data)
            except Exception as exc:  # noqa: BLE001
                _log.warning("chart persist 失败 %s", exc)
            with self._lock:
                self._apply(data)
            result = data
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {str(exc)[:120]}"
            with self._lock:
                self._meta["last_error"] = err
                result = {"charts": self._charts, **{k: self._meta.get(k)
                          for k in ("updated_at", "provider_ok", "provider_total")},
                          "last_error": err}
        finally:
            self._refreshing = False
            if self._task and not self._task.done():
                self._task.set_result(result)
        return result


chart_cache = ChartCache()
