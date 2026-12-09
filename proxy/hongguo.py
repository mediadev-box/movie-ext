#!/usr/bin/env python3
"""红果短剧上游适配层：hongguo-ext 能力并入 movie-ext 单一接管层。

背景
----
hongguo-ext 原本是基于 github.com/sunnysky123/hongguo-web 的独立适配层：一个零
第三方依赖的 Node 服务（默认 127.0.0.1:8000）负责签名、取流、离线解密与减壳，
外层再包一层适配代码供给飞牛。并入 movie-ext 后，红果短剧不再单独起一层服务，
而是和在线资源共用同一套接管层（proxy/app.py）：内核仍由本插件自管（内嵌免安装
Node 独立内核，默认端口 8788），本模块只负责下面三件事。

1. 内核寻址与调用
   本模块**不**拉起/停止/守护 Node 进程（进程编排属于 supervise 的职责，本轮
   不改它），只提供 HTTP 客户端与内核启动参数描述（kernel_env / kernel_paths），
   供 supervise 后续接线。内核未就绪时所有调用一律抛 HongguoUnavailable，由上层
   降级为空数据——红果绝不能拖慢在线资源链路（v0.2.42 秒播基线是硬底线）。

2. 数据映射
   内核返回的 JSON 形态随版本浮动（series_id/seriesId/id、cover/poster/img、
   episodes/list/items...），本模块统一规整成 HgSeries / HgEpisode，字段缺失或
   脏值一律兜底，绝不把解析异常抛给接管层。

3. guid 命名
   红果条目统一使用 ``hg:`` 前缀的**可逆** guid：
       hg:s<series_id>              剧集
       hg:s<series_id>:g<season>    季（短剧多为单季，保留给原生选集模型）
       hg:s<series_id>:e<episode>   单集（集号 1 基）
       hg:m:<上述> / hg:v:<上述>    飞牛要求的 media_guid / video_guid
   可逆意味着进程重启、缓存淘汰、播放历史快照都不需要额外的反查表即可还原
   series_id 与集号（inject.py 的 on_ 命名空间依赖 store 缓存，红果不复制该缺点）。

本模块不注册任何路由、不下发飞牛 item、不写配置文件；这些都在 hginject.py
（红果出口）与 app.py（分流接入）里完成。
"""
from __future__ import annotations

import asyncio
import base64 as _b64
import glob as _glob
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote, urlencode

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量

HG_PREFIX = "hg:"
DEFAULT_HOST = "127.0.0.1"
_NODE_EXE = "node.exe" if os.name == "nt" else "node"
# 内嵌 Node 独立内核端口：与旧 hongguo-web 默认 8000 区分，避免和用户自建
# 实例/其它插件撞端口；接管层与内核同机，绑 127.0.0.1 不对外暴露。
DEFAULT_PORT = 8788
DEFAULT_QUALITY = "1080p"
API_KEY_HEADER = "X-API-Key"
_API_KEY_PATHS = ("/api-key",)

# guid 片段正则：series_id 允许数字/字母/下划线/连字符（红果实测为纯数字，
# 但保留宽松以免内核版本升级后 id 形态变化导致整条链路不可用）。
_ID_RE = r"[0-9A-Za-z_-]{1,64}"
_SERIES_RE = re.compile(rf"^s({_ID_RE})$")
_SEASON_RE = re.compile(rf"^s({_ID_RE}):g([0-9]{{1,3}})$")
_EPISODE_RE = re.compile(rf"^s({_ID_RE}):e([0-9]{{1,4}})$")
_ID_SANITIZE_RE = re.compile(r"[^0-9A-Za-z_-]")

# 「一集有多长」的合理区间（秒）。短剧通常 60~600 秒，放宽到 20 秒~2 小时。
# 上游 duration 字段的单位并不统一：秒、毫秒、分钟三种写法都见过，也有干脆
# 写 0 的。同一个数字（比如 2）既可能是「2 秒」也可能是「2 分钟」，**没法猜**，
# 所以凡是落不进这个区间的，一律当「不知道」（0），由下游改用实测值。
#
# 这条判断必须只有一处实现（本函数），因为时长同时喂给两个地方：
#   * 播放器载荷里的 item.duration —— 写小了播放器按声明时长收尾就「播 2 秒
#     自动跳下一集」；
#   * 转码清单的片数 —— 写小了清单提前 ENDLIST，同样是秒切下一集。
# 两处各算一次、算得还不一样，就是之前两个 BUG 来回轮回的根源。
_MIN_PLAUSIBLE_SECONDS = 20.0
_MAX_PLAUSIBLE_SECONDS = 7200.0


def sane_seconds(value: Any) -> float:
    """把外来时长修正成合理的秒数；修正不了返回 0.0（= 不知道）。"""
    try:
        raw = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    if raw <= 0:
        return 0.0
    for cand in (raw, raw / 1000.0):
        if _MIN_PLAUSIBLE_SECONDS <= cand <= _MAX_PLAUSIBLE_SECONDS:
            return cand
    return 0.0

# 字节 novel-pic 图床：红果 human/comic/ai 分类回的是 reading-sign.fqnovelpic.com
# 的签名 HEIC 封面（带 x-expires/x-signature）——Web/iOS/TV 都无法渲染 HEIC，
# 签名到期还会 403。同一 novel-pic id 搬到 novel.byteimg.com 主机 +
# ~tplv-shrink 即得无签名、永久有效的 JPEG（与 app.py 的海报归一化保持一致，
# 这里同步一份实现，避免 hongguo 侧强依赖 app 模块）。
_FQNOVEL_PIC_RE = re.compile(r"^https?://[^/]*fqnovelpic\.com/novel-pic/([0-9A-Za-z]+)")

# 内核返回体里可能是“列表”的键名（按优先级）。
_ROW_KEYS = ("list", "items", "data", "rows", "results", "records", "videos",
             "series", "episodes", "books", "ranks", "content", "seasons")


# ---------------------------------------------------------------- 异常


class HongguoError(Exception):
    """红果适配层统一异常基类。status 为上游 HTTP 状态（无则 None）。"""

    def __init__(self, message: str = "", *, status: int | None = None):
        super().__init__(message or "hongguo error")
        self.status = status


class HongguoUnavailable(HongguoError):
    """内核未就绪 / 连接失败 / 超时：调用方应静默降级，不报错给用户。"""


class HongguoBadResponse(HongguoError):
    """内核返回了非预期内容（非 JSON、code 非 0、5xx 重试后仍失败）。"""


# ---------------------------------------------------------------- 配置


@dataclass(frozen=True)
class HgSettings:
    """红果运行时配置（由 config.json / 环境变量经 config.get() 汇总）。"""

    enabled: bool = True
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    base_url: str = ""
    timeout: float = 8.0
    quality: str = DEFAULT_QUALITY
    api_key: str = ""
    api_key_header: str = API_KEY_HEADER
    search_limit: int = 20
    page_size: int = 10
    cache_ttl: float = 300.0
    throttle_ms: int = 260
    attempts: int = 2
    retry_backoff: float = 0.2
    cover_proxy: bool = True
    kernel_dir: str = ""
    node_bin: str = ""
    download_dir: str = ""
    cache_dir: str = ""

    @property
    def root(self) -> str:
        """内核 base_url：显式配置优先，否则按 host/port 拼（不含尾斜杠）。"""
        if self.base_url:
            return self.base_url.rstrip("/")
        host = self.host or DEFAULT_HOST
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"  # IPv6 字面量
        return f"http://{host}:{int(self.port or DEFAULT_PORT)}"

    def url(self, path: str, params: Mapping[str, Any] | None = None) -> str:
        path = "/" + str(path or "").lstrip("/")
        query = ""
        if params:
            cleaned = {k: v for k, v in params.items() if v is not None}
            if cleaned:
                query = "?" + urlencode(cleaned)
        return self.root + path + query


