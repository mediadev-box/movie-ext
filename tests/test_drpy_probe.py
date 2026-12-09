"""drpy 远程 JS 源批量探活的离线契约测试。

不启动 Node、不联网：mock 掉 home/search/注册表与脚本路径，
验证探活判定（存活/失效/脚本缺失）、批量容错与 limit。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import drpy  # noqa: E402


class _FakeScript:
    """提供非空临时脚本路径的上下文管理器。"""

    def __enter__(self):
        self.f = tempfile.NamedTemporaryFile(delete=False)
        self.f.write(b"// drpy rule"); self.f.flush(); self.f.close()
        return self.f.name

    def __exit__(self, *a):
        Path(self.f.name).unlink(missing_ok=True)


class ProbeRemoteTests(unittest.TestCase):
    def setUp(self):
        drpy._probe_state.update(running=False, total=0, done=0,
                                 results=[], started_at=0.0, kw="")

    def test_missing_script_marked_not_alive(self):
        reg = {"k1": {"name": "无源", "enabled": True, "ext": "http://x/a.js"}}
        with patch.object(drpy, "_read_remote_registry", return_value=reg), \
             patch.object(drpy, "_script_path", return_value="/nonexistent/a.js"):
            rows = drpy.probe_remote_sources()
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["alive"])
        self.assertEqual(rows[0]["error"], "script_missing")

    def test_alive_when_home_returns_classes(self):
        reg = {"k2": {"name": "有源", "enabled": True, "ext": "http://x/b.js"}}
        with _FakeScript() as path, \
             patch.object(drpy, "_read_remote_registry", return_value=reg), \
             patch.object(drpy, "_script_path", return_value=path), \
             patch.object(drpy, "home", return_value={"class": [{"type_id": "1"}]}), \
             patch.object(drpy, "search", return_value=[]):
            rows = drpy.probe_remote_sources()
        self.assertTrue(rows[0]["alive"])
        self.assertEqual(rows[0]["home_classes"], 1)

    def test_alive_when_search_returns_results(self):
        reg = {"k3": {"name": "搜索源", "enabled": True, "ext": "http://x/c.js"}}
        with _FakeScript() as path, \
             patch.object(drpy, "_read_remote_registry", return_value=reg), \
             patch.object(drpy, "_script_path", return_value=path), \
             patch.object(drpy, "home", return_value={"class": [], "filters": {}}), \
             patch.object(drpy, "search", return_value=[{"vod_name": "x"}]):
            rows = drpy.probe_remote_sources()
        self.assertTrue(rows[0]["alive"])
        self.assertEqual(rows[0]["search_count"], 1)

    def test_source_exception_does_not_abort_batch(self):
        reg = {"k4": {"name": "异常源", "enabled": True, "ext": "http://x/d.js"},
               "k5": {"name": "正常源", "enabled": True, "ext": "http://x/e.js"}}
        paths = {}

        def fake_home(site):
            if site["key"] == "k4":
                raise RuntimeError("node boom")
            return {"class": [{"type_id": "1"}]}

        def fake_path(key):
            if key not in paths:
                f = tempfile.NamedTemporaryFile(delete=False)
                f.write(b"// rule"); f.flush(); f.close()
                paths[key] = f.name
            return paths[key]

        try:
            with patch.object(drpy, "_read_remote_registry", return_value=reg), \
                 patch.object(drpy, "_script_path", side_effect=fake_path), \
                 patch.object(drpy, "home", side_effect=fake_home), \
                 patch.object(drpy, "search", return_value=[]):
                rows = drpy.probe_remote_sources()
            by = {r["key"]: r for r in rows}
            self.assertFalse(by["k4"]["alive"])
            self.assertIn("node boom", by["k4"]["error"])
            self.assertTrue(by["k5"]["alive"])
        finally:
            for p in paths.values():
                Path(p).unlink(missing_ok=True)

    def test_limit_restricts_count(self):
        reg = {f"k{i}": {"name": str(i), "ext": f"http://x/{i}.js"}
               for i in range(5)}
        with patch.object(drpy, "_read_remote_registry", return_value=reg), \
             patch.object(drpy, "_script_path", return_value="/nonexistent"):
            rows = drpy.probe_remote_sources(limit=2)
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
