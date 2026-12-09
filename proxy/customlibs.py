"""自建「影视分类」虚拟库。

管理台的「新建」不再指向官方媒体库（官方要选磁盘目录、写 mediadb，属于另一套
生命周期），而是：先选一个影视分类（电影 / 剧集 / 动漫 / 综艺），再选在线数据
来源（豆瓣榜单聚合 / 资源站分类深翻），生成一张独立的虚拟库卡片。

实现上不复制浏览逻辑：库卡 guid 由 custom_guid 稳定生成（配置 id 决定，删除重
建同名也不会串库），浏览 / 详情 / 计数时由 app 侧把请求重映射到内建的榜单库
(chart) 或海量库 (catalog)，仅在返回体上把标题换成用户设的名字；分页、线路、
播放解析、海报预热全部走既有链路。

配置独立存 state/custom_libs.json（不写 config.json，避免与官方配置结构耦合）：
    {"items": [{"id": "movie-3f2a1b", "title": "电影精选", "cat": "movie",
                "mode": "chart", "created": 1733000000}]}
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path

import stateio
import vlibs

_STATE = Path(__file__).resolve().parent.parent / "state" / "custom_libs.json"
_LOCK = threading.Lock()

# 影视分类（对外文案，也是 chart / catalog 的 cat 键）
CATS: tuple[tuple[str, str], ...] = (
    ("movie", "电影"),
    ("tv", "剧集"),
    ("anime", "动漫"),
    ("variety", "综艺"),
)
CAT_LABEL = dict(CATS)

# 在线数据来源
MODES: tuple[tuple[str, str, str], ...] = (
    ("chart", "榜单聚合", "豆瓣真实榜单，按评分/热度取片，每类数百部，秒开"),
    ("catalog", "资源站深翻", "逐个资源站分类深翻后聚合，每类数千部，无限滚动"),
)
MODE_LABEL = {m: t for m, t, _ in MODES}
MODE_DESC = {m: d for m, _, d in MODES}

MAX_TITLE = 24
_ID_RE = re.compile(r"^[a-z]+-[0-9a-f]{6,}$")


# ------------------------------------------------------------------ 存储

def _raw() -> list[dict]:
    try:
        data = stateio.read_json(_STATE)
    except Exception:  # noqa: BLE001 文件不存在/损坏：按空处理
        return []
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    return [d for d in items if isinstance(d, dict) and d.get("id")]


def _save(items: list[dict]) -> None:
    with _LOCK:
        _STATE.parent.mkdir(parents=True, exist_ok=True)
        stateio.write_json(_STATE, {"items": items})


def libs() -> list[dict]:
    """全部自建库，规范化并登记 guid→id 索引。"""
    out: list[dict] = []
    for d in _raw():
        cat = str(d.get("cat") or "movie")
        mode = str(d.get("mode") or "chart")
        if cat not in CAT_LABEL or mode not in MODE_LABEL:
            continue
        cid = str(d["id"])
        guid = vlibs.custom_guid(cid)
        vlibs.register_custom(guid, cid)
        out.append({
            "id": cid,
            "guid": guid,
            "title": str(d.get("title") or CAT_LABEL[cat]),
            "cat": cat,
            "cat_label": CAT_LABEL[cat],
            "mode": mode,
            "mode_label": MODE_LABEL[mode],
            "created": int(d.get("created") or 0),
        })
    return out


def get(guid: str) -> dict | None:
    if not guid:
        return None
    for d in libs():
        if d["guid"] == guid:
            return d
    return None


def get_by_id(cid: str) -> dict | None:
    for d in libs():
        if d["id"] == cid:
            return d
    return None


def any_enabled() -> bool:
    return bool(libs())


# ------------------------------------------------------------------ 增删改

def _clean_title(title: str, cat: str) -> str:
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    t = t[:MAX_TITLE]
    return t or CAT_LABEL.get(cat, "影视分类")


def create(title: str, cat: str, mode: str) -> tuple[bool, dict | str]:
    cat = str(cat or "")
    mode = str(mode or "")
    if cat not in CAT_LABEL:
        return False, "分类不支持"
    if mode not in MODE_LABEL:
        return False, "数据来源不支持"
    name = _clean_title(title, cat)
    items = _raw()
    if len(items) >= 24:
        return False, "自建库最多 24 张"
    if any(str(d.get("title")) == name for d in items):
        return False, "已有同名分类库"
    cid = f"{cat}-{uuid.uuid4().hex[:8]}"
    items.append({"id": cid, "title": name, "cat": cat, "mode": mode,
                  "created": int(time.time())})
    _save(items)
    lib = get_by_id(cid)
    return (True, lib) if lib else (False, "写入失败")


def rename(cid: str, title: str) -> tuple[bool, str]:
    items = _raw()
    for d in items:
        if str(d.get("id")) == cid:
            cat = str(d.get("cat") or "movie")
            name = _clean_title(title, cat)
            if any(str(x.get("title")) == name and str(x.get("id")) != cid for x in items):
                return False, "已有同名分类库"
            d["title"] = name
            _save(items)
            return True, name
    return False, "分类库不存在"


def delete(cid: str) -> bool:
    items = _raw()
    keep = [d for d in items if str(d.get("id")) != cid]
    if len(keep) == len(items):
        return False
    _save(keep)
    return True


# ------------------------------------------------------------------ 展示

def card(lib: dict, posters: list[str]) -> dict:
    """库卡：字段与内建榜单/海量库卡保持一致，客户端不用区分。"""
    ps = [p for p in (posters or []) if p]
    return {
        "guid": lib["guid"],
        "title": lib["title"],
        "poster": ps[0] if ps else "",
        "posters": ps,
        "category": "Mix",
        "view_type": 0, "poster_type": 0, "refresh_disabled": True,
    }


def options() -> dict:
    return {
        "cats": [{"value": v, "label": t} for v, t in CATS],
        "modes": [{"value": m, "label": t, "desc": d} for m, t, d in MODES],
    }