def _cfg_get(raw: Mapping[str, Any], key: str, default: Any) -> Any:
    value = raw.get(key, default)
    return default if value is None else value


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "是", "开"):
        return True
    if text in ("0", "false", "no", "off", "否", "关", ""):
        return False
    return default


def _as_float(value: Any, default: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if out >= 0 else default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _config_dict() -> dict:
    """读取 proxy/config 的当前配置；不可用时返回空 dict（模块可独立测试）。"""
    try:
        import config as _config  # noqa: PLC0415 - 延迟导入，避免循环依赖
    except Exception:  # noqa: BLE001
        return {}
    try:
        # 注意：config 模块导出的是 Config 实例 config.config，
        # 直接调用模块级 _config.get() 会 AttributeError 并静默退回默认值，
        # 导致管理台保存的红果参数（端口/画质/每页条数等）全部不生效。
        inst = getattr(_config, "config", None)
        data = inst.get() if inst is not None else _config.get()
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def plugin_root() -> Path:
    """插件根目录（proxy 的上一级）。内核与 Node 独立运行时都放在它下面。"""
    return Path(__file__).resolve().parent.parent


def load_settings(raw: Mapping[str, Any] | None = None) -> HgSettings:
    """把配置字典规整成 HgSettings；任何脏值都退回默认值。"""
    data = dict(raw) if raw is not None else _config_dict()
    default_root = plugin_root()
    kernel_dir = str(_cfg_get(data, "hongguo_kernel_dir", "") or "")
    node_bin = str(_cfg_get(data, "hongguo_node_bin", "") or "")
    return HgSettings(
        enabled=_as_bool(_cfg_get(data, "hongguo_enabled", True), True),
        host=str(_cfg_get(data, "hongguo_host", DEFAULT_HOST) or DEFAULT_HOST),
        port=_as_int(_cfg_get(data, "hongguo_port", DEFAULT_PORT), DEFAULT_PORT),
        base_url=str(_cfg_get(data, "hongguo_base_url", "") or ""),
        timeout=_as_float(_cfg_get(data, "hongguo_timeout", 8.0), 8.0),
        quality=str(_cfg_get(data, "hongguo_quality", DEFAULT_QUALITY)
                    or DEFAULT_QUALITY),
        api_key=str(_cfg_get(data, "hongguo_api_key", "") or ""),
        api_key_header=str(_cfg_get(data, "hongguo_api_key_header",
                                    API_KEY_HEADER) or API_KEY_HEADER),
        search_limit=max(1, _as_int(_cfg_get(data, "hongguo_search_limit", 20), 20)),
        page_size=max(1, min(200, _as_int(_cfg_get(data, "hongguo_page_size", 10), 10))),
        cache_ttl=_as_float(_cfg_get(data, "hongguo_cache_ttl", 300.0), 300.0),
        throttle_ms=max(0, _as_int(_cfg_get(data, "hongguo_throttle_ms", 260), 260)),
        attempts=max(1, _as_int(_cfg_get(data, "hongguo_attempts", 2), 2)),
        retry_backoff=_as_float(_cfg_get(data, "hongguo_retry_backoff", 0.2), 0.2),
        cover_proxy=_as_bool(_cfg_get(data, "hongguo_cover_proxy", True), True),
        kernel_dir=kernel_dir or str(default_root / "kernel" / "hongguo"),
        # 运行时路径统一由 kernel_paths/_resolve_node_bin 解析（内嵌包优先），
        # 这里只保留用户显式配置值，空串表示“未指定”。
        node_bin=node_bin,
        download_dir=str(_cfg_get(data, "hongguo_download_dir", "") or ""),
        cache_dir=str(_cfg_get(data, "hongguo_cache_dir", "") or ""),
    )


def enabled(raw: Mapping[str, Any] | None = None) -> bool:
    """红果总开关：默认开启（单接管层默认同时提供在线资源与红果短剧）。"""
    return load_settings(raw).enabled


def appdata_dir() -> Path:
    """插件数据目录：Node 运行时的私有安装位置。

    飞牛按卷分配 appdata（/vol1、/vol2...），安装时组件会传 TRIM_PKGVAR；
    运行期（systemd 单元）没有该变量，退化为按卷探测，最后兜底 vol1。
    """
    env = (os.environ.get("FNMEDIA_APPDATA")
           or os.environ.get("TRIM_PKGVAR") or "").strip()
    if env:
        return Path(env)
    try:
        for cand in sorted(_glob.glob("/vol*/@appdata/movie-ext")):
            path = Path(cand)
            if path.is_dir():
                return path
    except OSError:
        pass
    return Path("/vol1/@appdata/movie-ext")


def private_node_bin() -> Path:
    """插件私有 Node（未内置，缺失时由 deploy/ensure_node.sh 自动安装）。"""
    return appdata_dir() / "node" / "bin" / _NODE_EXE


_APPCENTER_NODE_APP_ENV = "FNMEDIA_APPCENTER_NODE_APP"
_DEFAULT_APPCENTER_NODE_APP = "nodejs_v24"
# 应用中心可能同时装多个 nodejs_v*，版本号高不代表一定能跑：例如 nodejs_v26 在部分
# 飞牛系统上缺 libatomic.so.1，二进制存在却一执行就报错。所以非显式配置的候选必须
# 实测 `node -v` 过关，再按大版本过滤，避免把一个起不来的解释器交给内核。
_NODE_MIN_MAJOR = 18
_NODE_PROBE_CACHE: dict[str, bool] = {}


def _node_runnable(path: Path, min_major: int = _NODE_MIN_MAJOR) -> bool:
    """实测候选 node 能否执行且大版本达标（按路径缓存，避免反复起子进程）。"""
    key = str(path)
    if key in _NODE_PROBE_CACHE:
        return _NODE_PROBE_CACHE[key]
    ok = False
    try:
        if path.is_file():
            proc = subprocess.run(
                [key, "-v"], capture_output=True, text=True, timeout=10, check=False
            )
            if proc.returncode == 0:
                m = re.match(r"v(\d+)", (proc.stdout or "").strip())
                ok = bool(m) and int(m.group(1)) >= min_major
    except (OSError, subprocess.SubprocessError):
        ok = False
    _NODE_PROBE_CACHE[key] = ok
    return ok


def _appcenter_node_major(path: str) -> int:
    """从 nodejs_vNN 目录名里取大版本号，用于多版本共存时优先选高版本。"""
    match = re.search(r"nodejs_v(\d+)", path)
    return int(match.group(1)) if match else 0


def _appcenter_node_candidates() -> list[Path]:
    """应用中心 nodejs 应用提供的 Node：指定应用（默认 nodejs_v24）优先，其余按大版本降序。

    应用中心安装的 nodejs 路径带版本目录且会随升级漂移（nodejs_v24 -> nodejs_v26），
    所以用通配探测而不是写死单一版本；不同飞牛版本安装根目录也不一致
    （/usr/local/apps/@appcenter 或 /volX/@appcenter），内部还可能是 bin/node、
    repo/bin/node、<子目录>/bin/node 三种布局。
    """
    app = (os.environ.get(_APPCENTER_NODE_APP_ENV) or _DEFAULT_APPCENTER_NODE_APP).strip()
    out: list[Path] = []
    roots = ["/usr/local/apps/@appcenter", *sorted(_glob.glob("/vol*/@appcenter"))]
    for root in roots:
        for pattern in (
            f"{root}/{app}/bin/{_NODE_EXE}",
            f"{root}/{app}/repo/bin/{_NODE_EXE}",
            f"{root}/{app}/*/bin/{_NODE_EXE}",
        ):
            try:
                out.extend(Path(hit) for hit in sorted(_glob.glob(pattern)))
            except OSError:
                continue
    others = [
        path
        for path in (*_glob.glob("/usr/local/apps/@appcenter/nodejs_v*"),
                     *_glob.glob("/vol*/@appcenter/nodejs_v*"))
        if os.path.basename(path) != app
    ]
    for base in sorted(others, key=_appcenter_node_major, reverse=True):
        for pattern in (
            f"{base}/bin/{_NODE_EXE}",
            f"{base}/repo/bin/{_NODE_EXE}",
            f"{base}/*/bin/{_NODE_EXE}",
        ):
            try:
                out.extend(Path(hit) for hit in sorted(_glob.glob(pattern)))
            except OSError:
                continue
    return out


def _external_node_candidates() -> list[Path]:
    """除显式配置外的外部 Node 候选：应用中心 nodejs（默认 nodejs_v24）> 插件私有副本。

    安装/升级时由 deploy/ensure_node.sh 负责把应用中心 nodejs 拉起，因此这里让
    应用中心版本优先，插件私有副本只作为它不可用时的兜底。
    """
    out: list[Path] = _appcenter_node_candidates()
    out.append(private_node_bin())
    return out


def _resolve_node_bin(st: HgSettings, kernel_dir: Path) -> str:
    """解析 Node 运行时：显式配置 > 外部 Node > 旧内嵌包 > 系统 PATH。

    本插件已不再内置 Node：发布包里没有 ``<kernel>/node``，运行时优先复用
    用户系统/应用中心已有的 Node，其次用安装时自动装到 ``<appdata>/node`` 的
    私有副本；旧版本升级上来的残留内嵌目录仍保留在候选里，避免升级瞬间不可用。
    显式配置存在但文件缺失时保留原值，由 supervise 记日志暴露错配路径，
    而不是静默换成别的解释器。
    """
    explicit = str(getattr(st, "node_bin", "") or "")
    candidates: list[Path | None] = [Path(explicit) if explicit else None]
    candidates.extend(_external_node_candidates())
    # 旧内嵌布局（v1.4.1 及更早的包）：仅作兼容，新包不会再有这些目录
    candidates.extend([
        kernel_dir / "node" / "bin" / _NODE_EXE,
        kernel_dir / "node" / _NODE_EXE,
        plugin_root() / "kernel" / "node" / _NODE_EXE,
    ])
    for idx, cand in enumerate(candidates):
        if cand is None:
            continue
        try:
            if not cand.is_file():
                continue
        except OSError:
            continue
        # idx=0 是显式配置，存在即用；其余候选必须实测能跑（存在但起不来的版本要跳过）
        if idx > 0 and not _node_runnable(cand):
            logging.getLogger(__name__).debug("跳过不可用的 node 候选：%s", cand)
            continue
        return str(cand)
    # 最后兜底系统 PATH：交给子进程按 PATH 解析，探测失败则返回裸名
    found = shutil.which(_NODE_EXE)
    return str(found) if found else (explicit or _NODE_EXE)


def _node_bin_source(node_bin: str, st: HgSettings) -> str:
    """反查 node 路径的来源，供管理台展示（诊断"用的是谁的 Node"）。"""
    explicit = str(getattr(st, "node_bin", "") or "")
    try:
        target = Path(node_bin).resolve()
    except OSError:
        return "unknown"
    if explicit:
        try:
            if Path(explicit).resolve() == target:
                return "explicit"
        except OSError:
            pass
    try:
        if private_node_bin().resolve() == target:
            return "plugin-private"
    except OSError:
        pass
    text = str(target)
    if "@appcenter" in text and "nodejs" in text:
        return "appcenter-nodejs"
    if text.startswith("/usr/local/apps/@appcenter/movie-ext") or "movie-ext" in text:
        return "bundled-legacy"
    return "system-path"


_NODE_VERSION_CACHE: dict[str, str] = {}


def _node_version(node_bin: str) -> str:
    """读取 node 版本（按路径缓存；失败返回空串，绝不抛出）。"""
    if not node_bin:
        return ""
    cached = _NODE_VERSION_CACHE.get(node_bin)
    if cached is not None:
        return cached
    version = ""
    if os.path.isfile(node_bin):
        try:
            proc = subprocess.run(  # noqa: S603 - 固定参数，路径来自本模块解析
                [node_bin, "-v"], capture_output=True, text=True, timeout=5,
                check=False)
            if proc.returncode == 0:
                version = (proc.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            version = ""
    _NODE_VERSION_CACHE[node_bin] = version
    return version


def node_runtime_info(settings: HgSettings | None = None) -> dict:
    """Node 运行时现状：路径、版本、来源、是否就绪（供热状态接口使用）。"""
    st = settings or load_settings()
    kernel_dir = Path(st.kernel_dir) if st.kernel_dir else (
        plugin_root() / "kernel" / "hongguo")
    node_bin = _resolve_node_bin(st, kernel_dir)
    return {
        "node_bin": node_bin,
        "node_version": _node_version(node_bin),
        "node_source": _node_bin_source(node_bin, st),
        "node_ready": os.path.isfile(node_bin),
        "node_private_dir": str(appdata_dir() / "node"),
    }


def kernel_paths(settings: HgSettings | None = None) -> dict:
    """Node 内核的落盘布局（供 supervise 启动内核时使用）。

    Node 运行时不再随包内置；``node_bin`` 由 _resolve_node_bin 在运行时解析
    （显式配置 > 插件私有 > 应用中心 nodejs > 旧内嵌 > 系统 PATH）。
    """
    st = settings or load_settings()
    kernel_dir = Path(st.kernel_dir) if st.kernel_dir else (
        plugin_root() / "kernel" / "hongguo")
    node_bin = _resolve_node_bin(st, kernel_dir)
    return {
        "kernel_dir": str(kernel_dir),
        "main_js": str(kernel_dir / "server" / "src" / "main.js"),
        "config_json": str(kernel_dir / "server" / "config" / "config.json"),
        "node_bin": node_bin,
        "node_source": _node_bin_source(node_bin, st),
        "data_dir": st.cache_dir or str(kernel_dir / "server"),
        "stream_cache": st.cache_dir or str(kernel_dir / "server" / "stream-cache"),
        "download_dir": st.download_dir or str(kernel_dir / "download"),
        "arch": "x86_64",
    }


def kernel_env(base_env: Mapping[str, str] | None = None,
               settings: HgSettings | None = None) -> dict:
    """内核进程环境变量（PORT/HG_* 与 hongguo-web 一致）。

    只描述启动参数，不启动进程、不改任何配置文件。管理员口令（ADMIN_TOKEN）
    属敏感凭据，这里**绝不自动生成或写入**：内核绑 127.0.0.1 时无需口令，
    真要对内网暴露由用户显式配置后再由 supervise 传入。
    """
    st = settings or load_settings()
    env = {str(k): str(v) for k, v in (base_env or {}).items()}
    paths = kernel_paths(st)
    env["HOST"] = st.host or DEFAULT_HOST
    env["BIND_HOST"] = st.host or DEFAULT_HOST
    env["PORT"] = str(int(st.port or DEFAULT_PORT))
    env["HG_HONGGUO_DATA_DIR"] = paths["data_dir"]
    env["HG_HONGGUO_STREAM_CACHE"] = paths["stream_cache"]
    env["HG_HONGGUO_DOWNLOAD_DIR"] = paths["download_dir"]
    # 内核自带“启动即开浏览器”的行为，插件侧必须关掉（无桌面环境会报错）。
    env["HG_HG_OPEN_BROWSER"] = "0"
    if st.quality:
        env["HG_HG_QUALITY"] = st.quality
    if st.api_key:
        env["HG_HONGGUO_SESSION_API_KEY"] = st.api_key
    # 内嵌 node 是动态链接 ELF，精简系统常缺 libatomic.so.1；随包 lib 目录存在时
    # 前置进 LD_LIBRARY_PATH，让 ld.so 先命中自带库（不改系统、不依赖 apt 装库）。
    lib_dir = Path(paths["kernel_dir"]) / "node" / "lib"
    if lib_dir.is_dir():
        parts = [str(lib_dir)]
        old = env.get("LD_LIBRARY_PATH", "").strip()
        if old:
            parts.append(old)
        env["LD_LIBRARY_PATH"] = ":".join(parts)
    return env


# ---------------------------------------------------------------- guid


def _sanitize_id(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    text = _ID_SANITIZE_RE.sub("", text)[:64]
    if not text:
        raise ValueError("红果 series_id 为空或非法")
    return text


def _episode_no(value: Any) -> int:
    number = _as_int(value, 0)
    if number < 1:
        raise ValueError("红果集号必须 >= 1")
    return number


_CN_SEASON_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                  "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
                  "十一": 11, "十二": 12, "十三": 13, "十四": 14,
                  "十五": 15, "十六": 16, "十七": 17, "十八": 18,
                  "十九": 19, "二十": 20}
_SEASON_PATTERNS = (
    re.compile(r"^(.+?)[\s·:：\-—_*]*(?:第\s*([一二三四五六七八九十\d]{1,3})\s*季)$"),
    re.compile(r"^(.+?)[\s·:：\-—_*]*(?:第\s*([一二三四五六七八九十\d]{1,3})\s*部)$"),
    re.compile(r"^(.+?)[\s·:：\-—_*]*season\s*([0-9]{1,3})$", re.I),
)


def split_season_title(title: Any) -> tuple[str, int]:
    """把剧名拆成（基础名, 季号）：支持「第X季」「第X部」「Season N」。

    无季标记时季号为 1，基础名就是原名。列表去重与详情页归并共用这一套规则。
    """
    raw = _as_text(title)
    if not raw:
        return raw, 1
    for pattern in _SEASON_PATTERNS:
        m = pattern.match(raw)
        if not m:
            continue
        base = m.group(1).strip(" ·:：-—_*")
        token = m.group(2)
        if not base or not token:
            continue
        if token.isdigit():
            num = int(token)
        else:
            num = _CN_SEASON_NUM.get(token)
            if num is None and "十" in token:
                tens, _, ones = token.partition("十")
                num = ((_CN_SEASON_NUM.get(tens, 1) if tens else 1) * 10
                       + (_CN_SEASON_NUM.get(ones, 0) if ones else 0))
            num = num or 1
        return base, max(1, num)
    return raw, 1


def series_guid(series_id: Any) -> str:
    """剧集 guid：hg:s<series_id>。"""
    return f"{HG_PREFIX}s{_sanitize_id(series_id)}"


def season_guid(series_id: Any, season: Any = 1) -> str:
    """季 guid：hg:s<series_id>:g<season>（短剧恒为第 1 季）。"""
    number = _as_int(season, 1)
    if number < 1:
        number = 1
    return f"{HG_PREFIX}s{_sanitize_id(series_id)}:g{number}"


def episode_guid(series_id: Any, episode: Any) -> str:
    """单集 guid：hg:s<series_id>:e<episode>（集号 1 基）。"""
    return f"{HG_PREFIX}s{_sanitize_id(series_id)}:e{_episode_no(episode)}"


def _core(guid: Any) -> str:
    text = "" if guid is None else str(guid).strip()
    if not text.startswith(HG_PREFIX):
        raise ValueError(f"不是红果 guid: {text!r}")
    return text[len(HG_PREFIX):]


def media_guid(guid: Any) -> str:
    """飞牛 media_guid：hg:m:<item guid 主体>。"""
    return f"{HG_PREFIX}m:{_core(guid)}"


def video_guid(guid: Any) -> str:
    """飞牛 video_guid：hg:v:<item guid 主体>。"""
    return f"{HG_PREFIX}v:{_core(guid)}"


def is_hg_guid(guid: Any) -> bool:
    return isinstance(guid, str) and guid.strip().startswith(HG_PREFIX)


@dataclass(frozen=True)
class HgRef:
    """hg: guid 的反解结果。kind 取值：series / season / episode。"""

    kind: str
    series_id: str
    season: int = 1
    episode: int = 0
    guid: str = ""          # 去掉 media/video 前缀后的 item guid
    view: str = "item"      # item / media / video

    @property
    def item_guid(self) -> str:
        return self.guid or series_guid(self.series_id)

    @property
    def season_guid(self) -> str:
        return season_guid(self.series_id, self.season)

    @property
    def media_guid(self) -> str:
        return media_guid(self.item_guid)

    @property
    def video_guid(self) -> str:
        return video_guid(self.item_guid)


def parse_guid(guid: Any) -> HgRef | None:
    """反解 hg: guid；非红果 guid 或形态非法返回 None（绝不抛异常）。"""
    if not is_hg_guid(guid):
        return None
    core = _core(guid)
    view = "item"
    if core.startswith("m:"):
        view, core = "media", core[2:]
    elif core.startswith("v:"):
        view, core = "video", core[2:]
    elif core.startswith("a:"):
        view, core = "audio", core[2:]
    for pattern, kind in ((_EPISODE_RE, "episode"), (_SEASON_RE, "season"),
                          (_SERIES_RE, "series")):
        match = pattern.match(core)
        if not match:
            continue
        series_id = match.group(1)
        if kind == "episode":
            return HgRef("episode", series_id, 1, int(match.group(2)),
                         f"{HG_PREFIX}{core}", view)
        if kind == "season":
            return HgRef("season", series_id, int(match.group(2)), 0,
                         f"{HG_PREFIX}{core}", view)
        return HgRef("series", series_id, 1, 0, f"{HG_PREFIX}{core}", view)
    return None


def item_guid_of(guid: Any) -> str:
    """把 media/video guid 折叠回 item guid；非红果 guid 原样返回。"""
    ref = parse_guid(guid)
    return ref.item_guid if ref else (guid if isinstance(guid, str) else "")


# ---------------------------------------------------------------- 工具


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return default
    text = str(value).strip()
    return text if text else default


def _pick(row: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in row:
            value = row[key]
            if value is not None and value != "":
                return value
    return default


def normalize_cover(url: Any) -> str:
    """红果封面归一化：签名 HEIC 的 fqnovelpic 图改写为无签名 byteimg JPEG。

    与 app.py 的 _normalize_poster_url 行为一致（app 侧兜底、这里提前归一，
    让缓存里的 brief 与历史上报都是可直接渲染的 URL）；非字节图床原样返回。
    """
    text = _as_text(url)
    if not text:
        return ""
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith("http://"):
        text = "https://" + text[len("http://"):]
    if "fqnovelpic.com" not in text:
        return text
    match = _FQNOVEL_PIC_RE.match(text)
    if not match:
        return text
    return (f"https://p3-novel.byteimg.com/novel-pic/{match.group(1)}"
            "~tplv-shrink:640:0.image")


def image_path(url: Any, settings: HgSettings | None = None) -> str:
    """内核图片中转路径 /img?u=<原图>（绕过图床防盗链/签名）。"""
    text = normalize_cover(url)
    if not text or not text.startswith("http"):
        return ""
    st = settings or load_settings()
    if not st.cover_proxy:
        return text
    return f"/img?u={quote(text, safe='')}"


def _rows(payload: Any, depth: int = 0) -> list[dict]:
    """从任意形态的内核返回体里取出“行列表”。"""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict) or depth > 3:
        return []
    for key in _ROW_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            rows = [r for r in value if isinstance(r, dict)]
            if rows:
                return rows
        elif isinstance(value, dict):
            rows = _rows(value, depth + 1)
            if rows:
                return rows
    return []


# ---------------------------------------------------------------- 模型


@dataclass(frozen=True)
class HgSeries:
    """一部红果短剧（与 inject.OnlineTitle 的 brief 语义对齐，便于共用出口）。"""

    series_id: str
    title: str
    cover: str = ""
    overview: str = ""
    total: int = 0
    genre: str = "短剧"
    tags: tuple[str, ...] = ()
    score: str = "0"
    year: str = ""
    area: str = ""
    author: str = ""
    remarks: str = ""
    is_comic: bool = False
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False,
                                   repr=False, hash=False)

    @property
    def guid(self) -> str:
        return series_guid(self.series_id)

    @property
    def episodes(self) -> int:
        return max(0, _as_int(self.total, 0))

    @property
    def type_name(self) -> str:
        """给注入层用的中文类型名：短剧/漫剧都是连载剧集。"""
        return "漫剧" if self.is_comic else (self.genre or "短剧")

    def to_brief(self) -> dict:
        """转成与 inject.py 同构的 brief dict（自包含、可持久化）。"""
        return {
            "guid": self.guid,
            "series_id": self.series_id,
            "title": self.title,
            "type_name": self.type_name,
            "genre": self.genre,
            "tags": list(self.tags),
            "year": self.year,
            "area": self.area,
            "author": self.author,
            "poster": normalize_cover(self.cover),
            "overview": self.overview,
            "score": self.score,
            "remarks": self.remarks,
            "episodes": self.episodes,
            "is_comic": self.is_comic,
            "locator": {"kind": "hongguo", "series_id": self.series_id},
        }


@dataclass(frozen=True)
class HgEpisode:
    """单集。episode 为 1 基集号，vid 是内核取流用的视频 id。"""

    series_id: str
    episode: int
    title: str = ""
    vid: str = ""
    duration: int = 0
    playable: bool = True
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False,
                                   repr=False, hash=False)

    @property
    def guid(self) -> str:
        return episode_guid(self.series_id, self.episode)

    @property
    def season(self) -> int:
        return 1

    @property
    def index(self) -> int:
        """0 基下标（与 inject 的 index 语义对齐）。"""
        return max(0, self.episode - 1)

    def to_brief(self) -> dict:
        return {
            "ep_guid": self.guid,
            "online_guid": series_guid(self.series_id),
            "series_id": self.series_id,
            "index": self.index,
            "episode_number": self.episode,
            "ep_title": self.title or f"第{self.episode}集",
            "vid": self.vid,
            "duration": self.duration,
            "season": 1,
            "season_guid": season_guid(self.series_id, 1),
            "playable": self.playable,
        }


