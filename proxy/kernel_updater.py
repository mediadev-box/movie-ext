#!/usr/bin/env python3
"""红果短剧内核独立更新器（上游 sunnysky123/hongguo-web）。

与扩展本体自更新（updater.py）**完全独立**：
  * 更新源固定为上游 hongguo-web 的 GitHub Release，按 Linux-x64 资产选包；
  * 只替换 kernel/hongguo 代码层，不触碰扩展 VERSION、不动扩展代码；
  * 安装走 systemd-run 瞬态单元：停服 → 备份旧内核 → 解包校验 →
    覆盖代码层（保护 server/config/config.json、download 等运行数据，
    并剥离包内 node/，运行时统一走应用中心 nodejs） → 起服 →
    /health 探活 → 任一环节失败自动回滚旧内核并重新起服。

与扩展更新器共用：版本比较（updater.is_newer / _version_key）与代理通道
选路（updater._proxy_candidates，update_proxy → subscription_proxy → 直连）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx

import updater

REPO_SLUG = "sunnysky123/hongguo-web"
API_BASE = f"https://api.github.com/repos/{REPO_SLUG}/releases"
HTML_URL = f"https://github.com/{REPO_SLUG}/releases"
SERVICE = "movie-ext.service"
CHECK_TTL = 30 * 60
DOWNLOAD_TIMEOUT = 300
WORK = Path("/tmp/fnmedia-hg-kernel-update")
STATE_FILE = WORK / "state.json"
RESULT_FILE = WORK / "apply-result"

_LOCK = threading.RLock()
_STATE: dict = {
    "last_check": 0.0,
    "last_error": "",
    "info": None,
    "status": "idle",
    "progress": "",
    "updated_version": "",
    "finished_at": 0.0,
}


# ------------------------------------------------------------------ 本地状态

def _root() -> Path:
    """当前运行的应用根目录（repo/），与扩展更新器保持一致。"""
    return updater._live_root()


def kernel_dir() -> Path:
    """内核代码层目录，与 hongguo.kernel_paths 保持一致（支持自定义目录）。"""
    try:
        import hongguo
        p = hongguo.kernel_paths()
        if p.get("kernel_dir"):
            return Path(str(p["kernel_dir"]))
    except Exception:  # noqa: BLE001
        pass
    return _root() / "kernel" / "hongguo"


def _pkg_version(pkg_json: Path) -> str:
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        return str(data.get("version") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def current_version() -> str:
    """当前内核版本：读 kernel/hongguo/package.json 的 version。"""
    return _pkg_version(kernel_dir() / "package.json") or "0.0.0"


def _backup_dir() -> Path:
    """内核备份目录：优先落应用数据盘 @appdata（升级覆盖不含），回退 repo/backup。"""
    for base in sorted(Path("/").glob("vol*")):
        data = base / "@appdata" / "movie-ext"
        if data.is_dir():
            d = data / "backup"
            try:
                d.mkdir(parents=True, exist_ok=True)
            except Exception:  # noqa: BLE001
                return d
            return d
    d = _root() / "backup"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return d


def _runtime() -> dict:
    """内核 Node 运行时信息（仅展示用，不参与更新逻辑）。"""
    try:
        import hongguo
        p = hongguo.kernel_paths()
        return {"node_bin": p.get("node_bin") or "",
                "node_source": p.get("node_source") or ""}
    except Exception:  # noqa: BLE001
        return {"node_bin": "", "node_source": ""}


def _persist() -> None:
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            data = dict(_STATE)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception:  # noqa: BLE001
        pass


def _apply_result_text() -> str:
    try:
        return RESULT_FILE.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        return ""


def _restore() -> None:
    """服务重启后从 state.json 恢复进度；下载中丢失视为失败。"""
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        with _LOCK:
            _STATE.update({k: data.get(k, _STATE[k]) for k in _STATE})
            if _STATE["status"] == "downloading":
                _STATE.update(status="error", progress="下载中断，请重试",
                              last_error="下载中断")
    except Exception:  # noqa: BLE001
        pass


_restore()


# ------------------------------------------------------------------ 上游查询

def _fetch_release_sync() -> dict | None:
    """拉取上游 Release 列表，取非草稿中版本号最高的正式版。"""
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "movie-ext-hongguo-kernel"}
    last_err = ""
    for proxy in updater._proxy_candidates():
        try:
            kwargs = dict(timeout=httpx.Timeout(20, connect=12),
                          follow_redirects=True, trust_env=False,
                          headers=headers)
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as client:
                r = client.get(f"{API_BASE}?per_page=20")
                if r.status_code != 200:
                    raise RuntimeError(f"GitHub 返回 {r.status_code}")
                releases = r.json()
            if not isinstance(releases, list):
                raise RuntimeError("Release 列表格式异常")
            cands = [x for x in releases
                     if isinstance(x, dict) and not x.get("draft")]
            stable = [x for x in cands if not x.get("prerelease")]
            cands = stable or cands
            if not cands:
                raise RuntimeError("上游仓库暂无可用 Release")
            cands.sort(key=lambda x: updater._version_key(x.get("tag_name", "")),
                       reverse=True)
            return cands[0]
        except Exception as exc:  # noqa: BLE001
            last_err = (f"{'代理' if proxy else '直连'}："
                        f"{type(exc).__name__} {str(exc)[:80]}")
    raise RuntimeError("检查内核更新的所有网络通道均失败：" + last_err)


def _pick_asset(assets: list) -> dict | None:
    """选 Linux-x64 内核包：优先不带内置 Node 的纯代码包，其次内置 Node 包。

    上游每个 release 同时发布 `-Linux-x64.zip`（纯代码，依赖外部 Node）与
    `-Linux-x64-node24.zip`（内置 Node24）。本扩展运行时统一走应用中心
    nodejs_v24，故优先取纯代码包，避免引入高版本 Node 语法/依赖。
    """
    zips = [a for a in (assets or [])
            if isinstance(a, dict)
            and str(a.get("name") or "").lower().endswith(".zip")]
    linux_x64 = [a for a in zips
                 if re.search(r"(?i)linux[-_]?x64", str(a.get("name")))]
    lean = [a for a in linux_x64 if "node" not in str(a.get("name")).lower()]
    if lean:
        return lean[0]
    if linux_x64:
        return linux_x64[0]
    for a in zips:
        if re.search(r"(?i)x64|amd64", str(a.get("name"))):
            return a
    return None


def _normalize(release: dict) -> dict:
    tag = (release.get("tag_name") or "").lstrip("v")
    assets = release.get("assets") or []
    pkg = _pick_asset(assets)
    sum_url = ""
    if pkg:
        want = str(pkg.get("name") or "") + ".sha256"
        for a in assets:
            if a.get("name") == want:
                sum_url = a.get("browser_download_url") or ""
                break
    return {
        "repo": REPO_SLUG,
        "html_url": release.get("html_url") or HTML_URL,
        "version": tag,
        "name": release.get("name") or tag,
        "notes": (release.get("body") or "").strip(),
        "published_at": release.get("published_at") or "",
        "asset": (pkg.get("browser_download_url") if pkg else ""),
        "asset_name": (pkg.get("name") if pkg else ""),
        "asset_size": (pkg.get("size") if pkg else 0),
        "sum_url": sum_url,
        "has_package": bool(pkg),
    }


# ------------------------------------------------------------------ 状态视图

def _snapshot() -> dict:
    info = dict(_STATE["info"]) if _STATE["info"] else None
    cur = current_version()
    if info:
        # update_available 只是检查时刻的结论。内核可能已被更新、回滚或手动替换，
        # 这里按实时版本重算，避免「当前版本已是 X 却仍提示发现新版本 X」。
        info["current_version"] = cur
        info["update_available"] = updater.is_newer(
            info.get("version") or "", cur)
    runtime = _runtime()
    return {
        "code": 0,
        "repo": REPO_SLUG,
        "html_url": HTML_URL,
        "current_version": cur,
        "kernel_dir": str(kernel_dir()),
        "node_bin": runtime["node_bin"],
        "node_source": runtime["node_source"],
        "status": _STATE["status"],
        "progress": _STATE["progress"],
        "last_check": _STATE["last_check"],
        "last_error": _STATE["last_error"],
        "update": info,
        "updated_version": _STATE["updated_version"],
        "finished_at": _STATE["finished_at"],
    }


def _view() -> dict:
    with _LOCK:
        changed = False
        # 检查快照是针对某个内核版本得出的；内核若已被更新/回滚/替换，
        # 旧结论立即作废，避免徽标长期显示陈旧的「发现新版本」。
        cur = current_version()
        info = _STATE.get("info")
        if info and info.get("current_version") != cur:
            _STATE.update(info=None, last_check=0.0)
            changed = True
        # 安装结果必须以独立脚本写出的 apply-result 为准，绝不提前报成功。
        result = _apply_result_text()
        if _STATE["status"] in ("installing", "done"):
            if result.startswith("OK "):
                ver = result[3:].strip()
                if _STATE["status"] != "done" or (
                        ver and _STATE.get("updated_version") != ver):
                    _STATE.update(status="done",
                                  progress="内核更新完成，服务已重启并探活通过",
                                  updated_version=ver
                                  or _STATE.get("updated_version", ""),
                                  finished_at=time.time(), last_error="",
                                  info=None)
                    changed = True
            elif result.startswith("FAIL"):
                err = result[4:].strip() or "内核更新脚本执行失败"
                if _STATE["status"] != "error" or _STATE.get("last_error") != err:
                    _STATE.update(status="error",
                                  progress=f"内核更新失败：{err}",
                                  last_error=err, finished_at=time.time())
                    changed = True
        if changed:
            _persist()
        return _snapshot()


def check_sync(force: bool = False) -> dict:
    now = time.time()
    with _LOCK:
        if (not force and _STATE["info"]
                and now - _STATE["last_check"] < CHECK_TTL):
            return _snapshot()
        if _STATE["status"] in ("checking", "downloading", "installing"):
            return _snapshot()
        _STATE.update(status="checking", progress="正在检查上游内核更新…")

    try:
        release = _fetch_release_sync()
        if not release:
            raise RuntimeError("未获取到有效 Release")
        info = _normalize(release)
        cur = current_version()
        info["current_version"] = cur
        info["update_available"] = updater.is_newer(info["version"], cur)
        with _LOCK:
            _STATE.update(info=info, last_check=now, last_error="",
                          status="idle", progress="")
        _persist()
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            _STATE.update(last_check=now, last_error=str(exc),
                          status="error", progress="检查内核更新失败")
        _persist()
    return _view()


async def check(force: bool = False) -> dict:
    return await asyncio.to_thread(check_sync, force)


def status() -> dict:
    return _view()


# ------------------------------------------------------------------ 下载 / 安装

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, total_hint: int = 0) -> None:
    """多通道流式下载到 dest（更新代理 → 订阅代理 → 直连）。"""
    last_err = ""
    for proxy in updater._proxy_candidates():
        tag = "代理" if proxy else "直连"
        try:
            kwargs = dict(timeout=httpx.Timeout(DOWNLOAD_TIMEOUT, connect=15),
                          follow_redirects=True, trust_env=False,
                          headers={"User-Agent": "movie-ext-hongguo-kernel"})
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as cli:
                with cli.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"HTTP {resp.status_code}")
                    total = int(resp.headers.get("content-length")
                                or total_hint or 0)
                    got = 0
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    with tmp.open("wb") as f:
                        for chunk in resp.iter_bytes(1 << 20):
                            f.write(chunk)
                            got += len(chunk)
                            if total:
                                pct = got * 100 // total
                                with _LOCK:
                                    _STATE["progress"] = \
                                        f"下载内核包 {pct}%（{tag}）"
                    if total and got != total:
                        raise RuntimeError(f"下载不完整 {got}/{total}")
                    tmp.replace(dest)
            return
        except Exception as exc:  # noqa: BLE001
            last_err = f"{tag}：{type(exc).__name__} {str(exc)[:80]}"
            try:
                dest.with_suffix(dest.suffix + ".part").unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    raise RuntimeError("所有下载通道均失败：" + last_err)


def _get_text(url: str) -> str:
    last_err = ""
    for proxy in updater._proxy_candidates():
        try:
            kwargs = dict(timeout=httpx.Timeout(30, connect=12),
                          follow_redirects=True, trust_env=False,
                          headers={"User-Agent": "movie-ext-hongguo-kernel"})
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as cli:
                r = cli.get(url)
                r.raise_for_status()
                return r.text
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
    raise RuntimeError("下载校验文件失败：" + last_err)


def _write_apply_script(pkg: Path, target: str) -> Path:
    """生成内核热替换脚本，由 systemd-run 瞬态单元以 root 独立执行。"""
    root = _root()
    kdir = kernel_dir()
    work = WORK
    script = work / "apply-kernel.sh"
    marker = RESULT_FILE
    extract = work / ("extract-" + target.replace(".", "_"))
    backup = _backup_dir() / (
        "kernel-hongguo-" + time.strftime("%Y%m%d-%H%M%S") + ".tar.gz")
    body = f"""#!/usr/bin/env bash
