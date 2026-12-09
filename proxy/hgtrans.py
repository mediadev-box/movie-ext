#!/usr/bin/env python3
"""红果短剧：服务端转码（HEVC → H.264），按端开关。

为什么需要：红果只给 HEVC(H.265)。手机芯片有 HEVC 硬解所以流畅；浏览器
根本没有 HEVC 解码器所以网页版直接播不出来；入门投影/盒子（MT9269 这类）
只能软解或低性能硬解，表现就是"能出画面但一直卡"。信号层无解，只能把
HEVC 转成 H.264 再喂给这些端。

约束：
1. 只对配置里勾选的端生效（电视/网页/手机可分别选），手机默认不转——
   它能自己解，没必要吃 NAS 算力。
2. 转码失败、首片超时、ffmpeg 缺失，一律回退原始流，绝不把"能播"变"不能播"。
3. 每个 (剧, 集, 高度) 一个 ffmpeg 会话；同一集重播复用同一会话，
   空闲 3 分钟回收，最多同时 3 路，超出回收最久未用的。
4. 输出 HLS 切片到 state/hgtrans/<sid>/，清单由调用方回给播放器。
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from hongguo import sane_seconds

_STATE_DIR = Path(__file__).resolve().parent.parent / "state"
TRANS_DIR = _STATE_DIR / "hgtrans"

# 端分组：配置里存组名，映射到 client.parse_user_agent 的 kind
KIND_GROUPS = {
    "tv": {"tv"},
    "web": {"web"},
    "mobile": {"android", "ios"},
    "unknown": {"unknown"},
}
GROUP_LABELS = {"tv": "电视 / 盒子", "web": "网页", "mobile": "手机", "unknown": "未识别"}

_MAX_SESSIONS = 3
_IDLE_SECONDS = 180.0
_READY_TIMEOUT = 16.0          # 等首片最长时间（起播会等这么久）
_MAX_HEIGHT = 1080
_MIN_HEIGHT = 360
# 容量淘汰的「在播保护」：最近这么久内被取过分片的会话不参与淘汰。
# 上限只是兜底，绝不能为了守上限去掐正在播的会话——掐掉就是客户端分片
# 404、只能退出重进，比多占几十 MB 严重得多。
_KEEP_ACTIVE_SECONDS = 30.0

_lock = threading.RLock()
_sessions: dict[str, dict] = {}      # key -> session
# 每个 session key 一把协程锁：串行化「复用检查 → 建会话」这段临界区，
# 避免同一 key 并发请求时重复起 ffmpeg、后写覆盖先写、旧 sid 变成 404。
_build_locks: dict[str, asyncio.Lock] = {}
# 已退役但仍可能被客户端取分片的目录：sid -> 回收截止时间。会话被替换/淘汰
# 时不立刻删目录，给已经在播的客户端留一条活路，到期再由 _gc 清掉。
_retired: dict[str, float] = {}
_probe_cache: dict = {"ts": 0.0, "v": None}

# 飞牛影视服务自带的 FFmpeg（带 Intel QSV/VA-API、AMD、NVIDIA、ARM 硬件加速），
# 复用它可以省掉自己装 ffmpeg。它是动态链接的，调用时必须注入其私有动态库与
# VA-API 驱动路径（见 _ffmpeg_env）。
_FNOS_FFMPEG = "/usr/trim/lib/mediasrv/ffmpeg"
_FNOS_LIB = "/usr/trim/lib/mediasrv/lib"
_FNOS_DRI = "/usr/trim/lib/mediasrv/lib/dri"


def _ffmpeg_env() -> dict:
    """为飞牛自带 ffmpeg 注入私有 .so 与 VA-API 驱动路径。

    飞牛 ffmpeg 不是静态编译的，直接裸跑会报「找不到 libavcodec.so 等」；
    VA-API 驱动（iHD_drv_video.so 等）也不在系统默认位置。这里只做环境变量
    拼装，路径不存在时静默跳过，不影响普通 ffmpeg。
    """
    env = dict(os.environ)
    if os.path.isdir(_FNOS_LIB):
        prev = env.get("LD_LIBRARY_PATH")
        env["LD_LIBRARY_PATH"] = _FNOS_LIB if not prev else _FNOS_LIB + ":" + prev
    if os.path.isdir(_FNOS_DRI):
        env["LIBVA_DRIVERS_PATH"] = _FNOS_DRI
    return env

_SEG_RE = re.compile(r"^seg\d{5}\.ts$")

# 切片时长（与 ffmpeg 的 -hls_time 保持一致；VOD 清单按它换算总片数）
_HLS_TIME = 2.0
# 分片还没转出来时，请求最多顶住等多久（秒）。播放器取到未产出的片只会缓冲，
# 比立刻 404（=这一集播完了）好得多。
_SEG_WAIT = 40.0

# 播放器要的片号比「已产出的最大片号」还超前多少片，就认定它在 seek（续播拖过
# 进度、点了历史里看过的集），而不是正常跟播。正常跟播最多超前一两片。
_SEEK_SLACK = 4
# 定位进程已经在跑的时候，只要求片号在它起点之后这么多片以内就沿用它，不重起。
# 播放器是一路往前的：定位到 100 之后下一次就要 101、102……旧逻辑每一步都判定
# 「片号变了」→ 杀掉进程从 101 重起 → 再 102 重起，等于每 2 秒砍一次转码，
# 画面就是一顿一顿，CPU 还翻倍。这里给 30 片（约 60 秒）的沿用窗口。
_SEEK_REUSE_AHEAD = 30
# 从指定片号另起一路后，等它出首片的独享预算（秒）。定位只转后半段，
# 正常几秒就出，给 30 秒是留给上游卡一下的余量。
_SEEK_WAIT = 30.0
# 被证明「跑不出整集」的加速档：档位 → 记录时间。10 分钟内不再优先使用。
_accel_bad: dict[str, float] = {}
_ACCEL_BAD_TTL = 600.0

_HEVC_HINTS = ("hvc1", "hev1", "hvc2", "dvh1", "dvhe", "h265", "hevc")
_AVC_HINTS = ("avc1", "avc3", "h264")


# ------------------------------------------------------------------ 配置
def _cfg() -> dict:
    """读扩展配置（热加载）。

    注意这里必须拿 Config 实例：config 模块本身没有 get()，早先写成
    `config.get()` 会抛 AttributeError 又被打包吞掉，导致本模块永远读到空
    字典、所有转码参数退化成硬编码默认值（表现为管理台勾了端/改了数值，
    保存后立刻被打回 tv + 720/1800/1024）。
    """
    try:
        from config import config as _cfgobj
        return _cfgobj.get() or {}
    except Exception:  # noqa: BLE001
        return {}


def enabled_total() -> bool:
    """红果转码总开关，默认开启（转码本身按端生效，失败自动回退）。"""
    try:
        return bool(_cfg().get("hongguo_transcode", True))
    except Exception:  # noqa: BLE001
        return False


def target_groups() -> set[str]:
    """哪几个端要转码 —— 就这三个勾，别处没有第二套说法。

    一个都不勾＝空集＝全部直连原始流（设备能自己解就不该转）。
    """
    raw = _cfg().get("hongguo_transcode_clients") or []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
    got = {str(x).strip().lower() for x in raw if str(x).strip()}
    return {g for g in got if g in KIND_GROUPS}


def out_height() -> int:
    try:
        h = int(_cfg().get("hongguo_transcode_height") or 720)
    except (TypeError, ValueError):
        h = 720
    return max(_MIN_HEIGHT, min(_MAX_HEIGHT, h))


def cache_limit_mb() -> int:
    """切片目录总容量上限（MB），默认 1 GB。"""
    try:
        v = int(_cfg().get("hongguo_transcode_cache_mb") or 1024)
    except (TypeError, ValueError):
        v = 1024
    return max(64, min(8192, v))


def out_bitrate() -> int:
    try:
        b = int(_cfg().get("hongguo_transcode_bitrate") or 1800)
    except (TypeError, ValueError):
        b = 1800
    return max(400, min(8000, b))


def enabled_for(request) -> bool:
    """这次请求所属的端要不要转码：总开关开着，且那个端被勾上了。

    设备差异只有一处表达——三个勾。勾了就是这个端解不动 HEVC，勾了才转；
    没勾就直连原始流。不再有「按 IP/UA 点名」的第二套名单。
    """
    if not enabled_total() or request is None:
        return False
    try:
        import client as clientmod
        # 不直接读 UA：这台设备认不出 UA 的那些请求（播放器自己的网络栈）
        # 要用「它上次的明确身份」兜底，否则勾了电视也会被判成手机。
        kind = clientmod.resolve(request).kind
    except Exception:  # noqa: BLE001
        return False
    for g in target_groups():
        if kind in KIND_GROUPS.get(g, set()):
            return True
    return False


# ---------------------------------------------------------------- 例外名单
# 已移除：以前还有一套「按 IP/UA 片段点名强制转码 / 强制直连」的名单，
# 和三个勾说的是同一件事（给谁转码），两套同时存在就会互相推翻（勾了电视、
# 名单里又把它钉在直连）。现在只认三个勾，配置里的旧键会被 migrate 掉。


def should_convert(playlist_text: str) -> bool:
    """清单是否值得转码：HEVC 必转；已是 H.264 不转；判断不出时按转码处理。"""
    low = (playlist_text or "").lower()
    if not low.strip():
        return True
    if any(k in low for k in _HEVC_HINTS):
        return True
    if any(k in low for k in _AVC_HINTS):
        return False
    return True


# ------------------------------------------------------------------ 探测
def _find_ffmpeg() -> str:
    """选转码用的 ffmpeg：**飞牛自带的优先**。

    飞牛影视服务自带的 `/usr/trim/lib/mediasrv/ffmpeg` 才是这台机器的硬件
    转码入口：它带 Intel 核显的 VA-API/QSV、私有动态库与驱动路径（见
    `_ffmpeg_env`），也是官方播放器转码在用的一套。系统 PATH 里的「裸
    ffmpeg」往往没编 qsv/vaapi、或者找不到 /usr/trim 下的驱动，硬转会静默
    失败退化成软转（N150 软解 HEVC 直接卡死）。

    所以顺序是：飞牛自带 → 系统 PATH → 其它常见安装位置。另装 ffmpeg 不是
    必需项，它只是飞牛自带缺失时的兜底。
    """
    if os.path.exists(_FNOS_FFMPEG) and os.access(_FNOS_FFMPEG, os.X_OK):
        return _FNOS_FFMPEG
    exe = shutil.which("ffmpeg") or ""
    if exe:
        return exe
    for p in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg",
              "/opt/ffmpeg/bin/ffmpeg", "/vol1/@appcenter/ffmpeg/bin/ffmpeg"):
        if os.path.exists(p):
            return p
    return ""


def probe(force: bool = False) -> dict:
    """找 ffmpeg、判断硬件加速（VA-API 优先于 QSV）。结果缓存 60 秒。

    用的是飞牛自带那套（`_find_ffmpeg`），硬件加速一律优先；只有核显不可用
    或 ffmpeg 没编硬转时，才退回 CPU 软转，保证「能播的不会因为转码变不能播」。
    """
    now = time.time()
    if not force and _probe_cache["v"] and now - _probe_cache["ts"] < 60:
        return _probe_cache["v"]
    exe = _find_ffmpeg()
    vaapi = False
    qsv = False
    note = ""
    if exe:
        if not os.path.exists("/dev/dri/renderD128"):
            note = "无 /dev/dri/renderD128，走 CPU 软转"
        else:
            try:
                out = subprocess.run([exe, "-hide_banner", "-hwaccels"],
                                     capture_output=True, text=True, timeout=8,
                                     env=_ffmpeg_env())
                acc = (out.stdout or "").lower()
                vaapi = "vaapi" in acc
                qsv = "qsv" in acc
                if not vaapi and not qsv:
                    detail = (out.stderr or "").strip().splitlines()
                    tail = detail[-1].strip() if detail else ""
                    note = "ffmpeg 无 vaapi/qsv 硬件加速，走 CPU 软转"
                    if tail:
                        note += f"（{tail[:200]}）"
            except Exception as exc:  # noqa: BLE001
                note = f"硬件加速探测失败：{exc}"
    else:
        note = "找不到转码器（飞牛自带 mediasrv/ffmpeg 与系统 ffmpeg 都不可用）"
    encoder = ("h264_vaapi" if vaapi
               else ("h264_qsv" if qsv else ("libx264" if exe else "")))
    v = {"ffmpeg": exe, "vaapi": vaapi, "qsv": qsv, "ready": bool(exe),
         "encoder": encoder, "note": note, "ts": now}
    _probe_cache["v"] = v
    _probe_cache["ts"] = now
    return v


def _accel_of(probe_result: dict) -> str:
    """把 probe 结果归一到 _build_cmd 用的加速类型。"""
    if probe_result.get("vaapi"):
        return "vaapi"
    if probe_result.get("qsv"):
        return "qsv"
    return "soft"


def _accel_chain(probe_result: dict) -> list[str]:
    """运行期加速回退链：硬转优先，起不来就当场退下一档，最后才是 CPU。

    `probe()` 只证明这套 ffmpeg「编得动」（-hwaccels 里有 vaapi），证不了这台
    机器的核显真能起 h264_vaapi：驱动缺失、renderD128 权限、HEVC 10bit 硬解
    失败，都会让 ffmpeg 秒退。以前这种情况直接放弃转码、回退原始 HEVC，TV
    只会得到「无法播放」。现在按链重试，硬转秒退就换软转，宁可费 CPU 也要能播。
    """
    chain: list[str] = []
    if probe_result.get("vaapi"):
        chain.append("vaapi")
    if probe_result.get("qsv"):
        chain.append("qsv")
    chain.append("soft")
    # 刚被证明「跑不出整集」的那一档，10 分钟内不再优先试：否则每一集都先
    # 白跑一次坏档（起片后几秒就断），用户看到的就是「每集只播 2 秒」。
    now = time.time()
    bad = [a for a, ts in list(_accel_bad.items()) if now - ts < _ACCEL_BAD_TTL]
    if bad:
        rest = [a for a in chain if a not in bad]
        if rest:
            chain = rest
    return chain


def _tail(path: str, lines: int = 8) -> str:
    """读日志文件尾部几行，转码失败时用来定位原因。"""
    try:
        data = Path(path).read_bytes()
    except Exception:  # noqa: BLE001
        return ""
    txt = data.decode("utf-8", errors="ignore").strip()
    if not txt:
        return ""
    return "\n".join(txt.splitlines()[-lines:])


# 最近一次转码失败（会话被回收后仍可查），供管理台定位“为什么卡/没转”
_last_failure: dict = {"ts": 0.0, "key": "", "encoder": "", "err": ""}


def _record_failure(sess: dict) -> None:
    """记下这次失败。日志为空时也要留一条，否则管理台什么都不显示。"""
    err = _tail(sess.get("log") or "", 10)
    if not err:
        rc = _proc_returncode(sess)
        err = (f"{sess.get('accel') or sess.get('encoder') or '转码'} 起流失败"
               f"（退出码 {rc if rc is not None else '仍在运行'}，无 stderr 输出）")
    _last_failure.update({"ts": time.time(), "key": sess.get("key", ""),
                          "encoder": sess.get("encoder", ""), "err": err})


# 最近一次红果播放请求的观测：UA、识别出的端、token 档位、是否触发转码。
# TV 播放 m3u8 的请求 UA 可能不带 com.trim.tv，被误识别成 android，这里把
# 现场记下来，管理台直接看，不用再猜。
_last_media: dict = {"ts": 0.0, "ua": "", "kind": "", "quality": "",
                     "transcode": False, "why": "", "stage": ""}

# 「直连原始流」这条路的现场：转码面板原本看不到它。直连不走 /hgtrans 分片，
# 所以「命中/缺失」永远是 0，只有这份探测记录能回答「这台设备拿到的到底是
# 什么东西、内核状态码几多」。
_direct: dict = {"ts": 0.0, "n": 0, "status": 0, "ctype": "", "size": 0,
                 "note": "", "ua": "", "kind": ""}


def note_direct(status, ctype: str, size: int = 0, note: str = "",
                request=None) -> None:
    """记录一次直连源流探测（play/info、stream/list、play/play 与取流前都会调）。

    手机这类「不转码」的端不产生任何分片，面板上看起来像「没播」。把内核返回的
    状态码 / 类型 / 长度留下来，才能区分「我们没给字节」与「给了字节但它解不了」。
    """
    ua, kind = "", "?"
    if request is not None:
        try:
            import client as clientmod
            ua = str(request.headers.get("user-agent", "") or "")[:96]
            kind = clientmod.resolve(request).kind
        except Exception:  # noqa: BLE001
            ua, kind = "", "?"
    _direct.update({"ts": time.time(), "n": int(_direct.get("n") or 0) + 1,
                    "status": int(status or 0), "ctype": str(ctype or "")[:64],
                    "size": int(size or 0), "note": str(note or "")[:120],
                    "ua": ua, "kind": kind})


def direct_stats() -> dict:
    return dict(_direct)


# 源流编码探测：手机「黑屏 / 链接失效」其实分两种完全不同的病——
#   ① 拿不到字节（内核报错、类型不对、moov 在末尾）→ 服务端的锅；
#   ② 拿到了但解不了（HEVC Main10 这类 10bit 片源，不少手机硬解不了）→ 端的锅。
# 面板只有状态码和长度时，这两种病看起来一模一样。这里用 ffmpeg -i 只读流头，
# 把 codec / profile / pix_fmt 记下来，一眼分开。放后台线程跑，绝不拖慢起播。
_codec: dict = {"codec": "", "profile": "", "pix_fmt": "", "key": "", "ts": 0.0}
_codec_inflight: set[str] = set()


def _parse_codec_line(text: str) -> dict:
    """从 `ffmpeg -i` 的 stderr 里抠出视频编码信息。

    形如：`Stream #0:0: Video: hevc (Main 10) (hvc1 / 0x31637668), yuv420p10le(...), 1080x1920`
    编码后面可能跟 0~2 个括号组（profile、tag），再跟画质像素格式。
    """
    out = {"codec": "", "profile": "", "pix_fmt": ""}
    m = re.search(r"Video: (\w+)(?: \(([^)]+)\))?(?: \([^)]*\))?,\s*([A-Za-z0-9]+)",
                  text or "")
    if not m:
        return out
    out["codec"] = (m.group(1) or "").lower()
    out["profile"] = (m.group(2) or "").strip()
    out["pix_fmt"] = (m.group(3) or "").strip()
    return out


def _codec_probe(url: str, headers: dict | None, key: str) -> None:
    exe = _find_ffmpeg()
    if not exe:
        return
    cmd = [exe, "-hide_banner"]
    hdrs = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items() if v)
    if hdrs:
        cmd += ["-headers", hdrs]
    cmd += ["-i", url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15,
                           env=_ffmpeg_env())
        info = _parse_codec_line(r.stderr or "")
    except Exception:  # noqa: BLE001
        info = {}
    if info.get("codec"):
        _codec.update(dict(info, key=key, ts=time.time()))


def kick_codec_probe(key: str, url: str, headers: dict | None = None) -> None:
    """后台探一次源流编码（同一集 10 分钟内只探一次，不阻塞任何请求）。"""
    if key in _codec_inflight:
        return
    if _codec.get("key") == key and time.time() - float(_codec.get("ts") or 0) < 600:
        return
    _codec_inflight.add(key)

    def _run() -> None:
        try:
            _codec_probe(url, headers, key)
        finally:
            _codec_inflight.discard(key)

    threading.Thread(target=_run, daemon=True).start()


def codec_stats() -> dict:
    return dict(_codec)


def _client_ip(request) -> str:
    """发起请求的这台设备的地址（例外名单按它点名最稳）。"""
    try:
        host = (request.client.host if request.client else "") or ""
    except Exception:  # noqa: BLE001
        return ""
    # 走反代时真实地址在 X-Forwarded-For 首位
    try:
        fwd = str(request.headers.get("x-forwarded-for", "") or "")
        if fwd:
            first = fwd.split(",")[0].strip()
            if first:
                return first
    except Exception:  # noqa: BLE001
        pass
    return host


def note_media_request(request, relay, want: bool) -> None:
    """记录最近一次 /hgmedia 播放请求的端识别与转码判断。"""
    try:
        import client as clientmod
        ua = str(request.headers.get("user-agent", "") or "")[:96]
        kind = clientmod.resolve(request).kind
    except Exception:  # noqa: BLE001
        ua = ""
        kind = "?"
    _last_media.update({"ts": time.time(), "ua": ua, "kind": kind,
                        "ip": _client_ip(request),
                        "series_id": str(getattr(relay, "series_id", "") or ""),
                        "episode": str(getattr(relay, "episode", 0) or ""),
                        "quality": str(getattr(relay, "quality", "") or ""),
                        "transcode": bool(want), "why": "", "stage": "media"})


def note_payload(request, quality: str, wrapper: str, link: str,
                 transcode: bool = False) -> None:
    """记录「播放载荷已下发」。

    要回答的问题很具体：TV 收到载荷之后到底有没有回来取流？
      * 只有这一条、后面没有 stage=media 的记录 → 播放器自己把载荷拒了，
        根本没发请求（改服务端转码/分片都是白费）。
      * 紧跟着出现 stage=media → 说明它来取了，问题在取流这一环。
    """
    try:
        import client as clientmod
        ua = str(request.headers.get("user-agent", "") or "")[:96] if request else ""
        kind = (clientmod.resolve(request).kind if request else "?")
    except Exception:  # noqa: BLE001
        ua, kind = "", "?"
    tail = str(link or "")[-42:]
    _last_media.update({"ts": time.time(), "ua": ua, "kind": kind,
                        "ip": _client_ip(request) if request else "",
                        "quality": str(quality or ""), "transcode": bool(transcode),
                        "why": f"已下发 {str(wrapper or '?').upper()} 载荷，链接 …{tail}",
                        "stage": "payload"})


def note_media_result(why: str) -> None:
    """记录这次播放最终为什么这么下发（管理台一行看完，不用再猜）。"""
    _last_media["why"] = str(why or "")[:160]


def last_media() -> dict:
    """最近一次播放请求的现场（浅拷贝，供诊断面板/日志拼一句话用）。"""
    return dict(_last_media)


def ready_sid(relay) -> str:
    """已有可复用的转码会话就直接返回 sid，省掉起播前那次编码探测。

    播放器常会对同一集连发两个请求（先拿地址再按后缀重取），每次都探 1MB
    没必要；会话在手时直接复用，起播更快。
    """
    p = probe()
    if not p.get("ready"):
        return ""
    key = _session_key(relay, out_height())
    with _lock:
        s = _sessions.get(key)
        if s is not None and _reusable(s):
            s["last"] = time.time()
            return s["sid"]
    return ""


def last_failure_line() -> str:
    """最近一次转码失败的最后一句话，拼进播放请求的原因里用。"""
    err = str(_last_failure.get("err") or "").strip()
    if not err:
        return ""
    return err.splitlines()[-1][:120]


# ------------------------------------------------------------------ 会话
_SID_RE = re.compile(r"^[0-9a-f]{12}$")

# TV 端「编码优先」档：它不是分辨率，只是让内核按编码排序选流（详见
# hginject.Relay.params），取到的源和空档完全一样，都是内核的 best。
_PREFER_H264 = "h264"

# 加速档 -> 实际编码器名（管理台/测试据它看这一路到底用的哪个）
_ENCODER_OF = {"vaapi": "h264_vaapi", "qsv": "h264_qsv", "soft": "libx264"}


def _src_quality(relay) -> str:
    """该转发规格实际会向内核要哪条源，用来并入会话键。

    空档与 h264 档请求的是同一个源（内核 best），必须归一成同一个键：否则
    TV 与网页同开一集会各起一路转码，N150 上两路 VA-API 一起跑既抢核显又
    抢 CPU，后起的那一路极易首片超时（表现为 TV「播放错误」），先起的那路
    也跟着卡死。两路输出参数完全一致，共用一路就够了。
    """
    q = str(getattr(relay, "quality", "") or "").strip()
    if not q or q.lower() == _PREFER_H264:
        return ""
    return q


def _session_key(relay, height: int) -> str:
    """会话键：剧 + 集 + 高度 + 源档位。

    并入源档位是为了让「不同源」各起各的会话（例如 TV 单独降到 720P 源）；
    同一个源的 TV 与网页则共用一个键、共用一路转码，互不干扰也不重复烧算力。
    """
    sid = getattr(relay, "series_id", "")
    ep = getattr(relay, "episode", "")
    return f"{sid}:{ep}:{height}:{_src_quality(relay)}"


def _sid_dir(sid: str) -> Path | None:
    """sid -> 切片目录。sid 只认 12 位小写 hex，杜绝目录穿越。"""
    s = str(sid or "")
    if not _SID_RE.match(s):
        return None
    d = TRANS_DIR / s
    try:
        return d if d.is_dir() else None
    except OSError:  # noqa: BLE001
        return None


def _session_by_sid(sid: str) -> dict | None:
    for s in _sessions.values():
        if s.get("sid") == sid:
            return s
    return None


def note_expected(sid: str, seconds) -> float:
    """记下这一集的真实时长，给「算不算转完」用（提前补 ENDLIST = 秒切下一集）。"""
    secs = sane_duration(seconds)
    if secs <= 0:
        return 0.0
    with _lock:
        sess = _session_by_sid(sid)
        if sess is not None:
            sess["expect"] = secs
    return secs


def _proc_returncode(sess: dict) -> int | None:
    """None 表示还在跑；否则是退出码。测试里的假会话没有 proc。"""
    proc = sess.get("proc")
    if proc is None:
        return None
    try:
        return proc.poll()
    except Exception:  # noqa: BLE001
        return None


def _reusable(sess: dict) -> bool:
    """这个会话还能不能直接复用。

    - 进程还在跑：只要首片已就绪就复用。
    - 进程正常结束（退出码 0）：整集已经转完，清单就在盘上，同样复用——
      重建反而会换 sid，把手里拿着旧地址的客户端全部打断。
    - 异常退出（非 0）：判断不了转到哪了，重建。
    """
    if not sess.get("ready"):
        return False
    rc = _proc_returncode(sess)
    if rc is None:
        return True
    if rc != 0:
        if sess.get("accel"):
            _accel_bad[str(sess["accel"])] = time.time()
        return False
    try:
        # 退出码 0 也可能是「假完成」（只转出几秒）：这种输出不能复用，否则
        # 每一集都只能播开头那几秒，而且每次重播都复用同一份残缺清单。
        text = (Path(sess.get("dir") or "") / "index.m3u8").read_text(
            encoding="utf-8", errors="ignore")
        if not is_complete(rc, text, float(sess.get("expect") or 0.0)):
            _note_short_run(sess)
            return False
        return bool(text.strip())
    except OSError:  # noqa: BLE001
        return False


def _note_short_run(sess: dict) -> None:
    """把「假完成」记到失败记录里，管理台能直接看到，不用再猜。"""
    try:
        text = (Path(sess.get("dir") or "") / "index.m3u8").read_text(
            encoding="utf-8", errors="ignore")
        secs = playlist_duration(text)
    except Exception:  # noqa: BLE001
        secs = 0.0
    if sess.get("_short_noted"):
        return
    sess["_short_noted"] = True
    accel = str(sess.get("accel") or "")
    if accel:
        _accel_bad[accel] = time.time()
    _last_failure.update({
        "ts": time.time(), "key": sess.get("key", ""),
        "encoder": sess.get("encoder", ""),
        "err": (f"转码只出了 {secs:.0f} 秒就结束（不足 {_COMPLETE_MIN_SECONDS:.0f} 秒，"
                f"视为上游断流），已丢弃并重建")})


def _retire(sess: dict, purge: bool = False,
            grace: float = _KEEP_ACTIVE_SECONDS) -> None:
    """停掉会话并丢弃索引。

    purge=False（默认）：**保留切片目录**。会话被替换/淘汰时，可能已经有客户端
    手里拿着这个 sid 在取分片，立刻删目录就等于让它当场断流。目录进 _retired
    排队，过了 grace 秒由 _gc 清理。
    purge=True：半成品/启动失败，直接删干净。
    """
    proc = sess.get("proc")
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:  # noqa: BLE001
            pass
    # 按需定位起的那一路也要一起收掉，否则它会在目录删掉后继续往不存在的
    # 路径写分片，白占一份核显。
    sk = sess.get("seek_proc")
    if sk is not None:
        try:
            if sk.poll() is None:
                sk.kill()
        except Exception:  # noqa: BLE001
            pass
        sess["seek_proc"] = None
    sid = str(sess.get("sid") or "")
    if purge:
        _clear_dir(Path(sess.get("dir") or ""))
        _retired.pop(sid, None)
        return
    if sid:
        _retired[sid] = time.time() + grace


def _make_room_locked() -> None:
    """会话数到上限时腾位：只淘汰最近没被取过分片的，都在播就宁可超限。"""
    if len(_sessions) < _MAX_SESSIONS:
        return
    now = time.time()
    idle = [k for k, s in _sessions.items()
            if now - s.get("last", 0) >= _KEEP_ACTIVE_SECONDS]
    for k in sorted(idle, key=lambda x: _sessions[x].get("last", 0)):
        if len(_sessions) < _MAX_SESSIONS:
            break
        _retire(_sessions.pop(k))


def _clear_dir(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except Exception:  # noqa: BLE001
        pass


def _codec_args(accel: str, height: int, kbps: int) -> list[str]:
    """转码参数（输入之后、输出容器之前）。HLS 与整集 MP4 共用同一套。"""
    out = []
    if accel == "vaapi":
        # -profile:v main + 无 B 帧：最大兼容老 TV/盒子，避免 h264_vaapi 默认
        # 输出 High/B 帧结构被某些播放器拒播（表现为「播放错误」）。
        # 输入是 CPU 帧（见 _input_args），所以 scale 后必须显式 hwupload。
        out += ["-vf", f"scale=-2:{height},format=nv12,hwupload",
                "-c:v", "h264_vaapi", "-profile:v", "main", "-bf", "0"]
    elif accel == "qsv":
        out += ["-c:v", "h264_qsv", "-preset", "veryfast",
                "-vf", f"scale=-2:{height}"]
    else:
        out += ["-c:v", "libx264", "-preset", "veryfast", "-threads", "4",
                "-vf", f"scale=-2:{height}"]
    out += ["-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.4)}k",
            "-bufsize", f"{kbps * 2}k", "-g", "48",
            "-c:a", "aac", "-b:a", "96k", "-ac", "2"]
    return out


def _input_args(accel: str, url: str, headers: dict,
                seek: float = 0.0) -> list[str]:
    """输入参数。解码一律走 CPU：硬解输出的是 GPU 帧，而编码前我们做的是
    `scale + hwupload`（针对**内存帧**写的），两者混用会让 ffmpeg 当场报错
    退出 —— 这就是「转码触发了、切片却一个都不出」的典型现场。

    红果是 HEVC 1080p 短剧，N150 这类小主机软解没问题；把核显留给编码，
    稳定优先。
    """
    cmd = ["-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if accel == "vaapi":
        # hwupload 必须有一个已初始化的 VA-API 设备，否则报
        # 「A hardware device reference is required to upload frames to」。
        # 这一步是 1.4.98 之前一直缺的：解码帧在内存里，上传却不知道传到哪块卡。
        cmd += ["-vaapi_device", "/dev/dri/renderD128"]
    if headers:
        blob = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        cmd += ["-headers", blob]
    # 源是 HTTP 流：上游偶发断连时让 ffmpeg 自己重连续读，别整段失败重来。
    # 这三个是 HTTP 协议的私有选项，喂给本地文件/其它协议时 ffmpeg 会直接报
    # 「Option reconnect not found」并退出——转码一路都起不来。所以只在源是
    # http(s) 时才加，本地文件（离线预热、诊断用的样本）走原样。
    if str(url or "").lower().startswith(("http://", "https://")):
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
                "-reconnect_delay_max", "5"]
    if seek > 0:
        # 按需定位（续播/拖进度）：从这一片之前一点开始解，几秒就能出片，
        # 不用把前面几分钟再转一遍。放 -i 之前 = 输入快速 seek。
        cmd += ["-ss", f"{max(0.0, seek):.3f}", "-accurate_seek"]
    cmd += ["-i", url, "-map", "0:v:0", "-map", "0:a:0?"]
    return cmd


def _build_cmd(exe: str, accel: str, url: str, headers: dict,
               height: int, kbps: int, out_dir: Path,
               seek: float = 0.0, start_number: int = 0,
               pl_name: str = "index.m3u8") -> list[str]:
    """组装 ffmpeg 转码命令（HLS 直播式）。accel ∈ {"vaapi", "qsv", "soft"}。

    VA-API：HEVC 解码走核显、H.264 编码走核显，缩放（720p 很轻）放 CPU，
    用 `scale + nv12 + hwupload` 而非 scale_vaapi，避免对 scale_vaapi 负值
    语法的依赖，Intel 核显上兼容性最好。N150 四小核也能实时 720p。
    """
    return ([exe] + _input_args(accel, url, headers, seek)
            + _codec_args(accel, height, kbps)
            + ["-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
               "-hls_flags", "omit_endlist+independent_segments",
               "-start_number", str(int(start_number)),
               "-hls_segment_filename", str(out_dir / "seg%05d.ts"),
               str(out_dir / pl_name)])


def _build_mp4_cmd(exe: str, accel: str, url: str, headers: dict,
                   height: int, kbps: int, out_path: Path) -> list[str]:
    """整集 MP4：faststart（moov 前置），转完就能直接当普通 MP4 播。

    给「不认直播清单」的老播放器用：一次给一个完整、可拖动、有真实时长的
    文件，它就没有机会在中途判「播完了」。
    """
    return ([exe] + _input_args(accel, url, headers)
            + _codec_args(accel, height, kbps)
            + ["-movflags", "+faststart", "-f", "mp4", str(out_path)])


def _wait_ready(out_dir: Path, proc: subprocess.Popen,
                timeout: float = _READY_TIMEOUT) -> bool:
    pl = out_dir / "index.m3u8"
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None and not pl.exists():
            return False
        try:
            # 首片出来就回 m3u8，别等两片：TV 客户端等不了那么久（会超时报
            # 「播放错误」）。后续分片由 HLS EVENT 清单持续追加，播放器自会拉。
            if pl.read_text(encoding="utf-8", errors="ignore").count("#EXTINF") >= 1:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    return False


def _kill(sess: dict) -> None:
    proc = sess.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    _clear_dir(Path(sess.get("dir") or ""))


def _dir_size(path: str) -> int:
    total = 0
    try:
        for p in Path(path).rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return 0
    return total


def _gc() -> None:
    """先按空闲时间回收，再按总容量上限淘汰最久未用的会话。

    两条铁律：
    1. 正在播的会话（最近有分片/清单请求）绝不参与淘汰；
    2. 淘汰只是「摘掉索引」，目录按 grace 延后删除，已经在播的客户端还能
       把手里那个 sid 的分片取完。
    """
    now = time.time()
    dead = [k for k, s in _sessions.items() if now - s.get("last", 0) > _IDLE_SECONDS]
    for k in dead:
        # 空闲 3 分钟：客户端肯定走了，直接删盘
        _kill(_sessions.pop(k))

    # 到期回收退役目录（被替换/淘汰的会话留的那点缓冲）
    for sid, deadline in list(_retired.items()):
        if now < deadline:
            continue
        _retired.pop(sid, None)
        if _session_by_sid(sid) is None:      # 万一 sid 又被复用，别删活会话
            _clear_dir(TRANS_DIR / sid)

    # 整集 MP4 会话单独一套表：转完的文件要留着复用（再看同一集不用等），
    # 但不能无限堆——空闲超时就删，最多留 _MAX_SESSIONS 份。
    for k, s in list(_mp4_sessions.items()):
        if now - s.get("last", 0) > _IDLE_SECONDS:
            _mp4_sessions.pop(k, None)
            _clear_dir(Path(s.get("dir") or ""))
    if len(_mp4_sessions) > _MAX_SESSIONS:
        for k in sorted(_mp4_sessions,
                        key=lambda x: _mp4_sessions[x].get("last", 0)):
            if len(_mp4_sessions) <= _MAX_SESSIONS:
                break
            s = _mp4_sessions.pop(k)
            if now - s.get("last", 0) < _KEEP_ACTIVE_SECONDS:
                _mp4_sessions[k] = s      # 正在播：放回去，不删
                continue
            _clear_dir(Path(s.get("dir") or ""))

    limit = cache_limit_mb() * 1024 * 1024
    sizes = {k: _dir_size(s.get("dir") or "") for k, s in _sessions.items()}
    total = sum(sizes.values())
    if total <= limit:
        return
    # 超出上限：从最久未访问的开始淘汰，直到降到上限的 80%（留点余量，
    # 别每轮都触发）。在播的跳过——宁可短期超限，也不让谁断流。
    for k in sorted(_sessions, key=lambda x: _sessions[x].get("last", 0)):
        if total <= limit * 0.8:
            break
        s = _sessions[k]
        if now - s.get("last", 0) < _KEEP_ACTIVE_SECONDS:
            continue
        _retire(_sessions.pop(k))
        total -= sizes.get(k, 0)


def stop_all() -> None:
    with _lock:
        for k in list(_sessions):
            _kill(_sessions.pop(k))
        _retired.clear()
        _clear_dir(TRANS_DIR)


async def janitor(interval: float = 30.0) -> None:
    """后台回收空闲会话（lifespan 里起）。"""
    while True:
        try:
            await asyncio.sleep(interval)
            with _lock:
                _gc()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            pass


async def ensure_session(relay, url: str, headers: dict) -> str:
    """确保该集有转码会话，返回 sid；失败返回空串（调用方回退原始流）。

    按 key 加协程锁串行化「复用检查 → 建会话」：同一个源的 TV 与网页同开
    一集时，后到的等先到的建完直接复用同一个 sid，不会重复起 ffmpeg，也不会
    「后写覆盖先写」。旧会话被替换时只摘索引、缓删目录，手里拿着旧 sid 的
    客户端仍能把分片取完。
    """
    p = probe()
    if not p.get("ready"):
        return ""
    height = out_height()
    kbps = out_bitrate()
    key = _session_key(relay, height)

    # 每个 key 一把锁，长期运行会随看过的集数增长；攒到一定量就把空闲的收掉。
    if len(_build_locks) > 64:
        for k in [k for k, lk in _build_locks.items() if not lk.locked()]:
            _build_locks.pop(k, None)
    lock = _build_locks.setdefault(key, asyncio.Lock())
    async with lock:
        with _lock:
            _gc()
            s = _sessions.get(key)
            if s is not None:
                if _reusable(s):
                    s["last"] = time.time()
                    return s["sid"]
                # 不可复用（起不来/异常退出）：摘掉索引，目录留着等 _gc 收拾，
                # 万一还有客户端在按旧 sid 取分片，不至于当场 404。
                stale = _sessions.pop(key, None)
                if stale is not None:
                    _retire(stale)
            _make_room_locked()

        # 按加速链逐个试：硬转「秒退」（进程几秒内就非 0 退出）说明这套机器
        # 起不来硬编，立刻换下一档重试；若是慢（首片 16 秒没出来），换档也来
        # 不及了，直接按失败返回，免得播放器等两轮。
        for accel in _accel_chain(p):
            sess, fast_fail = await _start_once(key, accel, p, url, headers,
                                                height, kbps)
            if sess is not None:
                sid = sess["sid"]
                with _lock:
                    old = _sessions.get(key)
                    if old is not None and old.get("sid") != sid:
                        _retire(old)
                    _sessions[key] = sess
                return sid
            if not fast_fail:
                break
        return ""


async def _start_once(key: str, accel: str, p: dict, url: str, headers: dict,
                      height: int, kbps: int) -> tuple[dict | None, bool]:
    """起一路转码并等首片。返回 (会话, 是否属于「秒退」可重试的失败)。"""
    sid = uuid.uuid4().hex[:12]
    out_dir = TRANS_DIR / sid
    # 分片统计按「本次起播」重新计数：面板上要回答的是「这一次 TV 到底有没有
    # 来取分片」，累计值会被上一次成功播放的记录污染。
    _seg_stats.update({"ok": 0, "miss": 0, "bad": 0, "ts": time.time()})
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        return None, True

    cmd = _build_cmd(p["ffmpeg"], accel, url, headers, height, kbps, out_dir)
    log_path = out_dir / "ffmpeg.log"
    logf = None
    try:
        logf = open(log_path, "wb")
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                stderr=logf, env=_ffmpeg_env())
    except Exception:  # noqa: BLE001
        if logf is not None:
            try:
                logf.close()
            except Exception:  # noqa: BLE001
                pass
        _clear_dir(out_dir)
        return None, True

    sess = {"sid": sid, "key": key, "proc": proc, "dir": str(out_dir),
            "log": str(log_path), "encoder": _ENCODER_OF.get(accel, accel),
            "accel": accel, "started": time.time(), "last": time.time(),
            "ready": False,
            # 按需定位要用：知道源地址和当时的编码参数，才能从任意片号重起一路
            "exe": p["ffmpeg"], "url": url, "headers": dict(headers or {}),
            "height": height, "kbps": kbps}
    try:
        ok = await asyncio.to_thread(_wait_ready, out_dir, proc)
        if ok:
            try:
                logf.close()
            except Exception:  # noqa: BLE001
                pass
            sess["ready"] = True
            return sess, False
        elapsed = time.time() - sess["started"]
        fast_fail = proc.poll() is not None and elapsed < 8.0
        _record_failure(sess)
        try:
            logf.close()
        except Exception:  # noqa: BLE001
            pass
        _kill(sess)
        return None, fast_fail
    finally:
        try:
            logf.close()
        except Exception:  # noqa: BLE001
            pass


# 切片对外前缀。挂在 /v/api/v1/sys/ 下（和清单 hgmedia 同一个前缀）：飞牛网关
# 对 /v/api/v1/* 是必转的，而 /v/api/ext/* 属于扩展自定义前缀，个别版本/反代
# 配置下会被拦在外面 —— 分片被拦的表现就是「清单拿到了、一个分片都不请求」。
SEG_PREFIX = "/v/api/v1/sys/hgtrans"
# 旧地址仍然接受（已经发出去的清单还在用）
SEG_PREFIX_LEGACY = "/v/api/ext/hgtrans"


# ------------------------------------------------------- 整集 MP4（点播兜底）
# 有些老播放器不认直播 HLS 清单（EVENT / 无 ENDLIST）：播完手上那几片就认为
# 这一集结束了，表现为「秒切下一集」。这类端改成「整集先转完，再给一个完整
# MP4」—— 有真实时长、可拖动、看起来就是普通视频文件，它没机会判成播完。
_MP4_TIMEOUT = 100.0          # 等整集转完的上限（秒）
_MP4_MIN_SECONDS = 20.0       # 短于这个时长视为上游断流，不能用
_mp4_sessions: dict[str, dict] = {}


def _mp4_key(relay) -> str:
    return _session_key(relay, out_height()) + "|mp4"


def _mp4_file(sess: dict) -> Path:
    return Path(sess.get("dir") or "") / "out.mp4"


def _media_duration(path: Path) -> float:
    """本地文件时长（秒）。解析 `ffmpeg -i` 的 Duration 行，0 表示读不出。"""
    exe = _find_ffmpeg()
    if not exe:
        return 0.0
    try:
        r = subprocess.run([exe, "-hide_banner", "-i", str(path)],
                           capture_output=True, text=True, timeout=20,
                           env=_ffmpeg_env())
    except Exception:  # noqa: BLE001
        return 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def _mp4_ready(sess: dict) -> bool:
    """会话产出的 MP4 能不能直接用：进程正常退出、文件在、时长够一集。"""
    if sess.get("proc") is None or _proc_returncode(sess) != 0:
        return False
    f = _mp4_file(sess)
    if not f.exists() or f.stat().st_size < 65536:
        return False
    if sess.get("secs") is None:
        sess["secs"] = _media_duration(f)
    return float(sess.get("secs") or 0) >= _MP4_MIN_SECONDS


async def ensure_mp4(relay, url: str, headers: dict,
                     wait: float | None = None) -> tuple[str, str]:
    """确保这一集有「转完整的 H.264 MP4」，返回 (文件路径, 原因)。

    wait 是「这次调用愿意等多久」。整集转码往往要几十秒，而在 HTTP 请求里
    干等会把播放器耗到超时（它只会报「无法播放」）——所以请求路径上只等
    一个短窗口（见 app 的 `_HG_MP4_INLINE`），等不到就先给别的、让转码在
    后台继续跑；真正的等待留给了预热和下一次取流。wait=None 表示等到
    `_MP4_TIMEOUT`（后台预热用）。

    任何失败都返回空路径，调用方回退原来的 HLS/原始流——绝不因为这条路把
    能播的变成不能播。
    """
    p = probe()
    if not p.get("ready"):
        return "", f"转码器不可用（{p.get('note') or '未找到 ffmpeg'}）"
    key = _mp4_key(relay)
    height, kbps = out_height(), out_bitrate()
    sess = _mp4_sessions.get(key)

    if sess is not None and _mp4_ready(sess):
        sess["last"] = time.time()
        return str(_mp4_file(sess)), "整集 MP4 已就绪（复用缓存）"
    if sess is not None and sess.get("proc") is not None \
            and _proc_returncode(sess) is None:
        pass                    # 还在转：等它，别重复起一路抢核显
    else:
        sess = None

    if sess is None:
        sid = uuid.uuid4().hex[:12]
        out_dir = TRANS_DIR / f"mp4_{sid}"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            return "", f"整集 MP4 目录创建失败：{exc}"
        last_err = ""
        for accel in _accel_chain(p):
            cmd = _build_mp4_cmd(p["ffmpeg"], accel, url, headers, height,
                                 kbps, out_dir / "out.mp4")
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                        stderr=open(out_dir / "ffmpeg.log", "wb"),
                                        env=_ffmpeg_env())
            except Exception as exc:  # noqa: BLE001
                last_err = f"启动失败：{exc}"
                continue
            sess = {"sid": sid, "key": key, "proc": proc, "dir": str(out_dir),
                    "encoder": _ENCODER_OF.get(accel, accel), "accel": accel,
                    "started": time.time(), "last": time.time(),
                    "secs": None, "log": str(out_dir / "ffmpeg.log")}
            _mp4_sessions[key] = sess
            break
        if sess is None:
            _clear_dir(out_dir)
            return "", f"整集 MP4 起不来：{last_err or '未知原因'}"

    budget = _MP4_TIMEOUT if wait is None else max(0.0, float(wait))
    deadline = time.time() + budget
    while time.time() < deadline:
        if _proc_returncode(sess) is not None:
            break
        sess["last"] = time.time()
        await asyncio.sleep(0.3)
    rc = _proc_returncode(sess)
    if rc is None:
        # 还在转：会话留着继续跑，这次调用只回「还没好」，调用方先用别的顶住
        return "", f"整集还在转（这次只等 {budget:.0f} 秒）"
    if rc != 0:
        err = _tail(sess.get("log") or "", 1)
        _last_failure.update({"ts": time.time(), "key": key,
                              "encoder": sess.get("encoder", ""),
                              "err": f"整集 MP4 转码失败：{err or f'退出码 {rc}'}"})
        _mp4_sessions.pop(key, None)
        _clear_dir(Path(sess.get("dir") or ""))
        return "", "整集 MP4 转码失败"
    if not _mp4_ready(sess):
        secs = float(sess.get("secs") or 0)
        _last_failure.update({
            "ts": time.time(), "key": key, "encoder": sess.get("encoder", ""),
            "err": (f"整集 MP4 只有 {secs:.0f} 秒（不足 {_MP4_MIN_SECONDS:.0f} 秒，"
                    f"视为上游断流），已丢弃")})
        _mp4_sessions.pop(key, None)
        _clear_dir(Path(sess.get("dir") or ""))
        return "", f"整集 MP4 只转出 {secs:.0f} 秒，已丢弃"
    sess["last"] = time.time()
    return str(_mp4_file(sess)), "整集 MP4 转码完成"


# ---------------------------------------------------------------- 无损重封装
# 直连端（手机这类硬件能解 HEVC 的）拿的是内核原文件。原文件适合下载，未必
# 适合边下边播：moov 在 mdat 后面（没做 faststart）时，播放器必须先摸到文件
# 末尾才知道索引，很多 App 在这一步直接报「链接失效」，跟解码能力无关。
# 这里只做**无损重封装**：视频/音频码流原样拷贝，不重编码、不降分辨率，把
# moov 挪到前面。花的是磁盘 IO，不是核显；失败一律回退原始流。
_REMUX_DIR = TRANS_DIR / "remux"
_REMUX_MIN_BYTES = 65536
_REMUX_TTL = 3600.0
_remux: dict = {}          # key -> {"proc": Popen, "tmp": Path, "out": Path, "started": float, "log": str}


def remux_key(relay) -> str:
    return f"{getattr(relay, 'series_id', '')}_{getattr(relay, 'episode', 0)}"


def remux_path(relay) -> Path:
    return _REMUX_DIR / (remux_key(relay) + ".mp4")


def remux_ready(relay) -> Path | None:
    p = remux_path(relay)
    try:
        if p.exists() and p.stat().st_size >= _REMUX_MIN_BYTES:
            return p
    except OSError:
        return None
    return None


def _remux_prune() -> None:
    """旧文件过一小时就删：一集 40MB 上下，不清理迟早吃满盘。"""
    try:
        now = time.time()
        for f in _REMUX_DIR.glob("*.mp4"):
            try:
                if now - f.stat().st_mtime > _REMUX_TTL:
                    f.unlink()
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass


def _build_remux_cmd(exe: str, url: str, headers: dict, out_path: Path) -> list[str]:
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
            "-reconnect_delay_max", "5",
            "-i", url, "-map", "0:v:0", "-map", "0:a:0?",
            "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(out_path)]
    return cmd


async def ensure_faststart(relay, url: str, headers: dict,
                           wait: float = 20.0) -> tuple[str, str]:
    """把这一集无损重封装成 faststart MP4，返回 (路径, 原因)。

    只拷贝码流，不转码：画质与原文件完全一致，占用的是磁盘而不是核显。
    任何失败都返回空路径，调用方继续走原来的直连转发，绝不会更差。
    """
    p = remux_ready(relay)
    if p is not None:
        return str(p), "无损重封装已就绪（复用缓存）"
    pr = probe()
    if not pr.get("ready"):
        return "", "无损重封装不可用（未找到 ffmpeg）"
    key = remux_key(relay)
    try:
        _REMUX_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        return "", f"重封装目录创建失败：{exc}"
    sess = _remux.get(key)
    if sess is None or (sess["proc"].poll() is not None and not sess["out"].exists()):
        _remux_prune()
        tmp = _REMUX_DIR / (key + ".part.mp4")
        out = remux_path(relay)
        log = _REMUX_DIR / (key + ".log")
        try:
            proc = subprocess.Popen(
                _build_remux_cmd(pr["ffmpeg"], url, headers, tmp),
                stdout=subprocess.DEVNULL, stderr=open(log, "wb"),
                env=_ffmpeg_env())
        except Exception as exc:  # noqa: BLE001
            return "", f"重封装起不来：{exc}"
        sess = {"proc": proc, "tmp": tmp, "out": out, "log": str(log),
                "started": time.time()}
        _remux[key] = sess
    deadline = time.time() + max(0.0, float(wait))
    while time.time() < deadline:
        if sess["proc"].poll() is not None:
            break
        await asyncio.sleep(0.3)
    rc = sess["proc"].poll()
    if rc is None:
        return "", f"重封装还在跑（这次只等 {wait:.0f} 秒）"
    if rc != 0:
        err = _tail(sess["log"], 1)
        _last_failure.update({"ts": time.time(), "key": key, "encoder": "copy",
                              "err": f"无损重封装失败：{err or f'退出码 {rc}'}"})
        _remux.pop(key, None)
        try:
            sess["tmp"].unlink()
        except OSError:
            pass
        return "", "无损重封装失败"
    try:
        if sess["tmp"].stat().st_size < _REMUX_MIN_BYTES:
            raise OSError("产物过小")
        sess["tmp"].replace(sess["out"])
    except OSError as exc:
        _remux.pop(key, None)
        return "", f"重封装产物不可用：{exc}"
    _remux.pop(key, None)
    return str(sess["out"]), "无损重封装完成"


def remux_stats() -> dict:
    return {"files": len(list(_REMUX_DIR.glob("*.mp4"))) if _REMUX_DIR.exists() else 0,
            "running": len([s for s in _remux.values() if s["proc"].poll() is None])}


def mp4_file_of_path(path: str) -> str:
    """接管层路径 -> 已转好的 MP4 文件路径（没有就返回空串）。"""
    import hginject as _hgi          # 延迟导入：hginject 反过来依赖本模块
    relay = _hgi.parse_media_path(path)
    if relay is None:
        return ""
    sess = _mp4_sessions.get(_mp4_key(relay))
    if sess is None or not _mp4_ready(sess):
        return ""
    sess["last"] = time.time()
    return str(_mp4_file(sess))


def playlist_text(sid: str, base: str = "") -> str:
    """读转码清单并把切片地址改写成接管层路径。

    sid 直接映射到 TRANS_DIR/<sid>，不靠会话表反查：会话被淘汰/替换后，
    已经拿到旧清单的客户端仍然能继续播完，不必刷新重进。

    base 给了就拼成绝对地址（http://host:port）。分片地址以前是 `/v/api/ext/
    hgtrans/...` 这种根相对路径，播放器会拿它去拼**自己以为的**服务器 origin，
    跟它在用的那个 origin 一旦不一致（盒子走 IP:端口、App 内部还记着另一个
    地址），分片请求就发到别处去了 —— 表现正是「清单拿到了、一个分片都不
    请求」。绝对地址跟着这份清单所在 origin 走，不会跑偏。
    """
    with _lock:
        sess = _session_by_sid(sid)
        if sess is not None:
            sess["last"] = time.time()
    d = _sid_dir(sid)
    if d is None:
        return ""
    try:
        raw = (d / "index.m3u8").read_text(encoding="utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return ""
    b = str(base or "").rstrip("/")
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(f"{b}{SEG_PREFIX}/{sid}/{s}")
        else:
            out.append(line)
    # EVENT：这盘清单只会往后追加（hls_list_size=0、omit_endlist），明确告诉
    # 播放器「现在没到结尾，继续重拉」，别把只有一两个分片的清单当成残缺点播。
    if not any(l.strip() == "#EXT-X-PLAYLIST-TYPE:EVENT" for l in out):
        for i, line in enumerate(out):
            if line.strip().startswith("#EXTM3U"):
                out.insert(i + 1, "#EXT-X-PLAYLIST-TYPE:EVENT")
                break
    text = "\n".join(out) + "\n"
    # 只有「整集真的转完」才补 ENDLIST。以前只要进程退出码是 0 就补，哪怕只转
    # 出 2 秒（上游断流/只喂了一小段）—— 播放器看到 ENDLIST 就认定这是完整
    # 点播，播完那 2 秒直接自动跳下一集。现在时长不够就按「还在增长」处理。
    rc = _proc_returncode(sess) if sess is not None else None
    expect = float((sess or {}).get("expect") or 0.0)
    if is_complete(rc, text, expect) and "#EXT-X-ENDLIST" not in text:
        text += "#EXT-X-ENDLIST\n"
    return text


# 转码切片请求统计：命中/缺失。TV「播放错误」时用来看是分片 404（链路）
# 还是拿到流后解码失败（流兼容）。
_seg_stats: dict = {"ok": 0, "miss": 0, "bad": 0, "ts": 0.0, "last_ok": 0.0}

# 「整集转完」的下限：短剧一集通常 1~3 分钟，转出来不到 20 秒肯定是假完成
# （上游只喂了一小段、连接被掐断等）。这种输出既不能标 ENDLIST（播放器会当
# 成完整点播，播完这一小段就自动跳下一集），也不能拿去复用。
_COMPLETE_MIN_SECONDS = 20.0

# 「一集有多长」的判断只有一处实现：hongguo.sane_seconds（入口解析、播放器
# 载荷、转码清单共用）。这里直接复用，绝不再写第二套规则 —— 两套规则各算各
# 的，就是「播 2 秒跳集」和「转圈」两个 BUG 来回轮回的来源。
sane_duration = sane_seconds


def playlist_duration(text: str) -> float:
    """清单里所有 #EXTINF 的总时长（秒）。"""
    total = 0.0
    for m in re.finditer(r"#EXTINF:\s*([0-9.]+)", text or ""):
        try:
            total += float(m.group(1))
        except ValueError:
            continue
    return total


def is_complete(rc: int | None, text: str, expect: float = 0.0) -> bool:
    """这份清单算不算「整集转完了」：进程正常退出 且 时长够一集。

    expect（已知的整集时长）给了就更严：转出来的时长还差一截（上游中途断流、
    进程被杀）也不算完成 —— 提前补 ENDLIST 就是「播 2 秒自动跳下一集」。
    """
    if rc != 0:
        return False
    got = playlist_duration(text)
    need = _COMPLETE_MIN_SECONDS
    if expect > 0:
        need = max(need, expect * 0.9)
    return got >= need


def _seg_index(name: str) -> int | None:
    """seg00123.ts -> 123；不是合法片名返回 None。"""
    s = str(name or "")
    if not _SEG_RE.match(s):
        return None
    try:
        return int(s[3:8])
    except ValueError:
        return None


def _produced_index(sid: str) -> int:
    """这一集已经产出的最大片号（没有就 -1）。"""
    d = _sid_dir(sid)
    if d is None:
        return -1
    best = -1
    try:
        for f in d.glob("seg*.ts"):
            i = _seg_index(f.name)
            if i is not None and i > best:
                best = i
    except Exception:  # noqa: BLE001
        return best
    return best


def _needs_seek(sid: str, sess: dict, idx: int) -> bool:
    """这一片要不要「从它开始另起一路转码」。

    转码永远从第 0 秒开始。续播/点了历史里看过的集时，播放器会直接要中间
    某一处（甚至靠后半段）的片，靠等它慢慢追是追不上的（一集要等几分钟），
    等不到就只能补尾，观感就是「画面卡住 / 播不了」。这里判定为 seek：
    片号明显超前、片号本身落在合理时长内、会话知道源地址。
    """
    if idx < 0 or idx * _HLS_TIME > 7200:
        return False
    if not sess.get("url") or not sess.get("exe"):
        return False
    return idx > _produced_index(sid) + _SEEK_SLACK


def _seek_reuse(cur: int | None, alive: bool, idx: int) -> bool:
    """正在跑的那一路定位能不能直接服务这一片（比不要重起更精确的判据）。

    播放器是顺序取片的：定位到第 100 片之后，它接下来要 101、102……
    这属于「同一次定位」，必须沿用同一个进程；旧逻辑每次都从新区间重起。
    只有两种情况要重起：进程没了，或者请求跳得比 30 片（约 60 秒）还远。
    """
    if cur is None or not alive:
        return False
    if cur > idx:
        # 已经在更后面转，这一片由从头那一路负责；不额外起进程。
        return True
    return idx <= cur + _SEEK_REUSE_AHEAD


async def _spawn_seek(sess: dict, idx: int) -> bool:
    """从第 idx 片开始另起一路转码，写到同一个目录（片号接着排）。

    都在同一个 sid 目录下，播放器拿到的地址不变；正常那一路（从头转的）
    不动，别的端还在用。同一时刻只留一路定位进程，片号被拉得更远时就重起。
    """
    if not sess.get("url") or not sess.get("exe"):
        return False
    with _lock:
        prev = sess.get("seek_proc")
        cur = sess.get("seek_index")
        if _seek_reuse(cur, prev is not None and prev.poll() is None, idx):
            return True
        sess["seek_index"] = idx
    if prev is not None and prev.poll() is None:
        try:
            prev.kill()
        except Exception:  # noqa: BLE001
            pass

    out_dir = Path(sess.get("dir") or "")
    exe = str(sess.get("exe") or "")
    accel = str(sess.get("accel") or "soft")
    try:
        cmd = _build_cmd(exe, accel, str(sess["url"]), sess.get("headers") or {},
                         int(sess.get("height") or 720), int(sess.get("kbps") or 1800),
                         out_dir, seek=idx * _HLS_TIME, start_number=idx,
                         pl_name="seek.m3u8")
        logf = open(out_dir / "seek.log", "wb")
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=logf,
                                env=_ffmpeg_env())
        logf.close()
    except Exception:  # noqa: BLE001
        return False
    with _lock:
        sess["seek_proc"] = proc
    return True


def segment_path(sid: str, name: str) -> Path | None:
    """定位切片文件（只允许 segNNNNN.ts，杜绝目录穿越）。

    同样按 sid 直连目录：会话表里没有也能取，退役宽限期内的分片照常命中。
    """
    _seg_stats["ts"] = time.time()
    if not _SEG_RE.match(name or ""):
        _seg_stats["bad"] += 1
        return None
    d = _sid_dir(sid)
    if d is None:
        _seg_stats["miss"] += 1
        return None
    with _lock:
        sess = _session_by_sid(sid)
        if sess is not None:
            sess["last"] = time.time()
    path = d / name
    if path.exists():
        _seg_stats["ok"] += 1
        _seg_stats["last_ok"] = time.time()
        return path
    _seg_stats["miss"] += 1
    return None


def seg_count(sid: str) -> int:
    """该会话已经产出多少个切片。用来交叉验证「声明的总时长」是否可信。"""
    d = _sid_dir(sid)
    if d is None:
        return 0
    try:
        return sum(1 for _ in d.glob("seg*.ts"))
    except Exception:  # noqa: BLE001
        return 0


def playlist_text_vod(sid: str, base: str, total: float,
                      seg: float = _HLS_TIME,
                      produced: int | None = None) -> str:
    """给「已知整集时长」的一集生成**一次性声明整集**的 VOD 清单。

    这是「秒切下一集」的正解：EVENT 清单里播放器只看到已经产出的那几片，
    读完就当这集结束；VOD 清单开头就把总片数列全，播放器按顺序一路取到
    片尾，中途缺片只会缓冲（分片接口会等转码追上），不会跳集。

    两道自检，任何一道不过都返回空串（让调用方走「时长未知」分支）：
      * 时长本身要合理（sane_duration：单位不明的一律当未知）；
      * 已产出的片数不能超过声明的片数 —— 超了就说明时长被低估了，照它生成
        的清单必然提前收尾（就是「播 2 秒跳下一集」）。
    """
    total = sane_duration(total)
    if total <= 0:
        return ""
    # 片数向上取整，最后一片用「余数」的时长：向下取整会把尾巴（最多一整片）
    # 直接丢掉，观感就是「这一集少了几秒、剧情断在半句」。
    # 多出来的那一小片万一还不存在，分片接口会用最后一片已有内容顶住
    # （wait_segment 的补尾），不会 404 → 不会「播放出错」。
    n = max(1, int(math.ceil(total / seg)))
    if produced is None:
        produced = seg_count(sid)
    if produced > n:
        return ""
    b = str(base or "").rstrip("/")
    out = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
           f"#EXT-X-TARGETDURATION:{int(math.ceil(seg))}",
           "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-INDEPENDENT-SEGMENTS"]
    for i in range(n):
        dur = seg if i < n - 1 else max(0.001, total - seg * (n - 1))
        out.append(f"#EXTINF:{dur:.3f},")
        out.append(f"{b}{SEG_PREFIX}/{sid}/seg{i:05d}.ts")
    out.append("#EXT-X-ENDLIST")
    return "\n".join(out) + "\n"


async def wait_segment(sid: str, name: str,
                       timeout: float = _SEG_WAIT) -> Path | None:
    """取分片；还没转出来就等它出现（最多 timeout 秒）。

    VOD 清单会一口气列出整集所有分片，播放器取到还没产出的那一片时，这里
    顶住等转码追上，而不是立刻 404 —— 404 会让播放器直接「播放出错」。

    要的片号远超前（续播、拖进度、点历史里看过的集）时，光等是等不到的：
    转码是从第 0 秒开始转的。这时从这一片另起一路（-ss + start_number），
    几秒就能出片，地址不变。
    """
    deadline = time.time() + max(0.0, float(timeout))
    idx = _seg_index(name)
    seeking = False
    seek_proc = None
    while True:
        path = segment_path(sid, name)
        if path is not None:
            return path
        with _lock:
            sess = _session_by_sid(sid)
            alive = (sess is not None and sess.get("proc") is not None
                     and _proc_returncode(sess) is None)
        if not seeking and idx is not None and sess is not None:
            if _needs_seek(sid, sess, idx):
                seeking = True
                if await _spawn_seek(sess, idx):
                    with _lock:
                        seek_proc = sess.get("seek_proc")
                    # 定位那一路要解码+出首片，给它单独一份等待预算
                    deadline = max(deadline, time.time() + _SEEK_WAIT)
        if not alive or time.time() >= deadline:
            seek_alive = (seek_proc is not None and seek_proc.poll() is None)
            if not seek_alive or time.time() >= deadline:
                break
        await asyncio.sleep(0.25)
    # 等不到了（转码已结束或这一片根本不存在）：用**最后一片已有内容**顶住。
    # 一集播到片尾时播放器还会按清单取最后几片，404 就是「播放出错」；重复
    # 最后一片的画面它照样能收尾，观感上只是定格一下。
    last = _last_segment(sid)
    if last is not None:
        _seg_stats["fallback"] = _seg_stats.get("fallback", 0) + 1
        _last_media.update({"tail": str(last.name)})
        return last
    return None


def _last_segment(sid: str) -> Path | None:
    d = _sid_dir(sid)
    if d is None:
        return None
    try:
        segs = sorted(d.glob("seg*.ts"))
    except OSError:  # noqa: BLE001
        return None
    return segs[-1] if segs else None


_src_dur: dict[str, tuple[float, float]] = {}
_SRC_DUR_TTL = 1800.0
_src_pending: set[str] = set()


async def source_duration(url: str, headers: dict | None = None,
                         timeout: float = 8.0) -> float:
    """问一次源流：「这一集到底多长」。读不出返回 0。

    为什么要问源、不信元数据：VOD 清单要按真实片数写死，元数据里的 duration
    单位或口径一旦不对（少写、写成分钟、干脆是 0），清单就会只列一两片 ——
    播放器播完那两秒自然就跳下一集。源自己报的时长最可靠（内核 /stream 给的
    是解密后的本地 MP4，带 Range，容器头里的 Duration 就是真值）。
    """
    key = str(url or "")
    if not key:
        return 0.0
    now = time.time()
    hit = _src_dur.get(key)
    if hit and now - hit[0] < _SRC_DUR_TTL:
        return hit[1]
    exe = _find_ffmpeg()
    if not exe:
        return 0.0
    if key in _src_pending:      # 已经有一路在探这一集，别重复拉流
        for _ in range(int(max(1.0, timeout) * 10)):
            await asyncio.sleep(0.1)
            hit = _src_dur.get(key)
            if hit and time.time() - hit[0] < _SRC_DUR_TTL:
                return hit[1]
            if key not in _src_pending:
                break
        return 0.0
    _src_pending.add(key)
    cmd = [exe, "-hide_banner", "-nostdin"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += ["-i", key]
    try:
        r = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True,
            timeout=max(1.0, float(timeout)), env=_ffmpeg_env())
        text = (r.stderr or "") + (r.stdout or "")
    except Exception:  # noqa: BLE001
        return 0.0
    finally:
        _src_pending.discard(key)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        return 0.0      # 直播流会写 Duration: N/A
    secs = sane_duration(int(m.group(1)) * 3600 + int(m.group(2)) * 60
                         + float(m.group(3)))
    if secs <= 0:       # 量级离谱（多半是分钟/毫秒写混了）：宁可当未知
        return 0.0
    _src_dur[key] = (now, secs)
    return secs


async def diagnose(relay, url: str, headers: dict,
                   seconds: float = 20.0) -> dict:
    """真跑一遍转码，把「到底卡在哪」用事实回答出来。

    面板上的状态只能说明「触发没触发」，说不清「为什么只出 2 秒」。这里直接
    起一路转码跑 seconds 秒，然后回报：用了哪一档、出了几片、总共多少秒、退出
    码、ffmpeg 报的最后几行。不用再猜是清单形态、等待时长还是转码本身。
    """
    p = probe()
    out: dict = {"probe": {k: p.get(k) for k in
                           ("ready", "vaapi", "qsv", "encoder", "note")},
                 "accel": "", "segments": 0, "seconds": 0.0, "rc": None,
                 "log": "", "cmd": ""}
    if not p.get("ready"):
        out["log"] = "转码器不可用：" + str(p.get("note") or "")
        return out
    accel = (_accel_chain(p) or ["soft"])[0]
    out["accel"] = accel
    sid = uuid.uuid4().hex[:12]
    out_dir = TRANS_DIR / f"diag_{sid}"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        out["log"] = f"目录创建失败：{exc}"
        return out
    cmd = _build_cmd(p["ffmpeg"], accel, url, headers, out_height(),
                     out_bitrate(), out_dir)
    out["cmd"] = " ".join(cmd[:6]) + " … " + " ".join(cmd[-4:])
    log_path = out_dir / "ffmpeg.log"
    try:
        logf = open(log_path, "wb")
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=logf,
                                env=_ffmpeg_env())
    except Exception as exc:  # noqa: BLE001
        out["log"] = f"启动失败：{exc}"
        return out
    deadline = time.time() + max(3.0, float(seconds))
    try:
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.4)
    finally:
        rc = proc.poll()
        if rc is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, 5)
            except Exception:  # noqa: BLE001
                pass
            rc = -1
        try:
            logf.close()
        except Exception:  # noqa: BLE001
            pass
    segs = sorted(out_dir.glob("seg*.ts"))
    total = 0.0
    index = out_dir / "index.m3u8"
    if index.exists():
        try:
            total = playlist_duration(index.read_text(encoding="utf-8",
                                                      errors="ignore"))
        except Exception:  # noqa: BLE001
            total = 0.0
    out.update({"segments": len(segs), "seconds": round(total, 1), "rc": rc,
                "log": _tail(str(log_path), 6)})
    _clear_dir(out_dir)
    return out


def stats() -> dict:
    p = probe()
    with _lock:
        active = [{"sid": s["sid"], "key": s["key"], "ready": s.get("ready"),
                   "encoder": s.get("encoder", ""),
                   "expect": round(float(s.get("expect") or 0), 1),
                   "idle": round(time.time() - s.get("last", 0), 1),
                   "err": _tail(s.get("log") or "", 4)}
                  for s in _sessions.values()]
    with _lock:
        used = sum(_dir_size(s.get("dir") or "") for s in _sessions.values())
    with _lock:
        mp4s = [{"sid": s.get("sid"), "idle": round(time.time() - s.get("last", 0), 1),
                 "done": _mp4_ready(s),
                 "running": (s.get("proc") is not None
                             and _proc_returncode(s) is None),
                 "secs": round(float(s.get("secs") or 0), 1)}
                for s in _mp4_sessions.values()]
    delivery = str(_cfg().get("hongguo_tv_delivery") or "auto")
    return {"enabled": enabled_total(), "groups": sorted(target_groups()),
            "height": out_height(), "bitrate": out_bitrate(),
            "cache_limit_mb": cache_limit_mb(),
            "delivery": delivery if delivery in ("auto", "hls", "mp4") else "auto",
            "mp4_sessions": mp4s,
            "auto_direct": bool(_cfg().get("hongguo_transcode_auto", True)),
            "cache_used_mb": round(used / 1048576.0, 1),
            "probe": {"ready": p.get("ready"), "vaapi": p.get("vaapi"),
                      "qsv": p.get("qsv"), "encoder": p.get("encoder"),
                      "note": p.get("note"), "ffmpeg": p.get("ffmpeg")},
            "last_failure": dict(_last_failure),
            "last_media": dict(_last_media),
            "direct": direct_stats(),
            "codec": codec_stats(),
            "seg_stats": dict(_seg_stats),
            # 有会话在跑、也已经在出分片，但好一阵没有新的分片请求了 —— 播放器
            # 拿了前几片就停手，多半是它不重载直播清单。这条是行为改变前的证据。
            "stalled": bool(active and _seg_stats["ok"] >= 2
                            and _seg_stats.get("last_ok")
                            and time.time() - _seg_stats["last_ok"] > 12),
            "active": len(active), "sessions": active}