def series_from_raw(raw: Any, series_id: Any = None) -> HgSeries:
    """任意内核字段形态 -> HgSeries（字段缺失/脏值全部兜底）。"""
    row = raw if isinstance(raw, Mapping) else {}
    meta = row.get("meta")
    if isinstance(meta, Mapping):
        # 内核 /episodes 只回 meta + episodes 两个键，剧名/简介/封面/集数/状态/题材
        # 全在 meta 里；不展开会退化成假标题 f"红果短剧{系列ID}"，简介与封面为空。
        merged = dict(meta)
        eps_rows = row.get("episodes")
        if isinstance(eps_rows, (list, tuple)) and not merged.get("episode_cnt"):
            merged["episode_cnt"] = len(eps_rows)
        if not _as_text(merged.get("overview")) and _as_text(meta.get("abstract")):
            merged["overview"] = _as_text(meta.get("abstract"))
        cats = meta.get("category")
        if isinstance(cats, (list, tuple)) and cats and not merged.get("genre"):
            merged["genre"] = _as_text(cats[0])
        row = merged
    sid = _as_text(_pick(row, "series_id", "seriesId", "seriesid", "id",
                         "book_id", "bookId", default=series_id))
    if not sid:
        raise ValueError("内核返回缺少 series_id")
    tags_raw = _pick(row, "tags", "labels", "category",
                        "categories", default=[])
    if isinstance(tags_raw, str):
        tags = tuple(t.strip() for t in re.split(r"[,/、|]", tags_raw) if t.strip())
    else:
        tags = tuple(_as_text(t) for t in tags_raw if _as_text(t)) \
            if isinstance(tags_raw, (list, tuple)) else ()
    genre = _as_text(_pick(row, "genre", "category", "category_name", "type",
                           "type_name", default=""))
    comic_flag = _pick(row, "is_comic", "isComic", default=None)
    is_comic = _as_bool(comic_flag, False) if comic_flag is not None else \
        ("漫" in genre or "comic" in _as_text(
            _pick(row, "board", "source", default="")).lower())
    score = _pick(row, "score", "vote_average", "rating", default="0")
    return HgSeries(
        series_id=sid,
        title=_as_text(_pick(row, "title", "name", "series_name", "seriesName",
                             "book_name", "bookName", default=f"红果短剧{sid}")),
        cover=normalize_cover(_pick(row, "cover", "poster", "img", "image",
                                   "cover_url", "thumb", default="")),
        overview=_as_text(_pick(row, "overview", "description", "desc",
                                "intro", "summary", default="")),
        total=max(0, _as_int(_pick(row, "total", "episode_count", "episodes",
                                   "episode_num", "total_episodes",
                                   "serial_count", "episode_cnt", default=0), 0)),
        genre=genre or "短剧",
        tags=tags,
        score=_as_text(score, "0") or "0",
        year=_as_text(_pick(row, "year", "publish_year", "release_year",
                            default="")),
        area=_as_text(_pick(row, "area", "country", "region", default="")),
        author=_as_text(_pick(row, "author", "writer", default="")),
        remarks=_as_text(_pick(row, "remarks", "remark", "status_text", "status",
                               default="")),
        is_comic=is_comic,
        raw=dict(row),
    )


