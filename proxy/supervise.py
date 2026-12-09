#!/usr/bin/env python3
"""movie-ext（影视扩展）接管守护：和 fnmusic takeover 同样的 fail-closed 原子换名思路。

流程：
  1. 校验 /var/run/trim_media.sock 的监听者 exe 必须是 trim-media
  2. 在私有暂存目录启动 uvicorn 监听 app:app（仅监听暂存 socket）
  3. 校验暂存 socket 存活后，renameat2(NOREPLACE) 把官方 socket 改名
     为 trim_media_upstream.sock，再把我们的 socket 换名成 trim_media.sock
  4. 健康检查通过后常驻；任何退出/异常都把官方 socket 原子换回
  5. 常驻期间拉起并守护内嵌 Node 内核（红果短剧）；退出时整组回收，
     内核不可用只降级红果能力，不影响在线资源与播放链路
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request

TARGET = Path("/var/run/trim_media.sock")
UPSTREAM = Path("/var/run/trim_media_upstream.sock")
STATE = Path("/run/movie-ext")
BASE = Path(__file__).resolve().parent.parent
PROXY = BASE / "proxy"
PY = BASE / ".venv/bin/python"
OFFICIAL = "trim-media"

# —— 内嵌 Node 内核（红果短剧）——
# 内核只是红果能力的运行时依赖：起不来、中途退出或健康检查失败，都只降级红果，
# 在线资源、播放链路与接管 socket 一概不受影响。
KERNEL_HEALTH_INTERVAL = 30.0   # 常驻期健康检查间隔（秒）
KERNEL_HEALTH_STREAK = 3        # 连续几次健康检查失败判定内核失效
KERNEL_MAX_RESTARTS = 3         # 一个守护周期内的重启预算
KERNEL_STOP_GRACE = 8.0         # 回收内核时等待其自行退出的秒数

# —— 官方重启/更新守护 ——
# 应用中心更新或重启官方影视时会重建 /var/run/trim_media.sock，把接管顶掉；
# 旧版本还会在退出时无条件 unlink TARGET，误删官方刚重建的 socket。这里：
#   1) 只删 inode 属于本代理的 TARGET，官方重建的一律不碰；
#   2) 常驻期定期校验归属，失守后以非 0 退出，交给 systemd 重新走完整接管。
GUARD_INTERVAL = 10.0           # 常驻期归属校验间隔（秒）
GUARD_WINDOW = 600.0            # 重夺退避统计窗口（秒）
GUARD_MAX_RESTARTS = 20         # 窗口内最多允许的主动重夺次数


def log(m):
    print(f"[fnmedia] {m}", flush=True)


def peer(path):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(1)
    try:
        s.connect(str(path))
        pid = struct.unpack("3i", s.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
        exe = os.readlink(f"/proc/{pid}/exe")
        return pid, exe
    finally:
        s.close()


def is_official(path):
    try:
        pid, exe = peer(path)
        return Path(exe).name == OFFICIAL, pid, exe
    except Exception:
        return False, None, None


def sock_inode(path):
    """取路径当前 inode；文件不存在或不可读返回 None。

    用来判断 TARGET 上还是不是我们换进去的那一份 socket：官方更新/重启会
    删掉路径后重建，inode 随之变化，这是我们唯一可靠的"是不是自己的"依据。
    """
    try:
        return path.stat().st_ino
    except Exception:
        return None


def drop_orphan_upstream():
    """清理没人持有的 upstream 死文件，返回是否清理成功。

    官方更新、本代理异常退出都会在 /var/run/trim_media_upstream.sock 留下
    无人监听的残留。旧逻辑一看到它存在就结束等待，于是每次启动都"回滚中止：
    upstream 非官方 None None"并退出，形成重启循环。
    """
    try:
        if not UPSTREAM.exists():
            return False
        try:
            pid, exe = peer(UPSTREAM)
        except Exception:
            UPSTREAM.unlink()
            log("清理孤儿 upstream（无存活进程持有）")
            return True
        if Path(exe).name != OFFICIAL:
            log(f"upstream 被非官方进程持有 {pid} {exe}，保留待排查")
        return False
    except Exception as e:
        log(f"清理 upstream 失败 {type(e).__name__}: {e}")
        return False


def wait_official():
    """等待官方 trim-media 就绪。

    开机时 trim-media 可能晚于本服务启动，原实现一次校验失败即 return 2，
    导致 systemd 判定启动失败、应用中心显示"已停止"。这里改为按
    FNMEDIA_OFFICIAL_WAIT（默认 180s）轮询，就绪后继续接管。

    与旧版关键差别：不再因为 UPSTREAM.exists() 提前短路。官方更新会顶掉接管
    并留下孤儿 upstream，旧逻辑据此立刻返回失败造成重启循环；现在先清孤儿，
    再老实等官方就绪。
    """
    budget = _env_float("FNMEDIA_OFFICIAL_WAIT", 180, 0, 900)
    deadline = time.time() + budget
    announced = False
    cleaned = False
    while True:
        ok, pid, exe = is_official(TARGET)
        if ok:
            if announced:
                log("官方 trim-media 已就绪，继续接管")
            return ok, pid, exe
        if not cleaned:
            cleaned = True
            drop_orphan_upstream()
        if time.time() >= deadline:
            log(f"等待官方 trim-media 超时（{budget:.0f}s）：{pid} {exe}")
            return ok, pid, exe
        if not announced:
            log(f"官方 trim-media 尚未就绪（{pid} {exe}），"
                f"最多等待 {budget:.0f}s")
            announced = True
        time.sleep(1)


def move(src, dst):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1) != 0:
        raise OSError(ctypes.get_errno(), f"rename {src}->{dst}")


def rollback():
    """把官方 socket 从 upstream 换回 TARGET。

    仅在 TARGET 不存在时搬回：官方更新/重启通常已自行重建 TARGET，此时
    upstream 只是官方旧 socket 的死文件，搬回去反而覆盖官方新的那一份。
    upstream 无人持有时直接清理，避免残留阻塞下次接管。
    """
    try:
        if not UPSTREAM.exists() or TARGET.exists():
            return
        ok, pid, exe = is_official(UPSTREAM)
        if ok:
            move(UPSTREAM, TARGET)
            log("已回滚官方 socket")
            return
        if pid is None:
            try:
                UPSTREAM.unlink()
                log("清理孤儿 upstream（无存活进程持有）")
            except Exception:
                pass
            return
        log(f"回滚中止：upstream 被非官方进程持有 {pid} {exe}")
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"回滚失败: {e}")


def takeover_lost(own_ino):
    """常驻期判断 TARGET 是否已不属于本代理，返回原因文案或 None。"""
    cur = sock_inode(TARGET)
    if cur is None:
        return f"{TARGET} 路径已消失"
    if own_ino is not None and cur != own_ino:
        return f"{TARGET} 已被官方重建"
    return None


def guard_budget_ok():
    """限流主动重夺：GUARD_WINDOW 内超过 GUARD_MAX_RESTARTS 次就暂时放弃。

    官方反复更新时若无限"发现失守→重启→再失守"，会变成高频重启循环，
    比安静待着更糟。超限后不再退出，只记录，等下一轮官方变更再试。
    """
    path = STATE / "guard-restarts"
    now = time.time()
    stamps = []
    try:
        stamps = [float(x) for x in path.read_text().split() if x.strip()]
    except Exception:
        stamps = []
    stamps = [t for t in stamps if now - t < GUARD_WINDOW]
    if len(stamps) >= GUARD_MAX_RESTARTS:
        return False
    stamps.append(now)
    try:
        path.write_text(" ".join(f"{t:.0f}" for t in stamps))
    except Exception:
        pass
    return True


def health_ok(staged, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(2)
            s.connect(str(staged))
            s.sendall(b"GET /_ext/healthz HTTP/1.0\r\nHost: x\r\n\r\n")
            data = b""
            while True:
                c = s.recv(4096)
                if not c:
                    break
                data += c
            s.close()
            if b"200 OK" in data and b'"ok":true' in data:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def _hongguo():
    """延迟导入代理侧红果模块，避免无红果内核的环境也背上 httpx 依赖。"""
    if str(PROXY) not in sys.path:
        sys.path.insert(0, str(PROXY))
    import hongguo
    return hongguo


def _env_float(name, default, low, high):
    try:
        return max(low, min(high, float(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return float(default)


def _reap(proc, pgid, name, grace=None):
    """终止子进程并整组回收：先 TERM，超时再 KILL。"""
    grace = KERNEL_STOP_GRACE if grace is None else grace
    killpg = getattr(os, "killpg", None)  # 非 POSIX 环境没有进程组语义

    def kill_group(sig):
        if not pgid or killpg is None:
            return False
        try:
            killpg(pgid, sig)
            return True
        except OSError:
            return False

    if not kill_group(signal.SIGTERM):
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        return
    log(f"{name} 未在 {grace:.0f}s 内退出，强制结束")
    if not kill_group(signal.SIGKILL):
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


class HgKernel:
    """内嵌 Node 内核的生命周期：启动、健康检查、退出回收与有限重启。

    全程非阻塞：`start()` 只拉起进程，就绪判定放在 `tick()` 中轮询，
    避免内核冷启动拖慢接管主循环与信号响应。
    """

    def __init__(self, settings, hg=None):
        self.hg = hg or _hongguo()
        self.settings = settings
        self.paths = self.hg.kernel_paths(settings)
        self.proc = None
        self.pgid = None
        self.ready = False
        self.boot_deadline = 0.0
        self.health_due = 0.0
        self.fail_streak = 0
        self.restarts = 0
        self.boot_wait = _env_float("FNMEDIA_KERNEL_WAIT", 45, 3, 300)
        self.log_path = STATE / "kernel.log"

    # ---------------------------------------------------------------- 探测
    @staticmethod
    def _truthy(value):
        if isinstance(value, str):
            return value.strip().lower() in (
                "ok", "okay", "up", "true", "healthy", "running", "ready", "1")
        return bool(value)

    def probe(self, timeout=None):
        """同步探测内核 /health（不经过代理侧 httpx 客户端）."""
        if timeout is None:
            timeout = _env_float("FNMEDIA_KERNEL_PROBE", 2.0, 0.2, 10)
        try:
            with urllib.request.urlopen(self.settings.url("/health"),
                                        timeout=timeout) as resp:
                if int(getattr(resp, "status", 200) or 200) != 200:
                    return False
                body = resp.read(4096) or b"{}"
        except Exception:
            return False
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return True  # HTTP 200 但非 JSON：按可达处理，与内核语义一致
        if isinstance(payload, dict):
            for key in ("ok", "healthy", "alive", "status"):
                if key in payload:
                    return self._truthy(payload[key])
        return True

    # ------------------------------------------------------------ 内核日志
    def _open_kernel_log(self):
        """内核 stdout/stderr 落盘。缺库这类启动错误只在 stderr，必须留住。"""
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.log_path, "ab", buffering=0)
            fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 拉起内核 =====\n"
                     .encode("utf-8"))
            return fh
        except Exception as e:  # 日志不可写不阻断内核启动
            log(f"内核日志不可写 {type(e).__name__}: {e}")
            return None

    def tail_kernel_log(self, lines=30):
        """把内核最近输出转写进代理日志，避免 rc=127 之类根因被吞掉。"""
        try:
            if not self.log_path.is_file():
                return
            text = self.log_path.read_bytes()[-8192:].decode("utf-8", "replace")
        except Exception:
            return
        for line in text.splitlines()[-lines:]:
            if line.strip():
                log(f"内核输出| {line}")

    def _ensure_web_dir(self, main_js, cwd):
        """补齐内嵌内核的前端目录。

        内核静态层固定按 <cwd>/web 取前端文件，而社区包把 web 放在包根
        （kernel/hongguo/web），缺了这一层时 /ui 与 app.js 全部 404、
        网页版白屏。缺省时补一个软链，失败则退回复制，保证独立页可用。
        """
        target = cwd / "web"
        try:
            if target.exists():
                return
            src = Path(str(self.paths.get("kernel_dir") or cwd.parent)) / "web"
            if not src.is_dir():
                src = main_js.parent.parent.parent / "web"
            if not src.is_dir():
                log(f"红果前端目录缺失（{src}），网页版将不可用")
                return
            try:
                os.symlink(os.path.relpath(src, cwd), target)
                log(f"红果前端目录已软链 {target} -> {src}")
            except OSError:
                import shutil
                shutil.copytree(src, target)
                log(f"红果前端目录已复制到 {target}")
        except Exception as e:  # 前端目录问题不阻断内核启动
            log(f"红果前端目录准备失败 {type(e).__name__}: {e}")

    # ---------------------------------------------------------------- 启动
    def start(self):
        if not getattr(self.settings, "enabled", False):
            log("红果内核：配置未启用，跳过启动")
            return False
        if self.probe():
            self.ready = True
            self.health_due = time.time() + KERNEL_HEALTH_INTERVAL
            log(f"红果内核已在 {self.settings.root} 运行，直接复用")
            return True
        node_raw = str(self.paths.get("node_bin") or "")
        main_raw = str(self.paths.get("main_js") or "")
        node, main_js = Path(node_raw), Path(main_raw)
        if not node_raw or not node.exists():
            # Node 已不随包内置：缺失时把来源与补救办法写清楚，避免用户见到
            # 只有"内核文件缺失"的含糊日志。
            log("红果内核未启动：未找到 Node 运行时"
                f"（node={node_raw or '-'}，来源="
                f"{self.paths.get('node_source') or '-'}）。"
                "安装 Node 18+（系统源/应用中心 nodejs）后重启 movie-ext 即可，"
                "或重新安装本插件让安装脚本自动补齐")
            return False
        if not main_raw or not main_js.exists():
            log(f"红果内核文件缺失（main={main_raw}），跳过启动")
            return False
        cwd = main_js.parent.parent  # hongguo-web 以 server/ 为工作目录
        if not cwd.is_dir():
            cwd = Path(str(self.paths.get("kernel_dir") or ""))
        self._ensure_web_dir(main_js, cwd)
        env = self.hg.kernel_env(os.environ, self.settings)
        # start_new_session 让内核自成进程组，退出时可整组回收，不留 node 子进程。
        klog = self._open_kernel_log()
        try:
            self.proc = subprocess.Popen(
                [str(node), str(main_js)], cwd=str(cwd), env=env,
                stdin=subprocess.DEVNULL,
                stdout=klog, stderr=subprocess.STDOUT if klog else None,
                start_new_session=True)
        except Exception as e:
            self.proc = None
            log(f"红果内核启动失败 {type(e).__name__}: {e}")
            self.tail_kernel_log()
            return False
        finally:
            if klog is not None:
                klog.close()
        self.pgid = self.proc.pid
        self.ready = False
        self.boot_deadline = time.time() + self.boot_wait
        log(f"红果内核已拉起 pid={self.pgid}，等待 {self.settings.root} 就绪")
        return True

    # ------------------------------------------------------------ 常驻守护
    def tick(self):
        proc = self.proc
        if proc is not None and proc.poll() is not None:
            log(f"红果内核退出 rc={proc.returncode}")
            self.tail_kernel_log()
            self.proc = None
            self.pgid = None
            self.ready = False
            self.respawn()
            return
        now = time.time()
        if not self.ready:
            if self.probe():
                self.ready = True
                self.fail_streak = 0
                self.health_due = now + KERNEL_HEALTH_INTERVAL
                log(f"红果内核就绪：{self.settings.root}")
            elif now >= self.boot_deadline:
                log(f"红果内核未在 {self.boot_wait:.0f}s 内就绪，回收后重试")
                self.tail_kernel_log()
                self.stop()
                self.respawn()
            return
        if now < self.health_due:
            return
        self.health_due = now + KERNEL_HEALTH_INTERVAL
        if self.probe():
            self.fail_streak = 0
            return
        self.fail_streak += 1
        log(f"红果内核健康检查失败（连续 {self.fail_streak} 次）")
        if self.fail_streak >= KERNEL_HEALTH_STREAK:
            self.fail_streak = 0
            self.stop()
            self.respawn()

    def respawn(self):
        if self.restarts >= KERNEL_MAX_RESTARTS:
            log(f"红果内核重启次数已达上限 {KERNEL_MAX_RESTARTS}，不再拉起；"
                "红果能力降级，在线资源不受影响")
            return
        self.restarts += 1
        log(f"红果内核第 {self.restarts} 次拉起")
        self.start()

    # ------------------------------------------------------------ 退出回收
    def stop(self):
        proc, pgid = self.proc, self.pgid
        self.proc = None
        self.pgid = None
        self.ready = False
        if proc is None or proc.poll() is not None:
            return
        log(f"回收红果内核 pid={pgid}")
        _reap(proc, pgid, "红果内核")


def _boot_kernel():
    """拉起内嵌内核；任何异常都只降级红果，绝不阻断在线资源接管。"""
    try:
        hg = _hongguo()
        settings = hg.load_settings()
    except Exception as e:
        log(f"红果配置读取失败（不影响在线资源）{type(e).__name__}: {e}")
        return None
    if not getattr(settings, "enabled", False):
        log("红果短剧未启用，不拉起内嵌内核")
        return None
    try:
        kernel = HgKernel(settings, hg)
    except Exception as e:
        log(f"红果内核初始化失败（不影响在线资源）{type(e).__name__}: {e}")
        return None
    kernel.start()
    return kernel


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    # 预检：target 必须官方；upstream 不得存活
    ok, pid, exe = wait_official()
    if not ok and UPSTREAM.exists():
        # 上次异常退出可能留下 upstream 残留：先把官方 socket 还原，再重新等官方就绪，
        # 避免"残留 upstream + 官方未就绪"时直接 return 2 造成反复启动失败。
        log("target 非官方且 upstream 存在，尝试还原官方 socket 后重新等待")
        rollback()
        ok, pid, exe = wait_official()
    if not ok:
        log(f"target 不是已验证的 trim-media: {pid} {exe}")
        return 2
    if UPSTREAM.exists():
        # 孤儿残留先清掉再接管；仍被存活进程占着才放弃
        if not drop_orphan_upstream():
            log("upstream 仍被存活进程占用，退出")
            return 2

    staged = STATE / "listen.sock"
    staged.unlink(missing_ok=True)
    env = os.environ.copy()
    env["FNMEDIA_UPSTREAM_SOCK"] = str(UPSTREAM)
    env["PYTHONUNBUFFERED"] = "1"
    child = subprocess.Popen(
        [str(PY), "-m", "uvicorn", "app:app", "--app-dir", str(PROXY),
         "--uds", str(staged), "--no-access-log"],
        cwd=str(PROXY), env=env)

    moved = False
    # 子进程异常退出的返回码；非 None 表示需要由 systemd 重启
    crash_rc = None
    # 本代理换进 TARGET 的 socket inode：退出时据此判断能不能删
    own_ino = None
    # 官方重启/更新夺回 TARGET 后主动重启，交给 systemd 重新接管
    guarded_restart = False
    try:
        # 等暂存 socket 就绪。默认仍 45s（不改变现有启动行为）；大目录/高 IO 环境
        # 可用 FNMEDIA_STAGE_WAIT 延长，避免即将就绪时误杀 uvicorn。
        try:
            _stage_wait = max(1.0, min(600.0, float(
                os.environ.get("FNMEDIA_STAGE_WAIT", "45"))))
        except (TypeError, ValueError):
            _stage_wait = 45.0
        for _ in range(max(1, int(_stage_wait / 0.2))):
            if child.poll() is not None:
                log("uvicorn 提前退出")
                return 1
            if staged.exists():
                try:
                    peer(staged)
                    break
                except Exception:
                    pass
            time.sleep(0.2)
        else:
            child.terminate()
            log("暂存 socket 未就绪")
            return 1

        if not health_ok(staged):
            child.terminate()
            log("健康检查失败，不接管")
            return 1

        # 再次确认 target 身份后原子换名
        ok2, pid2, _ = is_official(TARGET)
        if not ok2 or pid2 != pid:
            log("接管前 target 身份变化，放弃")
            child.terminate()
            return 1
        move(TARGET, UPSTREAM)
        moved = True
        os.chmod(staged, 0o666)
        move(staged, TARGET)
        own_ino = sock_inode(TARGET)
        log(f"接管成功：{TARGET} -> 本代理；官方位于 {UPSTREAM}")

        # 应用中心桌面网关：<应用根>/movie-ext.sock -> 主代理 TARGET。
        # 仅承载 /app/movie-ext 管理窗口，媒体播放不依赖它。
        gw_sock = BASE / "movie-ext.sock" if (BASE.parent / "ui").is_dir() \
            else STATE / "movie-ext.sock"
        gw = subprocess.Popen(
            [str(PY), str(PROXY / "webui_gateway.py"), str(BASE), str(TARGET)],
            cwd=str(PROXY), env=env)

        # 捕获停止信号：先退出子进程再回滚
        stopping = {"v": False}

        def stop(signum, frame):
            stopping["v"] = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        # 内嵌 Node 内核（红果短剧）在接管成功后才拉起：在线资源优先，内核
        # 就绪与否都不影响已接管的 socket。启动失败仅记录日志并留待 tick 重试。
        kernel = _boot_kernel()

        # 下一次归属校验时间
        guard_due = time.time() + GUARD_INTERVAL

        while not stopping["v"]:
            rc = child.poll()
            if rc is not None:
                log(f"uvicorn 异常退出 rc={rc}")
                crash_rc = rc
                break
            if gw.poll() is not None:
                log(f"桌面网关异常退出 rc={gw.returncode}，重启")
                gw = subprocess.Popen(
                    [str(PY), str(PROXY / "webui_gateway.py"), str(BASE), str(TARGET)],
                    cwd=str(PROXY), env=env)
            if kernel is not None:
                kernel.tick()
            # 官方更新/重启会把 TARGET 路径删掉重建（inode 变化），我们的 socket
            # 变成无路径的孤儿监听，扩展从此收不到流量。这里定期校验归属，
            # 一旦失守就以非 0 退出，交给 systemd 重新走完整接管流程。
            if time.time() >= guard_due:
                guard_due = time.time() + GUARD_INTERVAL
                why = takeover_lost(own_ino)
                if why:
                    log(f"检测到接管失守（{why}），请求重新接管")
                    if guard_budget_ok():
                        guarded_restart = True
                    else:
                        log(f"{GUARD_WINDOW:.0f}s 内重夺次数已达上限，"
                            "本次不再重启，等待官方下次变更")
                    break
            time.sleep(1)
    finally:
        # 先释放应用根目录里的桌面网关 socket 文件名，再等待子进程退出。
        # systemd 的 TimeoutStopSec 较短，不能把 unlink 放在阻塞 wait 之后。
        gw_path = locals().get("gw_sock")
        if gw_path is not None:
            try:
                gw_path.unlink()
            except FileNotFoundError:
                pass
            except Exception as e:
                log(f"清理网关 socket 失败: {type(e).__name__}: {e}")
        if 'gw' in locals() and gw.poll() is None:
            gw.terminate()
            try:
                gw.wait(timeout=1)
            except subprocess.TimeoutExpired:
                gw.kill()
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
        # 内核先于 socket 回滚回收：避免代理已交还官方后内核仍占着端口。
        kern = locals().get("kernel")
        if kern is not None:
            try:
                kern.stop()
            except Exception as e:
                log(f"回收红果内核失败 {type(e).__name__}: {e}")
        if moved:
            # 只有 TARGET 上还是我们换进去的那一份 socket 才删。官方更新/重启会
            # 删路径后重建，inode 变了就说明那份属于官方，绝不能碰——旧版本无条件
            # unlink 曾把官方刚重建的 socket 删掉，导致官方客户端彻底连不上。
            time.sleep(0.3)
            try:
                if TARGET.exists() and sock_inode(TARGET) == own_ino:
                    TARGET.unlink()
                elif TARGET.exists():
                    log("TARGET 已属于官方（inode 变化），跳过删除")
            except Exception:
                pass
            rollback()
    if guarded_restart:
        # 官方夺回接管：以非 0 退出触发 systemd 重启，重新走一遍完整接管。
        return 3
    if crash_rc is not None and not stopping["v"]:
        # 子进程崩溃已完整清理（含 socket 回滚）后，以非 0 退出，
        # 交给 systemd 的 Restart=on-failure 拉起，而不是"成功结束"停在这里。
        if crash_rc < 0:
            # 被信号杀死（如段错误 -11）：用 128+signo 表达，便于 systemctl status 识别
            return 128 + (-crash_rc)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"致命错误 {type(e).__name__}: {e}")
        rollback()
        sys.exit(1)
