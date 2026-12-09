"""红果简拼搜索：《反相之地》用 fx / fxzd / Fxzd 都要命中，且命中即出。

回归的是线上真实故障：内核冷查询单页 5~7 秒、一页 40 条，旧实现把 6 页结果
攒到最后再返回，只要有一页超时，整段结果（包括第一页就命中的目标片）全部
丢弃，于是 fxzd 返回 0 条。
"""
from __future__ import annotations

import json

import pytest

import hginject as hgi
import hongguo as hg
from conftest import FakeKernel, make_settings, run

FXDZ = "反相之地"
SID = "7674630261790739481"


def _series_row(sid: str, title: str) -> dict:
    return {"series_id": sid, "title": title, "cover": "", "total": 11,
            "score": "8.3", "genre": "短剧"}


def _page(rows: list[dict], has_more: bool = True, next_offset: int = 40) -> dict:
    # 与内核 /search/page 的真实返回体一致
    return {"query": "x", "count": len(rows), "results": rows,
            "has_more": has_more, "next_offset": next_offset}


@pytest.fixture(autouse=True)
def clean_index(tmp_path, monkeypatch):
    monkeypatch.setattr(hgi, "_PY_PATH", tmp_path / "hg_pinyin.json", raising=False)
    with hgi._PY_LOCK:
        hgi._PY_CARDS.clear()
        hgi._PY_KEYS.clear()
        hgi._PY_STATE.update(loaded=False, dirty=0, saved=0.0)
    hgi._PY_SCAN.clear()
    yield


def _client(kernel: FakeKernel) -> hg.HongguoClient:
    return hg.HongguoClient(make_settings(), transport=kernel)


def test_first_page_exact_hit_returns_immediately():
    """fxzd 第一页就是《反相之地》：必须返回，且不再翻第二页。"""
    kernel = FakeKernel({
        "/search/page": _page([_series_row(SID, FXDZ)], has_more=True, next_offset=40),
    })
    cards = run(hgi.search_initials("fxzd", limit=12, client=_client(kernel)))
    assert [c["title"] for c in cards] == [FXDZ]
    assert kernel.count("/search/page") == 1


def test_case_insensitive_fxzd():
    kernel = FakeKernel({"/search/page": _page([_series_row(SID, FXDZ)])})
    cards = run(hgi.search_initials("Fxzd", limit=12, client=_client(kernel)))
    assert cards and cards[0]["title"] == FXDZ


def test_indexed_title_hits_without_any_network():
    """中文搜索见过一次之后，fx / fx / FX 都必须零网络瞬时命中。"""
    hgi.note_cards([{"guid": hg.series_guid(SID), "title": FXDZ,
                     "poster": "", "number_of_episodes": 11, "type": "TV"}])
    kernel = FakeKernel({})
    for q in ("fx", "Fx", "FX", "fxzd", "Fxzd"):
        cards = run(hgi.search_initials(q, limit=12, client=_client(kernel)))
        assert any(c["title"] == FXDZ for c in cards), q
    assert kernel.calls == []


def test_failed_later_page_keeps_first_page_hits():
    """第二页超时不能把第一页的命中丢掉（旧实现的根因）。"""
    calls = {"n": 0}

    def route(_kernel, _parsed, _query):
        calls["n"] += 1
        if calls["n"] == 1:
            # 前缀命中但不是精确命中：会继续翻页
            return _page([_series_row(SID, FXDZ)], has_more=True, next_offset=40)
        raise RuntimeError("upstream timeout")

    kernel = FakeKernel({"/search/page": route})
    cards = run(hgi.search_initials("fx", limit=12, client=_client(kernel)))
    assert any(c["title"] == FXDZ for c in cards)
    assert calls["n"] >= 2


def test_index_persists_to_disk(tmp_path):
    hgi.note_cards([{"guid": hg.series_guid(SID), "title": FXDZ, "type": "TV"}])
    hgi._py_save(force=True)
    raw = json.loads((tmp_path / "hg_pinyin.json").read_text("utf-8"))
    assert raw["cards"][0]["title"] == FXDZ
    # 模拟进程重启：清空内存后重新从磁盘加载
    with hgi._PY_LOCK:
        hgi._PY_CARDS.clear()
        hgi._PY_KEYS.clear()
        hgi._PY_STATE.update(loaded=False, dirty=0, saved=0.0)
    assert any(c["title"] == FXDZ for c in hgi.pinyin_cards("fx", limit=5))