def episode_from_raw(raw: Any, series_id: Any, index: int = 0) -> HgEpisode:
    """任意字段形态 -> HgEpisode；集号缺失时用 index 兜底（0 基入参）。"""
    row = raw if isinstance(raw, Mapping) else {}
    number = _as_int(_pick(row, "episode", "episode_number", "ep", "index",
                           "sort", "num", default=0), 0)
    if number < 1:
        number = max(1, _as_int(index, 0) + 1)
    duration = sane_seconds(_as_int(_pick(row, "duration", "duration_ms",
                                         "length", default=0), 0))
    playable = _pick(row, "playable", "can_play", "play", default=None)
    return HgEpisode(
        series_id=_as_text(series_id),
        episode=number,
        title=_as_text(_pick(row, "title", "ep_title", "name", "episode_title",
                             default=f"第{number}集")),
        vid=_as_text(_pick(row, "vid", "video_id", "videoId", "vid_id",
                           default="")),
        duration=max(0, duration),
        playable=bool(_as_bool(playable, True)) if playable is not None else True,
        raw=dict(row),
    )


def episodes_from_payload(payload: Any, series_id: Any) -> list[HgEpisode]:
    """把 /episodes 的返回体规整成按集号升序、去重的 HgEpisode 列表。"""
    rows = _rows(payload)
    if not rows and isinstance(payload, Mapping):
        # 有些版本直接返回 {"episodes": {"1": {...}, "2": {...}}}
        maybe = payload.get("episodes")
        if isinstance(maybe, Mapping):
            rows = [dict(v, episode=k) for k, v in maybe.items()
                    if isinstance(v, Mapping)]
    out: dict[int, HgEpisode] = {}
    for i, row in enumerate(rows):
        try:
            ep = episode_from_raw(row, series_id, i)
        except ValueError:
            continue
        out.setdefault(ep.episode, ep)
    return [out[k] for k in sorted(out)]


