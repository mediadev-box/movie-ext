"""管理台前端脚本的语法体检。

为什么单独有这一条：1.4.92 里我在「转码分片」那行把 `</div>` 写进了三元
表达式内部，少了一个 `+'` 拼接，结果整段 <script> 解析失败 —— 页面照样能
打开（HTML 是服务端渲染的），但所有数据都停在「读取中 / —」，看起来就像
「后台整个挂了」。后端测试全绿也发现不了这类问题，必须真的交给 JS 引擎。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import admin_ui  # noqa: E402


def _script_blocks() -> list[str]:
    src = (ROOT / "admin_ui.py").read_text(encoding="utf-8")
    return re.findall(r"<script[^>]*>(.*?)</script>", src, re.S)


@pytest.mark.skipif(not shutil.which("node"), reason="本机没有 node，跳过 JS 语法校验")
def test_admin_scripts_parse():
    blocks = [b for b in _script_blocks() if b.strip()]
    assert blocks, "没抽到任何 <script>，提取逻辑失效了"
    for i, body in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(body)
            path = fh.name
        try:
            r = subprocess.run(["node", "--check", path],
                               capture_output=True, text=True)
            assert r.returncode == 0, f"第 {i} 段 <script> 语法错误：\n{r.stderr[:1200]}"
        finally:
            Path(path).unlink(missing_ok=True)


def test_admin_html_has_no_stray_ternary_quote():
    """兜底（没有 node 的环境也能跑）：三元表达式里不许夹裸 </div>。"""
    src = (ROOT / "admin_ui.py").read_text(encoding="utf-8")
    bad = re.findall(r":\s*'[^']*'\)</div>", src)
    assert not bad, f"疑似少了 +'' 拼接：{bad[:2]}"
