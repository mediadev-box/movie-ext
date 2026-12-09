"""兼容层 UI 托管。

前端产物目录：``proxy/mpcompat/ui_dist``（由 ``web/`` 子工程构建后拷入）。
未构建时返回一张说明页，而不是 404，便于在 fpk 界面里直接看出缺哪一步。
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from . import paths

router = APIRouter(tags=["mpcompat-ui"])

_PLACEHOLDER = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>影视扩展 · 插件与工作流</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
  background:#121212;color:#e6e6e6;font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
  .box{{max-width:680px;padding:32px 36px;border:1px solid #2c2c2c;border-radius:14px;background:#1b1b1b}}
  h1{{margin:0 0 6px;font-size:19px;font-weight:600}}
  p{{margin:10px 0;color:#a8a8a8}}
  code{{background:#2a2a2a;padding:1px 6px;border-radius:5px;color:#8fd3ff;font-size:13px}}
  ul{{margin:8px 0 0 18px;padding:0;color:#a8a8a8}}
</style></head><body><div class="box">
<h1>插件与工作流前端尚未构建</h1>
<p>后端兼容层已就绪，API 可用：<code>{api}</code></p>
<p>前端产物目录为空：<code>{dist}</code></p>
<ul>
  <li>在 <code>web/</code> 下执行 <code>npm install</code></li>
  <li>执行 <code>npm run build</code>，产物拷到 <code>proxy/mpcompat/ui_dist</code></li>
  <li>重新进入本页即可看到插件管理与工作流</li>
</ul>
</div></body></html>
"""


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def ui_index(request: Request) -> HTMLResponse:
    dist = paths.UI_DIST_DIR
    index = dist / "index.html"
    if index.is_file():
        try:
            return HTMLResponse(index.read_text(encoding="utf-8"))
        except OSError:
            pass
    from . import API_PREFIX
    return HTMLResponse(_PLACEHOLDER.format(api=API_PREFIX, dist=str(dist)))