def series_list_from_payload(payload: Any) -> list[HgSeries]:
    out: list[HgSeries] = []
    seen: set[str] = set()
    for row in _rows(payload):
        try:
            series = series_from_raw(row)
        except ValueError:
            continue
        if series.series_id in seen:
            continue
        seen.add(series.series_id)
        out.append(series)
    return out


# ---------------------------------------------------------------- 传输


async def _default_transport(method: str, url: str, *, params=None,
                             json_body=None, headers=None,
                             timeout: float | None = None) -> tuple[int, bytes]:
    """默认传输：httpx，信任环境关闭（内核在本机，系统代理会打断回环请求）。"""
    try:
        import httpx  # noqa: PLC0415 - 延迟导入，测试可完全脱离 httpx
    except Exception as exc:  # noqa: BLE001
        raise HongguoUnavailable("缺少 httpx 依赖，无法访问红果内核") from exc
    timeout = 8.0 if timeout is None else float(timeout)
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False,
                                     follow_redirects=True) as client:
            resp = await client.request(method, url, params=params,
                                        json=json_body,
                                        headers=headers or {})
            return resp.status_code, resp.content
    except Exception as exc:  # noqa: BLE001
        raise HongguoUnavailable(f"红果内核不可达：{type(exc).__name__}: {exc}",
                                ) from exc


