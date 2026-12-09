"""mpcompat 的 HTTP 抓取底座（P1）。

只服务兼容层的动作节点（RSS / 直链下载 / 插件包获取），与播放、搜索、
海报链路完全隔离：

* 一律 ``trust_env=False``，不读系统代理，避免误伤用户网络环境；
* 可选复用主程序「订阅资源代理」配置（自 ``config`` 惰性读取，读不到就直连）；
* 任何异常都由调用方翻译成动作失败信息，模块本身不抛出网络之外的副作用。
"""

from __future__ import annotations

from typing import Optional

import httpx

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
DEFAULT_TIMEOUT = 20.0
MAX_BYTES = 200 * 1024 * 1024  # 单文件上限 200MB，防止动作节点被巨型直链拖死


def subscription_proxy() -> str:
    """复用主程序的订阅代理配置；读不到（或端口异常）一律直连。"""
    try:
        import config  # 延迟导入：兼容层不参与启动期依赖

        return str(config.config.get().get("subscription_proxy") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _proxy_kwargs(px: str) -> dict:
    if not px:
        return {}
    try:
        httpx.Client(trust_env=False, proxy=px)
        return {"proxy": px}
    except TypeError:
        return {"proxies": px}


def _headers(extra: Optional[dict] = None) -> dict:
    h = {"User-Agent": _UA, "Accept": "*/*"}
    if extra:
        h.update({str(k): str(v) for k, v in extra.items() if v is not None})
    return h


def fetch_text(url: str, *, proxy: str | None = None,
               timeout: float = DEFAULT_TIMEOUT,
               headers: Optional[dict] = None) -> str:
    """抓取文本（RSS / Atom / JSON），返回解码后的字符串。"""
    px = proxy if proxy is not None else subscription_proxy()
    with httpx.Client(trust_env=False, verify=False, follow_redirects=True,
                      timeout=httpx.Timeout(timeout, connect=10.0),
                      **_proxy_kwargs(px)) as cli:
        r = cli.get(url, headers=_headers(headers))
        r.raise_for_status()
        raw = r.content
    if len(raw) > MAX_BYTES:
        raise ValueError(f"响应超过 {MAX_BYTES // (1024 * 1024)}MB 上限")
    encoding = "utf-8"
    ctype = ""
    try:
        ctype = (r.headers.get("content-type") or "").lower()
    except Exception:  # noqa: BLE001
        ctype = ""
    if "charset=" in ctype:
        encoding = ctype.split("charset=")[-1].split(";")[0].strip() or "utf-8"
    for candidate in (encoding, "utf-8", "gb18030"):
        try:
            return raw.decode(candidate, errors="strict")
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def download_to(url: str, dest_path, *, proxy: str | None = None,
                timeout: float = 60.0, progress=None) -> dict:
    """流式下载到 ``dest_path``，返回 {path, bytes}。超过上限立即中止。"""
    px = proxy if proxy is not None else subscription_proxy()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_path.with_suffix(dest_path.suffix + ".part")
    total = 0
    with httpx.Client(trust_env=False, verify=False, follow_redirects=True,
                      timeout=httpx.Timeout(timeout, connect=15.0),
                      **_proxy_kwargs(px)) as cli:
        with cli.stream("GET", url, headers=_headers()) as r:
            r.raise_for_status()
            with open(tmp, "wb") as fh:
                for chunk in r.iter_bytes(64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError("下载内容超过 200MB 上限，已中止")
                    fh.write(chunk)
                    if progress:
                        progress(total)
    tmp.replace(dest_path)
    return {"path": str(dest_path), "bytes": total}


def fetch_bytes(url: str, *, proxy: str | None = None,
                timeout: float = 30.0, limit: int = 50 * 1024 * 1024) -> bytes:
    px = proxy if proxy is not None else subscription_proxy()
    with httpx.Client(trust_env=False, verify=False, follow_redirects=True,
                      timeout=httpx.Timeout(timeout, connect=10.0),
                      **_proxy_kwargs(px)) as cli:
        r = cli.get(url, headers=_headers())
        r.raise_for_status()
        blob = r.content
    if len(blob) > limit:
        raise ValueError("响应超过上限")
    return blob
