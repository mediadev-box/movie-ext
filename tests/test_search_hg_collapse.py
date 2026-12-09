"""搜索结果里红果多季的合并：同一部剧只占一格。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import app as appmod


def hg_card(sid: str, title: str, eps: int) -> dict:
    return {"guid": f"hg:s{sid}", "title": title, "type": "TV",
            "number_of_episodes": eps, "can_play": 1}


def three_seasons() -> list[dict]:
    return [hg_card("7703063103029644350", "诡异入侵，当值者异闻录", 117),
            hg_card("7708716865396165657", "诡异入侵，当值者异闻录第二季", 125),
            hg_card("7712434508972182590", "诡异入侵，当值者异闻录第三季", 100)]


def test_collapse_keeps_first_season():
    """三季收成一条，留季号最小的一季（详情页再出三张季卡）。"""
    out = appmod._collapse_hg_cards(three_seasons(), "诡异入侵")
    assert len(out) == 1
    assert out[0]["guid"] == "hg:s7703063103029644350"


def test_explicit_season_query_keeps_all():
    """用户明确搜「第X季」时不能合并，否则想找的那一季被藏掉。"""
    out = appmod._collapse_hg_cards(three_seasons(), "诡异入侵 第三季")
    assert len(out) == 3


def test_non_hg_cards_keep_order_and_count():
    """只收红果，在线条目与顺序原样保留。"""
    cards = [{"guid": "on_a", "title": "别的片"},
             *three_seasons(),
             {"guid": "on_b", "title": "另一部"}]
    out = appmod._collapse_hg_cards(cards, "诡异入侵")
    assert [c["guid"] for c in out] == ["on_a", "hg:s7703063103029644350", "on_b"]


def test_single_hg_card_untouched():
    out = appmod._collapse_hg_cards([hg_card("1", "某剧", 10)], "某剧")
    assert len(out) == 1


def online_card(guid: str, title: str) -> dict:
    return {"guid": guid, "title": title, "type": "Directory", "can_play": 0}


def seasons_online() -> list[dict]:
    return [online_card("a1", "【在线】入侵第三季 ·已完结"),
            online_card("a2", "【在线】入侵第二季 ·已完结"),
            online_card("a3", "【在线】入侵第一季 ·已完结"),
            online_card("b1", "【在线】入侵异次元 ·HD中字"),
            online_card("b2", "【在线】入侵异次元2 ·HD中字"),
            online_card("b3", "【在线】入侵异次元3 ·HD中字")]


def test_online_seasons_collapse_to_one_card():
    """同一部剧的第X季收成一格，标题回整部剧名；系列续作不动。"""
    out = appmod._collapse_online_seasons(seasons_online(), "入侵")
    guids = [c["guid"] for c in out]
    assert guids == ["a3", "b1", "b2", "b3"]
    assert out[0]["title"] == "【在线】入侵"


def test_hongguo_wins_over_online_copy():
    """同一部短剧红果有、资源站也重发了一条：只留红果，在线副本收起。"""
    cards = [online_card("m1", "【在线】诡异入侵，当值者异闻录第三季 ·全集"),
             hg_card("7703063103029644350", "诡异入侵，当值者异闻录", 117)]
    out = appmod._collapse_online_seasons(cards, "诡异入侵")
    assert [c["guid"] for c in out] == ["hg:s7703063103029644350"]


def test_seasonless_card_absorbs_season_card():
    """「入侵」与「入侵第三季」也归同一部剧：留整部剧那条，第三季进目录。"""
    cards = [online_card("s3", "【在线】入侵第三季 ·已完结"),
             online_card("s0", "【在线】入侵 ·已完结")]
    out = appmod._collapse_online_seasons(cards, "入侵")
    assert [c["guid"] for c in out] == ["s0"]
    assert out[0]["title"] == "【在线】入侵"


def test_online_seasons_not_collapsed_when_season_asked():
    out = appmod._collapse_online_seasons(seasons_online(), "入侵第三季")
    assert len(out) == 6


def test_online_seasons_leaves_single_season_alone():
    cards = [online_card("a1", "【在线】恐怖间谍第一季 ·已完结"),
             online_card("c1", "【在线】恐怖大妈 ·HD中字")]
    assert appmod._collapse_online_seasons(cards, "恐怖") == cards


def test_season_siblings_finds_other_seasons(monkeypatch):
    """目录里认得出同系列其他季（按「第X季」写法，跨年份也算同一部剧）。"""
    mine = {"guid": "a3", "title": "入侵第一季", "type": "TV"}
    titles = {"a3": mine,
              "a2": {"guid": "a2", "title": "入侵第二季", "type": "TV"},
              "a1": {"guid": "a1", "title": "入侵第三季", "type": "TV"},
              "b1": {"guid": "b1", "title": "入侵异次元2", "type": "Movie"}}
    monkeypatch.setattr(appmod.store, "_titles", titles, raising=False)
    out = appmod._season_siblings(mine)
    assert [b["guid"] for b in out] == ["a2", "a1"]
    assert appmod._season_siblings({"guid": "b1", "title": "入侵异次元2"}) == []


def test_season_siblings_from_seasonless_base(monkeypatch):
    """整部剧条目也要能找到「它+第X季」的兄弟，第三季才回得来。"""
    mine = {"guid": "s0", "title": "入侵", "type": "TV"}
    titles = {"s0": mine,
              "s3": {"guid": "s3", "title": "入侵第三季", "type": "TV"},
              "x1": {"guid": "x1", "title": "入侵者的夜", "type": "Movie"}}
    monkeypatch.setattr(appmod.store, "_titles", titles, raising=False)
    assert [b["guid"] for b in appmod._season_siblings(mine)] == ["s3"]