# ---------------------------------------------------------------- 客户端


class HongguoClient:
    """红果内核 HTTP 客户端（异步、带 TTL 缓存、自动取本地密钥）。

    transport 可注入：签名 ``async (method, url, *, params, json_body,
    headers, timeout) -> (status, bytes)``，测试用假内核替代网络。
    """

    def __init__(self, settings: HgSettings | None = None, transport=None,
                 *, clock=None):
        self.settings = settings or load_settings()
        self._transport = transport or _default_transport
        self._clock = clock or time.monotonic
        self._cache: dict[tuple, tuple[float, Any]] = {}
        self._api_key = str(self.settings.api_key or "")
        self._lock = asyncio.Lock()
        self._last_call = 0.0

    # -- 基础 ---------------------------------------------------------
    @property
    def base_url(self) -> str:
        return self.settings.root

    def url(self, path: str, params: Mapping[str, Any] | None = None) -> str:
        return self.settings.url(path, params)

    def clear_cache(self) -> int:
        size = len(self._cache)
        self._cache.clear()
        return size

    def cache_size(self) -> int:
        return len(self._cache)

    def _cache_get(self, key: tuple) -> Any:
        hit = self._cache.get(key)
        if not hit:
            return None
        expires, value = hit
        if expires and expires < self._clock():
            self._cache.pop(key, None)
            return None
        return value

    def _cache_put(self, key: tuple, value: Any, ttl: float) -> None:
        if ttl and ttl > 0:
            self._cache[key] = (self._clock() + float(ttl), value)

    async def _throttle(self) -> None:
        """客户端侧最小请求间隔，避免高频搜索把内核打满（与内核节流同向）。"""
        gap = max(0, int(self.settings.throttle_ms)) / 1000.0
        if gap <= 0:
            return
        async with self._lock:
            now = self._clock()
            wait = self._last_call + gap - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = self._clock()

    @staticmethod
    def _decode(body: bytes | str | None) -> Any:
        if body is None:
            return {}
        if isinstance(body, bytes):
            try:
                body = body.decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                return {}
        text = str(body).strip()
        if not text:
            return {}
        try:
            import json as _json  # noqa: PLC0415
            return _json.loads(text)
        except Exception as exc:  # noqa: BLE001
            raise HongguoBadResponse(
                f"红果内核返回非 JSON：{text[:120]}") from exc

    @staticmethod
    def _unwrap(payload: Any) -> Any:
        """剥掉 {code,msg,data} 外壳；code 非 0/200 视为上游错误。"""
        if not isinstance(payload, Mapping):
            return payload
        code = payload.get("code", payload.get("errcode"))
        if code is not None and str(code).strip() not in ("0", "200", "None", ""):
            msg = _as_text(_pick(payload, "msg", "message", "error",
                                 default=""), "红果内核返回错误")
            raise HongguoError(f"红果内核错误 {code}: {msg}",
                               status=_as_int(code, None))
        data = payload.get("data")
        if isinstance(data, (Mapping, list)) and (
                "code" in payload or "msg" in payload or "success" in payload
                or "data" in payload):
            return data
        return payload

    async def api_key(self, *, refresh: bool = False) -> str:
        """内核本地密钥：配置优先，否则向 /api-key 现场签发（只取一次）。"""
        if refresh:
            self._api_key = ""
        if self._api_key:
            return self._api_key
        if self.settings.api_key:
            self._api_key = self.settings.api_key
            return self._api_key
        try:
            payload = await self.request("/api-key", auth=False, cache_ttl=0)
        except HongguoError:
            return ""
        key = ""
        if isinstance(payload, Mapping):
            key = _as_text(_pick(payload, "key", "api_key", "apiKey", "token",
                                 default=""))
        elif isinstance(payload, str):
            key = _as_text(payload)
        self._api_key = key
        return key

    async def auth_headers(self) -> dict:
        """转发/中转内核请求时要带的鉴权头（播放转发路由复用）。"""
        key = await self.api_key()
        if not key:
            return {}
        return {self.settings.api_key_header: key}

    async def request(self, path: str, *, params: Mapping[str, Any] | None = None,
                      method: str = "GET", json_body: Any = None,
                      auth: bool = True, timeout: float | None = None,
                      cache_ttl: float | None = None,
                      attempts: int | None = None) -> Any:
        """调用内核并按 {code,msg,data} 解包；失败抛 HongguoError 子类。"""
        method = (method or "GET").upper()
        ttl = self.settings.cache_ttl if cache_ttl is None else cache_ttl
        cacheable = method == "GET" and ttl and ttl > 0
        key = (path, tuple(sorted((params or {}).items())))
        if cacheable:
            hit = self._cache_get(key)
            if hit is not None:
                return hit

        url = self.url(path, params)
        tries = max(1, int(attempts if attempts is not None
                           else self.settings.attempts))
        refreshed = False
        last_exc: Exception | None = None
        # 用 while 而不是 for range(tries)：内核重启后刷新密钥的那次重试是
        # 补偿性的，不该吃掉用户配置的重试预算（attempts=1 时 for 会直接放弃）。
        attempt = 0
        while attempt < tries:
            attempt += 1
            headers = {"Accept": "application/json"}
            if auth:
                api_key = await self.api_key()
                if api_key:
                    headers[self.settings.api_key_header] = api_key
            try:
                await self._throttle()
                status, body = await self._transport(
                    method, url, params=None, json_body=json_body,
                    headers=headers,
                    timeout=timeout if timeout is not None
                    else self.settings.timeout)
            except HongguoError as exc:
                last_exc = exc
                await self._backoff(attempt - 1, tries)
                continue
            except Exception as exc:  # noqa: BLE001
                last_exc = HongguoUnavailable(
                    f"红果内核不可达：{type(exc).__name__}: {exc}")
                await self._backoff(attempt - 1, tries)
                continue

            status = _as_int(status, 0)
            if status in (401, 403) and auth and not refreshed:
                # 内核重启后密钥会重新签发：刷新一次并重试，不向用户报错。
                refreshed = True
                last_exc = HongguoError(f"红果内核拒绝访问（HTTP {status}）",
                                        status=status)
                await self.api_key(refresh=True)
                tries += 1  # 这次补偿性重试不占原有预算
                continue
            if status in (401, 403):
                last_exc = HongguoError(f"红果内核拒绝访问（HTTP {status}）",
                                        status=status)
                break
            if status >= 500:
                last_exc = HongguoBadResponse(
                    f"红果内核算力异常（HTTP {status}）", status=status)
                await self._backoff(attempt - 1, tries)
                continue
            if status >= 400:
                raise HongguoError(f"红果内核返回 HTTP {status}", status=status)

            payload = self._unwrap(self._decode(body))
            if cacheable:
                self._cache_put(key, payload, ttl)
            return payload

        raise last_exc or HongguoUnavailable("红果内核不可达")

    async def _backoff(self, attempt: int, tries: int) -> None:
        if attempt + 1 >= tries:
            return
        delay = max(0.0, float(self.settings.retry_backoff)) * (attempt + 1)
        if delay:
            await asyncio.sleep(delay)

    # -- 业务 ---------------------------------------------------------
    async def health(self, *, timeout: float | None = None) -> bool:
        if not self.settings.enabled:
            return False
        try:
            payload = await self.request("/health", auth=False, cache_ttl=0,
                                         attempts=1, timeout=timeout or 2.0)
        except HongguoError:
            return False
        if isinstance(payload, Mapping):
            return _as_bool(_pick(payload, "ok", "healthy", "status", "alive",
                                  default=True), True)
        return True

    async def status(self) -> dict:
        """扩展接口用状态快照（不抛异常）。"""
        started = time.perf_counter()
        reachable = await self.health()
        latency = int((time.perf_counter() - started) * 1000) if reachable else -1
        return {
            "enabled": bool(self.settings.enabled),
            "base_url": self.base_url,
            "reachable": reachable,
            "latency_ms": latency,
            "api_key": bool(await self.api_key()) if reachable else False,
            "quality": self.settings.quality,
            "cache_size": self.cache_size(),
            "port": int(self.settings.port),
        }

    async def rank(self, board: str = "recommend", limit: int | None = None,
                   *, timeout: float | None = None) -> list[HgSeries]:
        payload = await self.request("/rank", params={
            "board": board or "recommend",
            "limit": int(limit or self.settings.search_limit),
        }, timeout=timeout)
        return series_list_from_payload(payload)

    async def latest(self, genre: str = "short_play", *, only_today: bool = False,
                     limit: int | None = None,
                     timeout: float | None = None) -> list[HgSeries]:
        # 内核按 ``q.only_today !== 'false'`` 判定：缺省/空值都会被当成 true（今日上新）。
        # 必须显式传 "true"/"false"，否则 only_today=False 会被内核静默改成今日上新，
        # 导致板块只剩当天上新的十几条。
        payload = await self.request("/latest", params={
            "genre": genre or "short_play",
            "only_today": "true" if only_today else "false",
            "limit": int(limit or self.settings.search_limit) if limit else None,
        }, timeout=timeout)
        return series_list_from_payload(payload)

    async def search(self, keyword: str, offset: int = 0,
                     limit: int | None = None) -> list[HgSeries]:
        keyword = _as_text(keyword)
        if not keyword:
            return []
        payload = await self.request("/search", params={
            "q": keyword,
            "offset": max(0, _as_int(offset, 0)),
            "limit": max(1, _as_int(limit or self.settings.search_limit, 20)),
        })
        return series_list_from_payload(payload)

    async def search_page(self, keyword: str, offset: int = 0,
                          limit: int = 40) -> tuple[list[HgSeries], bool, int]:
        """搜索分页：内核 /search/page 会回 has_more/next_offset。

        简拼前缀（fx）在上游不是精确匹配，目标片可能排到第 4~6 页；
        调用方按首字母本地过滤并继续翻页。"""
        keyword = _as_text(keyword)
        if not keyword:
            return [], False, 0
        off = max(0, _as_int(offset, 0))
        payload = await self.request("/search/page", params={
            "q": keyword,
            "offset": off,
            "limit": max(1, min(100, _as_int(limit, 40))),
        })
        rows = series_list_from_payload(payload)
        meta = payload if isinstance(payload, Mapping) else {}
        has_more = bool(meta.get("has_more"))
        nxt = _as_int(meta.get("next_offset"), off + len(rows))
        return rows, has_more, max(off, nxt)

    async def series(self, series_id: Any, *, fallback_title: str = "") -> HgSeries:
        """剧集元数据：优先 /episodes（一次调用同时拿到剧集信息与集列表）。"""
        sid = _sanitize_id(series_id)
        payload = await self.request("/episodes", params={"series_id": sid})
        row = payload if isinstance(payload, Mapping) else {}
        series = series_from_raw(row, sid)
        episodes = episodes_from_payload(payload, sid)
        if not series.total and episodes:
            series = replace(series, total=len(episodes))
        if not series.title and fallback_title:
            series = replace(series, title=fallback_title)
        return series

    async def episodes(self, series_id: Any) -> list[HgEpisode]:
        sid = _sanitize_id(series_id)
        payload = await self.request("/episodes", params={"series_id": sid})
        return episodes_from_payload(payload, sid)

    async def seasons(self, series_id: Any, title: Any = "") -> list[dict]:
        """季列表：把内核按剧名归并出的其他季原样带回来。

        每一条都带自己的 series_id / 封面 / 集数，上层据此做成可点播的独立
        季卡；内核结果永远不含当前剧本身（findOtherSeasons 内部排除），这里
        补进去。title 传剧名可省内核一次 /episodes 回源（不传由内核自己拉，
        冷启动要数秒）。
        """
        sid = _sanitize_id(series_id)
        params: dict[str, Any] = {"series_id": sid}
        text = _as_text(title)
        if text:
            params["title"] = text
        payload = await self.request("/seasons", params=params)
        rows = _rows(payload)
        meta = payload if isinstance(payload, Mapping) else {}
        cur_season = _as_int(meta.get("season"), 1) or 1
        out: list[dict] = []
        seen: set[str] = set()
        for i, row in enumerate(rows):
            member_id = _as_text(_pick(row, "series_id", "seriesId", default=""))
            if not member_id:
                continue
            try:
                member_id = _sanitize_id(member_id)
            except ValueError:
                continue
            if member_id == sid or member_id in seen:
                continue
            seen.add(member_id)
            number = _as_int(_pick(row, "season", "season_number", "index",
                                   default=0), 0) or (i + 1)
            out.append({
                "season": number,
                "series_id": member_id,
                "title": _as_text(_pick(row, "title", "name", default="")),
                "cover": normalize_cover(_pick(row, "cover", "poster",
                                                default="")),
                "episodes": _as_int(_pick(row, "episode_cnt", "episodes",
                                          "episode_count", "total",
                                          default=0), 0),
                "copyright": _as_text(_pick(row, "copyright", default="")),
            })
        if not any(m["series_id"] == sid for m in out):
            out.append({"season": cur_season, "series_id": sid,
                        "title": "", "cover": "", "episodes": 0,
                        "copyright": ""})
        out.sort(key=lambda m: (m["season"], -m["episodes"]))
        return out

    async def play(self, series_id: Any, episode: Any) -> dict:
        """起播信息：返回 {series_id, episode, vid, url, quality}。"""
        sid = _sanitize_id(series_id)
        number = _episode_no(episode)
        payload = await self.request("/play", params={
            "series_id": sid, "episode": number})
        row = payload if isinstance(payload, Mapping) else {}
        return {
            "series_id": sid,
            "episode": number,
            "vid": _as_text(_pick(row, "vid", "video_id", "videoId", default="")),
            "url": _as_text(_pick(row, "url", "video_url", "play_url",
                                  "stream_url", default="")),
            "quality": _as_text(_pick(row, "quality", "resolution",
                                      default=self.settings.quality)),
            "raw": row,
        }

    async def video_url(self, vid: Any) -> str:
        payload = await self.request("/video_url", params={"vid": _as_text(vid)},
                                     cache_ttl=0)
        if isinstance(payload, Mapping):
            return _as_text(_pick(payload, "url", "video_url", "play_url",
                                  default=""))
        return _as_text(payload)

    def stream_path(self, vid: Any, quality: str | None = None) -> str:
        """内核 HLS 取流路径（/stream?vid=..&quality=..），供转发路由拼接。"""
        params = {"vid": _as_text(vid),
                  "quality": quality or self.settings.quality}
        cleaned = {k: v for k, v in params.items() if v}
        return "/stream?" + urlencode(cleaned) if cleaned else "/stream"

    async def resolve_share(self, text: str) -> dict:
        payload = await self.request("/share/resolve", method="POST",
                                     json_body={"text": _as_text(text)},
                                     cache_ttl=0)
        row = payload if isinstance(payload, Mapping) else {}
        return {
            "series_id": _as_text(_pick(row, "series_id", "seriesId", "id",
                                        default="")),
            "episode": _as_int(_pick(row, "episode", "episode_number",
                                     default=0), 0),
            "raw": row,
        }

    async def download(self, series_id: Any, start: int = 1,
                       end: int = 0) -> dict:
        sid = _sanitize_id(series_id)
        payload = await self.request("/download/task", method="POST",
                                     json_body={"series_id": sid,
                                                "start": max(1, _as_int(start, 1)),
                                                "end": max(0, _as_int(end, 0))},
                                     cache_ttl=0)
        return payload if isinstance(payload, Mapping) else {}

    async def download_task(self, task_id: Any) -> dict:
        payload = await self.request("/download/task",
                                     params={"id": _as_text(task_id)},
                                     cache_ttl=0)
        return payload if isinstance(payload, Mapping) else {}

    async def aclose(self) -> None:
        """释放资源：默认传输是每次请求临时建 client，这里只需清缓存。"""
        self.clear_cache()


