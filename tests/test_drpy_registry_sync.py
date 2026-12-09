"""远程 DRPY 注册表与配置底表的即时同步，不依赖进程重启。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import app as appmod  # noqa: E402
import config as configmod  # noqa: E402
import drpy  # noqa: E402
import providers  # noqa: E402


class DrpyRegistrySyncTests(unittest.TestCase):
    def test_import_disable_enable_remove_sync_immediately(self):
        key = "r_sync_test"
        sid = "drpy-sub-" + key
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            registry = root / "remote_sites.json"
            registry.write_text(json.dumps({key: {
                "key": key, "name": "同步JS", "ext": "https://cdn.test/rule.js",
                "engine": "https://cdn.test/drpy2.min.js",
                "script": f"sub/{key}.js", "enabled": True}}))
            (root / (key + ".js")).write_text("function home(){}")
            state = root / "config.json"
            base = []
            with patch.object(drpy, "_SUB_DIR", str(root)), \
                    patch.object(drpy, "_SUB_REG", str(registry)), \
                    patch.object(providers, "DEFAULT_SOURCES", base), \
                    patch.object(configmod, "DEFAULT_SOURCES", base), \
                    patch.object(configmod, "_BUILTIN_IDS", set()), \
                    patch.object(configmod, "_STATE", state), \
                    patch.object(configmod.Config, "_sync_guard_defaults",
                                 lambda self: None):
                cfg = configmod.Config()
                self.assertIn(sid, {s["id"] for s in cfg.enabled_sources()})

                drpy.set_remote_enabled(key, False)
                cfg.load()
                self.assertNotIn(sid, {s["id"] for s in cfg.all_sources()})
                self.assertNotIn(sid, {s["id"] for s in cfg.enabled_sources()})

                drpy.set_remote_enabled(key, True)
                cfg.load()
                self.assertIn(sid, {s["id"] for s in cfg.enabled_sources()})

                drpy.remove_remote(key)
                cfg.load()
                self.assertNotIn(sid, {s["id"] for s in cfg.all_sources()})


class DrpyResourceToggleTests(unittest.IsolatedAsyncioTestCase):
    async def test_resource_toggle_writes_back_to_registry(self):
        sid = "drpy-sub-r"
        sources = [{"id": sid, "name": "JS", "api": "drpy://sub/r.js",
                    "enabled": False, "drpy": True}]

        class _Request:
            async def json(self):
                return {"sources": [{"id": sid, "enabled": True}]}

        with patch.object(appmod.config, "all_sources", return_value=sources), \
                patch.object(appmod.config, "save") as save, \
                patch("drpy.set_remote_enabled", return_value=True) as set_enabled, \
                patch.object(appmod, "_schedule_routes_refresh"):
            response = await appmod.ext_set_config(_Request())
        self.assertEqual(response["code"], 0)
        set_enabled.assert_called_once_with("r", True)
        self.assertTrue(save.call_args.args[0]["sources"][0]["enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
