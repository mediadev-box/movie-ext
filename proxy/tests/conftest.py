"""pytest 公共夹具：把 proxy 目录加入 sys.path，并提供“假红果内核”。

测试全程不访问网络：所有 HTTP 都由 FakeKernel 替代，因此这些用例可以在
离线/CI 环境直接跑。异步用例统一走 ``run()``（asyncio.run），不额外依赖
pytest-asyncio，保持插件自带的测试基线零新增依赖。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

HERE = Path(__file__).resolve().parent
PROXY = HERE.parent
if str(PROXY) not in sys.path:
    sys.path.insert(0, str(PROXY))

import hongguo as hg  # noqa: E402  - 必须在 sys.path 注入之后导入


def run(coro):
    """同步跑协程（避免 pytest-asyncio 依赖）。"""
    return asyncio.run(coro)


def make_settings(**overrides) -> hg.HgSettings:
    base = {
        "hongguo_enabled": True,
        "hongguo_host": "127.0.0.1",
        "hongguo_port": 8788,
        "hongguo_throttle_ms": 0,
        "hongguo_retry_backoff": 0,
        "hongguo_attempts": 1,
        "hongguo_cache_ttl": 0,
        "hongguo_search_limit": 5,
    }
    base.update(overrides)
    return hg.load_settings(base)


class FakeKernel:
    """按路径返回预设响应的假内核，同时记录每次调用。"""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []
        self.fail_times = 0
        self.fail_exc = RuntimeError("connection refused")

    # -- 装配 ---------------------------------------------------------
    def route(self, path, value):
        self.routes[path] = value
        return self

    # -- 传输 ---------------------------------------------------------
    async def __call__(self, method, url, *, params=None, json_body=None,
                       headers=None, timeout=None):
        parsed = urlsplit(url)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.calls.append({
            "method": method,
            "path": parsed.path,
            "query": query,
            "headers": dict(headers or {}),
            "json": json_body,
            "timeout": timeout,
        })
        if self.fail_times > 0:
            self.fail_times -= 1
            raise self.fail_exc
        value = self.routes.get(parsed.path)
        if callable(value):
            value = value(self, parsed, query)
        if value is None:
            return 404, b'{"code":404,"msg":"not found"}'
        if isinstance(value, tuple):
            status, body = value
        else:
            status, body = 200, value
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        return status, body or b""

    # -- 断言辅助 -----------------------------------------------------
    def paths(self):
        return [c["path"] for c in self.calls]

    def query_of(self, index):
        return self.calls[index]["query"]

    def count(self, path):
        return sum(1 for c in self.calls if c["path"] == path)


SERIES_RAW = {
    "series_id": "7301234567890123456",
    "title": "闪婚后，傅爷他每天都在吃醋",
    "cover": ("https://reading-sign.fqnovelpic.com/novel-pic/abc123"
              "~tplv-resize:225:300.webp?x-expires=1999999999&x-signature=deadbeef"),
    "overview": "先婚后爱的都市甜宠短剧。",
    "total": 3,
    "genre": "短剧",
    "tags": ["甜宠", "先婚后爱"],
    "score": "8.6",
    "year": "2024",
    "author": "某某",
    "area": "中国大陆",
}

EPISODES_PAYLOAD = {
    "code": 0,
    "data": {
        "series_id": SERIES_RAW["series_id"],
        "title": SERIES_RAW["title"],
        "total": 3,
        "list": [
            {"episode": 2, "title": "第2集", "vid": "v2", "duration": 95},
            {"episode": 1, "title": "第1集", "vid": "v1", "duration": 92},
            {"episode": 2, "title": "第2集(重复)", "vid": "v2"},
        ],
    },
}


def series_brief() -> dict:
    return hg.series_from_raw(SERIES_RAW).to_brief()


@pytest.fixture()
def kernel() -> FakeKernel:
    return FakeKernel({
        "/health": {"ok": True},
        "/api-key": {"key": "local-key"},
        "/search": {"code": 0, "data": {"list": [SERIES_RAW], "total": 1}},
        "/rank": {"code": 0, "data": {"list": [SERIES_RAW]}},
        "/latest": {"code": 0, "data": {"list": [SERIES_RAW]}},
        "/episodes": EPISODES_PAYLOAD,
        "/seasons": {"code": 0, "data": {"list": []}},
        "/play": {"code": 0, "data": {"vid": "v1", "url": "https://cdn/x.m3u8",
                                      "quality": "1080p"}},
    })


@pytest.fixture()
def client(kernel) -> hg.HongguoClient:
    return hg.HongguoClient(make_settings(), transport=kernel)