# ---------------------------------------------------------------- 单例

_client: HongguoClient | None = None
_client_fingerprint: tuple | None = None


def _fingerprint(st: HgSettings) -> tuple:
    # quality 必须进指纹：漏了它会命中「配置未变」的旧单例，管理台保存后
    # status() 仍回填旧值，表现为「画质偏好改了没保存上」。
    return (st.enabled, st.root, st.api_key, st.quality,
            st.search_limit, st.page_size, st.cache_ttl, st.throttle_ms,
            st.cover_proxy)


def client(settings: HgSettings | None = None) -> HongguoClient:
    """进程内共享客户端；配置变化（端口/密钥/画质）时自动重建。"""
    global _client, _client_fingerprint
    st = settings or load_settings()
    fp = _fingerprint(st)
    if _client is None or _client_fingerprint != fp:
        _client = HongguoClient(st)
        _client_fingerprint = fp
    return _client


def reset_client() -> None:
    global _client, _client_fingerprint
    _client = None
    _client_fingerprint = None


def _b64url(text: str) -> str:
    return _b64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def describe(settings: HgSettings | None = None) -> dict:
    """无副作用的内核描述（诊断/状态接口直接用）。"""
    st = settings or load_settings()
    paths = kernel_paths(st)
    return {
        "enabled": bool(st.enabled),
        "base_url": st.root,
        "port": int(st.port),
        "arch": paths["arch"],
        "kernel_dir": paths["kernel_dir"],
        "main_js": paths["main_js"],
        "node_bin": paths["node_bin"],
        "quality": st.quality,
        "search_limit": st.search_limit,
        "page_size": st.page_size,
    }


__all__ = [
    "HG_PREFIX", "DEFAULT_HOST", "DEFAULT_PORT", "DEFAULT_QUALITY",
    "API_KEY_HEADER", "HongguoError", "HongguoUnavailable",
    "HongguoBadResponse", "HgSettings", "HgSeries", "HgEpisode", "HgRef",
    "HongguoClient", "client", "reset_client", "load_settings", "enabled",
    "plugin_root", "kernel_paths", "kernel_env", "describe",
    "series_guid", "season_guid", "episode_guid", "media_guid", "video_guid",
    "is_hg_guid", "parse_guid", "item_guid_of",
    "normalize_cover", "image_path", "series_from_raw", "episode_from_raw",
    "episodes_from_payload", "series_list_from_payload",
    "quote", "urlencode",
]