# 红果内核（hongguo-web）独立热替换：只动 kernel/hongguo，不碰扩展本体与 VERSION。
set -uo pipefail
mkdir -p {str(work)!r}
exec >>{str(work / "apply.log")!r} 2>&1
echo "[hgk] start $(date -Is) target={target}"
PKG={str(pkg)!r}
EXTRACT={str(extract)!r}
ROOT={str(root)!r}
KDIR={str(kdir)!r}
MARK={str(marker)!r}
BK={str(backup)!r}
PY="$ROOT/.venv/bin/python"
log() {{ echo "[hgk] $*"; }}
pyq() {{ "$PY" -c "$1" "$2" 2>/dev/null || true; }}
probe() {{
  "$PY" -c 'import sys,urllib.request;urllib.request.urlopen(sys.argv[1],timeout=2).read(200)' \\
    "http://127.0.0.1:$1/health" >/dev/null 2>&1
}}
cfg() {{
  "$PY" -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    d = {{}}
v = d.get(sys.argv[2], sys.argv[3])
print(v)' "$ROOT/state/config.json" "$1" "$2" 2>/dev/null || echo "$2"
}}
rollback() {{
  log "回滚旧内核"
  if [ -f "$BK" ]; then
    rm -rf "$KDIR"; mkdir -p "$KDIR"
    tar xzf "$BK" -C "$KDIR" || log "回滚解包失败"
  else
    log "无可用备份，保留当前目录"
  fi
  systemctl start {SERVICE} >/dev/null 2>&1 || true
}}
fail() {{ log "FAIL: $*"; rollback; echo "FAIL $*" > "$MARK"; exit 1; }}

