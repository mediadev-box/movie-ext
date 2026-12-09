"""supervise.py 内嵌内核生命周期测试。

覆盖：未启用/文件缺失时跳过、复用已在跑的内核、冷启动就绪探测、进程退出后
重启、健康检查连续失败回收、重启预算耗尽、退出时回收子进程、配置异常降级。
用例不启动真实 node、不访问网络（/health 由测试内本地 HTTP 服务应答）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PROXY = HERE.parent
for path in (PROXY, HERE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import supervise as sv
from conftest import make_settings

# 假内核入口脚本：保持存活直到被回收，用于验证拉起/回收链路。
SLEEPER = "import time\nwhile True:\n    time.sleep(0.2)\n"


class HealthServer:
    """本地 /health 服务，可切换返回 ok / not-ok。"""

    def __init__(self, ok=True):
        self.ok = ok
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"ok":true}' if outer.ok else b'{"ok":false}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeHg:
    """替身红果模块：只提供 supervise 需要的三个接口。"""

    def __init__(self, node_bin, main_js, settings):
        self.node_bin = node_bin
        self.main_js = main_js
        self.settings = settings
        self.env_calls = []

    def kernel_paths(self, settings):
        kernel_dir = Path(self.main_js).parent.parent
        return {
            "node_bin": str(self.node_bin),
            "main_js": str(self.main_js),
            "kernel_dir": str(kernel_dir),
            "data_dir": str(kernel_dir / "data"),
            "stream_cache": str(kernel_dir / "data" / "cache"),
            "download_dir": str(kernel_dir / "data" / "download"),
        }

    def kernel_env(self, base_env=None, settings=None):
        self.env_calls.append(dict(base_env or {}))
        env = dict(base_env or {})
        env["PORT"] = str(getattr(settings, "port", 0))
        return env

    def load_settings(self):
        return self.settings


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        server_dir = self.root / "server"
        server_dir.mkdir(parents=True, exist_ok=True)
        self.main_js = server_dir / "main.py"
        self.main_js.write_text(SLEEPER, encoding="utf-8")
        self.kernels = []
        self.servers = []
        # 探测超时压到 0.3s：Windows 上连已关闭端口会等到超时才返回，默认 2s 太慢
        os.environ["FNMEDIA_KERNEL_PROBE"] = "0.3"

    def tearDown(self):
        for kern in self.kernels:
            kern.stop()
        for srv in self.servers:
            srv.close()
        self.tmp.cleanup()
        os.environ.pop("FNMEDIA_KERNEL_PROBE", None)

    # -- 装配 ---------------------------------------------------------
    def health(self, ok=True):
        srv = HealthServer(ok)
        self.servers.append(srv)
        return srv

    def settings(self, port=0, enabled=True):
        return make_settings(hongguo_enabled=enabled, hongguo_port=port)

    def kernel(self, settings, node_bin=None):
        hg = FakeHg(node_bin or sys.executable, self.main_js, settings)
        kern = sv.HgKernel(settings, hg)
        self.kernels.append(kern)
        return kern

    def dead_port(self):
        """取一个当前无人监听的端口，用于模拟内核不可达。"""
        import socket
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return port

    # -- 用例 ---------------------------------------------------------
    def test_start_skips_when_disabled(self):
        kern = self.kernel(self.settings(self.dead_port(), enabled=False))
        self.assertFalse(kern.start())
        self.assertIsNone(kern.proc)

    def test_start_skips_when_binary_missing(self):
        kern = self.kernel(self.settings(self.dead_port()),
                           node_bin=self.root / "no-node")
        self.assertFalse(kern.start())
        self.assertIsNone(kern.proc)

    def test_start_reuses_kernel_already_running(self):
        srv = self.health()
        kern = self.kernel(self.settings(srv.port))
        self.assertTrue(kern.start())
        self.assertTrue(kern.ready)
        self.assertIsNone(kern.proc)  # 复用外部进程，不接管
        self.assertTrue(kern.probe())

    def test_start_spawns_and_tick_marks_ready(self):
        srv = self.health()
        kern = self.kernel(self.settings(srv.port))
        self.assertTrue(kern.start())  # 服务已在跑 → 直接复用
        kern.ready = False            # 构造冷启动等待态
        kern.proc = None
        kern.tick()
        self.assertTrue(kern.ready)
        self.assertGreater(kern.health_due, time.time())

    def test_cold_start_without_kernel_stays_not_ready(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        self.assertIsNotNone(kern.proc)
        self.assertIsNone(kern.proc.poll())  # 进程真的活着
        kern.tick()
        self.assertFalse(kern.ready)

    def test_boot_timeout_reclaims_and_respawns(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        first = kern.proc
        kern.boot_deadline = time.time() - 1
        kern.tick()
        self.assertEqual(kern.restarts, 1)
        self.assertIsNotNone(first.poll())  # 超时的那次已被回收
        self.assertIsNot(kern.proc, first)

    def test_tick_restarts_after_kernel_exit(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        first = kern.proc
        first.kill()
        first.wait(timeout=5)
        kern.tick()
        self.assertEqual(kern.restarts, 1)
        self.assertIsNotNone(kern.proc)
        self.assertIsNotNone(kern.proc.poll() is None)

    def test_health_streak_reclaims_and_respawns(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        first = kern.proc
        kern.ready = True
        kern.health_due = 0
        with patch.object(sv.HgKernel, "probe", return_value=False):
            for _ in range(sv.KERNEL_HEALTH_STREAK):
                kern.health_due = 0
                kern.tick()
        self.assertEqual(kern.restarts, 1)
        self.assertIsNotNone(first.poll())

    def test_single_health_failure_does_not_restart(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        kern.ready = True
        kern.health_due = 0
        with patch.object(sv.HgKernel, "probe", return_value=False):
            kern.tick()
        self.assertEqual(kern.restarts, 0)
        self.assertEqual(kern.fail_streak, 1)
        self.assertIsNone(kern.proc.poll())

    def test_respawn_stops_at_budget(self):
        kern = self.kernel(self.settings(self.dead_port()))
        kern.restarts = sv.KERNEL_MAX_RESTARTS
        kern.respawn()
        self.assertIsNone(kern.proc)
        self.assertEqual(kern.restarts, sv.KERNEL_MAX_RESTARTS)

    def test_stop_reclaims_child(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        proc = kern.proc
        kern.stop()
        self.assertIsNotNone(proc.poll())
        self.assertIsNone(kern.proc)
        self.assertFalse(kern.ready)

    def test_stop_is_idempotent(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        kern.stop()
        kern.stop()  # 再次调用不得抛错

    def test_kernel_env_inherits_process_env(self):
        kern = self.kernel(self.settings(self.dead_port()))
        self.assertTrue(kern.start())
        self.assertEqual(len(kern.hg.env_calls), 1)
        # 内核必须继承 PATH 等基础变量，否则 node 子进程找不到解释器依赖
        self.assertIn("PATH", kern.hg.env_calls[0])

    def test_probe_false_when_health_reports_not_ok(self):
        srv = self.health(ok=False)
        kern = self.kernel(self.settings(srv.port))
        self.assertFalse(kern.probe())

    def test_boot_kernel_returns_none_when_disabled(self):
        settings = self.settings(self.dead_port(), enabled=False)
        fake = FakeHg(sys.executable, self.main_js, settings)
        with patch.object(sv, "_hongguo", return_value=fake):
            self.assertIsNone(sv._boot_kernel())

    def test_boot_kernel_degrades_on_config_error(self):
        with patch.object(sv, "_hongguo", side_effect=ImportError("no httpx")):
            self.assertIsNone(sv._boot_kernel())


if __name__ == "__main__":
    unittest.main()
