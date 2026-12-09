"""drpy2 本地文件导入与当前节点选择器回归。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import drpy


class ScriptTextImportTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.sub = root / "sub"
        self.reg = self.sub / "remote_sites.json"
        self.patches = [patch.object(drpy, "_SUB_DIR", str(self.sub)),
                        patch.object(drpy, "_SUB_REG", str(self.reg))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.td.cleanup()

    def test_import_deduplicates_and_reads_title(self):
        text = "/* 注释 */\nvar rule = {title:'独播库',host:'https://www.dbku.tv'};"
        first = drpy.import_script_text(text)
        self.assertEqual(first["added"], 1)
        self.assertEqual(first["name"], "独播库")
        second = drpy.import_script_text(text)
        self.assertEqual(second["added"], 0)
        self.assertEqual(second["updated"], 1)
        sources = drpy.remote_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["name"], "独播库")
        self.assertTrue(os.path.exists(drpy._script_path(first["key"])))
        self.assertTrue(first["key"].startswith("r"))

    def test_invalid_script_rejected(self):
        for text in ("", "console.log('not a rule')"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    drpy.import_script_text(text)

    def test_oversize_script_rejected(self):
        with self.assertRaisesRegex(ValueError, "2MB"):
            drpy.import_script_text("var rule={};" + " " * (2 * 1024 * 1024))


class SelectorSelfMatchTests(unittest.TestCase):
    def test_anchor_href_uses_current_node(self):
        root = Path(__file__).resolve().parents[1]
        asset = root / "proxy" / "assets" / "drpy"
        node = next((p for p in ("/var/apps/nodejs_v24/target/bin/node",
                                 "/usr/local/bin/node", "node")
                     if Path(p).exists() or p == "node"), "node")
        script = r'''
import { initSelectors, makePdfa, makePdfh, makePd } from "node:module";
'''
        # 用动态 import 避免把资产路径写进脚本语法；输出只含最终 URL。
        script = f'''
const sel = await import({json.dumps((asset / 'selectors.mjs').as_uri())});
await sel.initSelectors();
const pdfa = sel.makePdfa(), pdfh = sel.makePdfh(), pd = sel.makePd(pdfh);
const html = '<div id="playlist1"><ul><li><a href="/vodplay/4570-1-1.html">第1集</a></li></ul></div>';
const items = pdfa(html, '#playlist1 li a');
process.stdout.write(pd(items[0], 'a&&href', 'https://www.dbku.tv/voddetail/4570.html'));
'''
        r = subprocess.run([node, "--input-type=module", "-e", script],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertEqual(r.stdout.strip(),
                         "https://www.dbku.tv/vodplay/4570-1-1.html")


if __name__ == "__main__":
    unittest.main()