# 1) 停服：避免守护进程在替换过程中按健康检查拉起旧内核
systemctl stop {SERVICE} >/dev/null 2>&1 || true
sleep 1

# 2) 备份当前内核目录（含内核自身配置，回滚用）
mkdir -p "$(dirname "$BK")"
if [ -d "$KDIR" ]; then
  tar --ignore-failed-read -czf "$BK" -C "$KDIR" . || log "内核备份失败（继续）"
  log "已备份旧内核 → $BK"
fi

# 3) 解包
rm -rf "$EXTRACT"; mkdir -p "$EXTRACT"
if command -v unzip >/dev/null 2>&1; then
  unzip -q "$PKG" -d "$EXTRACT" || fail "解压内核包失败"
else
  "$PY" -m zipfile -e "$PKG" "$EXTRACT" || fail "解压内核包失败（无 unzip）"
fi

# 4) 定位代码层（兼容包内多套一层目录）
SRC=""
for cand in "$EXTRACT" "$EXTRACT"/*; do
  if [ -d "$cand/server/src" ] && [ -f "$cand/server/src/main.js" ]; then
    SRC="$cand"; break
  fi
done
[ -n "$SRC" ] || fail "包内缺少 server/src/main.js"
NEWVER=$(pyq 'import json,sys;print(json.load(open(sys.argv[1])).get("version",""))' "$SRC/package.json")
log "包内版本=${{NEWVER:-未知}}"
if [ -n "{target}" ] && [ -n "$NEWVER" ] && [ "$NEWVER" != "{target}" ]; then
  log "提示：包内版本 $NEWVER 与目标 {target} 不一致（按包内版本落盘）"
fi

# 5) 覆盖代码层：--delete 清旧版本残留，保护内核配置/缓存/下载/日志与内置 node
mkdir -p "$KDIR"
if command -v rsync >/dev/null 2>&1; then
  rsync -a --delete \\
    --exclude='node/' --exclude='server/config/' \\
    --exclude='server/stream-cache/' --exclude='stream-cache/' \\
    --exclude='download/' --exclude='logs/' \\
    "$SRC/" "$KDIR/" || {{ rc=$?; \
      if [ "$rc" -eq 23 ] || [ "$rc" -eq 24 ]; then \
        log "rsync 部分删除受限 rc=$rc（非致命，继续）"; \
      else fail "覆盖内核代码失败 rc=$rc"; fi; }}
else
  ( cd "$SRC" && tar --exclude=node --exclude=server/config \\
      --exclude=server/stream-cache --exclude=stream-cache \\
      --exclude=download --exclude=logs -cf - . ) \\
    | ( cd "$KDIR" && tar -xf - ) || fail "覆盖内核代码失败（无 rsync）"
fi

# 6) 内核配置：保留用户 config.json，新包版本另存 .new 供比对
if [ -f "$SRC/server/config/config.json" ]; then
  mkdir -p "$KDIR/server/config"
  cp -a "$SRC/server/config/config.json" "$KDIR/server/config/config.json.new" || true
  if [ ! -f "$KDIR/server/config/config.json" ]; then
    cp -a "$SRC/server/config/config.json" "$KDIR/server/config/config.json" || true
  fi
fi
chmod -R a+rX "$KDIR" 2>/dev/null || true
[ -f "$KDIR/node/package.json" ] && [ ! -d "$KDIR/node/bin" ] && log "保留内置 node 目录（沿用）"

# 7) 起服并核对内核存活
systemctl start {SERVICE} >/dev/null 2>&1 || fail "启动服务失败"
sleep 3
systemctl is-active --quiet {SERVICE} || fail "服务未处于运行状态"
ENABLED=$(cfg hongguo_enabled True)
PORT=$(cfg hongguo_port 8788)
case "$ENABLED" in
  True|true|1) ENABLED=1 ;;
  *) ENABLED=0 ;;
esac
if [ "$ENABLED" = "1" ]; then
  OK=0
  for _ in $(seq 1 40); do
    if probe "$PORT"; then OK=1; break; fi
    sleep 1
  done
  [ "$OK" = "1" ] || fail "内核 /health 未通过（端口 $PORT）"
  log "内核 /health 通过（端口 $PORT）"
else
  log "红果内核处于关闭状态，跳过探活"
fi
INSTALLED=$(pyq 'import json,sys;print(json.load(open(sys.argv[1])).get("version",""))' "$KDIR/package.json")
log "OK 已装版本=${{INSTALLED:-$NEWVER}}"
echo "OK ${{INSTALLED:-$NEWVER}}" > "$MARK"
"""
    work.mkdir(parents=True, exist_ok=True)
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)
    return script


def _launch_transient(pkg: Path, target: str) -> None:
    script = _write_apply_script(pkg, target)
    try:
        RESULT_FILE.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    unit = "movie-ext-hongguo-kernel-update.service"
    if shutil.which("systemd-run"):
        cmd = ["systemd-run", "--unit", unit, "--collect",
               "--description", "movie-ext hongguo kernel update",
               "/bin/bash", str(script)]
    else:
        cmd = ["setsid", "/bin/bash", str(script)]
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    time.sleep(1.5)


def _blocking_install(info: dict) -> None:
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        name = info.get("asset_name") or "hongguo-web-kernel.zip"
        pkg = WORK / name

        with _LOCK:
            _STATE.update(status="downloading", progress="正在下载内核包…")
        _persist()
        _download(info["asset"], pkg, int(info.get("asset_size") or 0))

        # 上游未强制提供 sha256；有则强校验，没有则以包内 package.json 版本自证。
        if info.get("sum_url"):
            expect = _get_text(info["sum_url"]).strip().split()[0].lower()
            actual = _sha256(pkg)
            if not re.fullmatch(r"[0-9a-f]{64}", expect or "") or expect != actual:
                raise RuntimeError("sha256 校验不一致，已中止")

        with _LOCK:
            _STATE.update(status="installing",
                          progress="正在应用内核更新（服务将短暂重启）…")
        _persist()
        _launch_transient(pkg, info["version"])

        with _LOCK:
            _STATE.update(status="installing",
                          progress="安装脚本已启动，等待结果确认…",
                          updated_version=info["version"])
        _persist()
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            _STATE.update(status="error", progress=f"内核更新失败：{exc}",
                          last_error=str(exc))
        _persist()


async def start_update() -> dict:
    """触发一次内核更新（仅管理页显式确认后调用）。"""
    with _LOCK:
        if _STATE["status"] in ("checking", "downloading", "installing"):
            return {"code": 409, "msg": "已有内核更新任务在进行中",
                    "data": _snapshot()}
        info = dict(_STATE["info"]) if _STATE["info"] else None
        if not info or not info.get("update_available"):
            return {"code": 400, "msg": "当前没有可更新的内核版本",
                    "data": _snapshot()}
        if not info.get("asset"):
            return {"code": 400,
                    "msg": "该版本未提供 Linux-x64 内核包", "data": _snapshot()}
        if getattr(os, "geteuid", lambda: 0)() != 0:
            return {"code": 500, "msg": "内核更新需要以 root 运行（应用特权未就绪）",
                    "data": _snapshot()}
        _STATE.update(status="downloading", progress="正在下载内核包…")
    _persist()

    asyncio.get_running_loop().run_in_executor(
        None, lambda: _blocking_install(info))
    return {"code": 0, "msg": "已开始下载并更新红果内核", "data": _view()}
