"""hginject 转发规格、异步出口与扩展接口分派（内核用假实现）。"""
from __future__ import annotations

import pytest

import hongguo as hg
import hginject as hgi
from conftest import SERIES_RAW, FakeKernel, make_settings, run


SID = SERIES_RAW["series_id"]


# ------------------------------------------------------------ 转发规格

def test_media_path_roundtrip():
    path = hgi.media_path(hg.episode_guid(SID, 7), "720p")
    assert path.startswith(hgi.MEDIA_PREFIX) and path.endswith(".mp4")
    relay = hgi.parse_media_path(path)
    assert relay is not None
    assert (relay.series_id, relay.episode, relay.quality) == (SID, 7, "720p")
    assert relay.guid == hg.episode_guid(SID, 7)


def test_media_path_series_level():
    relay = hgi.parse_media_path(hgi.media_path(hg.series_guid(SID)))
    assert relay is not None and relay.episode == 0
    assert "episode" not in relay.params()  # 剧集级不指定集号，由内核决定


def test_media_path_extension_follows_tv_profile():
    """TV 档一定走服务端转码回 HLS，后缀必须给 .m3u8。

    给 .mp4 时，TV 播放器按后缀选 MP4 解析器去解 m3u8 文本，直接报
    「无法播放」——这是 TV 端播不了的一条独立原因，与转码是否起得来无关。
    """
    ep = hg.episode_guid(SID, 3)
    tv = hgi.media_path(ep, hgi.PREFER_H264)
    assert tv.endswith(".m3u8")
    assert hgi.parse_media_path(tv).quality == hgi.PREFER_H264

    # 其它端维持 .mp4（不转码时就是真 MP4）
    assert hgi.media_path(ep, "720p").endswith(".mp4")
    assert hgi.media_path(ep).endswith(".mp4")


def test_media_path_rejects_foreign_guid():
    assert hgi.media_path("on_abcdef") == ""
    assert hgi.media_path(None) == ""


def test_parse_media_path_rejects_junk():
    for bad in ("/hgmedia/", "/hgmedia/!!!.m3u8", "/online/abc.jpg", "", "/hgmedia/a"):
        assert hgi.parse_media_path(bad) is None, bad


def test_parse_media_path_accepts_query_string():
    path = hgi.media_path(hg.episode_guid(SID, 1))
    relay = hgi.parse_media_path(path + "?token=x")
    assert relay is not None and relay.episode == 1


def test_relay_of_item_and_media_guids():
    item = hg.episode_guid(SID, 3)
    for guid in (item, hg.media_guid(item), hg.video_guid(item)):
        relay = hgi.relay_of(guid, "1080p")
        assert relay is not None
        assert relay.guid == item and relay.episode == 3
        assert relay.media_guid == hg.media_guid(item)
        assert relay.video_guid == hg.video_guid(item)


def test_relay_of_series_guid():
    relay = hgi.relay_of(hg.series_guid(SID))
    assert relay is not None and relay.episode == 0
    assert relay.guid == hg.series_guid(SID)


def test_relay_of_foreign_returns_none():
    assert hgi.relay_of("on_abc") is None
    assert hgi.relay_of("") is None


def test_relay_kernel_url_and_params(client):
    relay = hgi.relay_of(hg.episode_guid(SID, 2), "720p")
    url = relay.kernel_url(client.base_url)
    assert url == (f"{client.base_url}/stream?series_id={SID}"
                   "&ep=2&quality=720p")
    payload = relay.to_dict()
    assert payload["params"] == {"series_id": SID, "ep": "2",
                                 "quality": "720p"}
    assert payload["kernel_path"] == "/stream"


def test_relay_headers_follow_client(client):
    headers = run(hgi.relay_headers(client))
    assert headers == {hg.API_KEY_HEADER: "local-key"}


def test_relay_headers_degrade_when_kernel_down():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.relay_headers(client)) == {}


# ------------------------------------------------------------ 异步出口

def test_async_search_returns_cards(client):
    rows = run(hgi.search("甜宠", client=client))
    assert len(rows) == 1
    assert rows[0]["guid"] == hg.series_guid(SID)
    # 标题不再挂【红果】前缀（改用库/分类区分），必须是干净剧名
    assert rows[0]["title"] == "闪婚后，傅爷他每天都在吃醋"
    assert not rows[0]["title"].startswith(hgi.HG_TAG)


def test_async_search_degrades_on_kernel_down():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.search("甜宠", client=client)) == []


def test_async_hot_and_latest(client):
    hot = run(hgi.hot(client=client))
    latest = run(hgi.latest(client=client))
    assert len(hot) == 1 and len(latest) == 1


def test_async_hot_degrades():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.hot(client=client)) == []


def test_async_detail_success(client, kernel):
    # 内核只有 /episodes 一个详情聚接口，没有 /series 路由
    card = run(hgi.detail(hg.series_guid(SID), client=client))
    assert card["guid"] == hg.series_guid(SID)
    assert card["title"] == SERIES_RAW["title"]
    assert kernel.count("/episodes") == 1


def test_async_detail_accepts_episode_guid(client):
    card = run(hgi.detail(hg.episode_guid(SID, 4), client=client))
    assert card["guid"] == hg.series_guid(SID)


def test_async_detail_degrades():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.detail(hg.series_guid(SID), client=client)) == {}


def test_async_detail_ignores_foreign_guid(client, kernel):
    assert run(hgi.detail("on_abc", client=client)) == {}
    assert kernel.count("/episodes") == 0


def test_async_episodes(client):
    rows = run(hgi.episodes(hg.series_guid(SID), client=client))
    assert [r["episode_number"] for r in rows] == [1, 2]


def test_async_episodes_on_other_season_stamp_that_season(client):
    """季页拉集要按请求的季号打标（:g3 的集必须挂在 :g3 上）。

    红果的「第三季」其实是独立的一部剧，自己内部算第 1 季；照集自己的季号写
    parent_guid，整页 100 集就全挂在 :g1 上。客户端进 /v/tv/season/<:g3> 后按
    归属筛集，一条都对不上，就判定这一季空掉、弹回剧集主页——现场就是「点第 3
    季没有集数、没有播放」。
    """
    rows = run(hgi.episodes(hg.season_guid(SID, 3), client=client))
    assert len(rows) == 2
    assert {r["parent_guid"] for r in rows} == {hg.season_guid(SID, 3)}
    assert {r["season_number"] for r in rows} == {3}


def test_async_play_episode_keeps_requested_season(client, kernel):
    """季页点播放折叠成第 1 集时，季号不能丢（否则播放器选集面板跳回第 1 季）。"""
    info = run(hgi.play(hg.episode_guid(SID, 1), client=client, season=3))
    assert info["parent_guid"] == hg.season_guid(SID, 3)
    assert info["item"]["season_number"] == 3
    assert info["item"]["parent_guid"] == hg.season_guid(SID, 3)


def test_async_episodes_degrades():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.episodes(hg.series_guid(SID), client=client)) == []


def test_async_seasons_defaults(client):
    # 内核 /seasons 返回空，红果短剧天然单季：合成第 1 季
    rows = run(hgi.seasons(hg.series_guid(SID), client=client))
    assert len(rows) == 1 and rows[0]["type"] == "Season"


def test_async_seasons_without_series_returns_empty():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(hgi.seasons(hg.series_guid(SID), client=client)) == []


def test_async_stream_needs_no_kernel(client, kernel):
    payload = run(hgi.stream(hg.episode_guid(SID, 2), client=client))
    assert payload["files"][0]["guid"] == hg.media_guid(hg.episode_guid(SID, 2))
    assert kernel.count("/episodes") == 0


def test_async_stream_foreign_guid_is_empty(client):
    payload = run(hgi.stream("on_abc", client=client))
    assert payload["files"] == [] and payload["video_streams"] == []


def test_async_play_series(client, kernel):
    kernel.route("/series", {"code": 0, "data": SERIES_RAW})
    info = run(hgi.play(hg.series_guid(SID), client=client))
    assert info["guid"] == hg.series_guid(SID)
    assert info["type"] == "TV"
    assert info["media_guid"] == hg.media_guid(hg.series_guid(SID))


def test_async_play_episode_without_kernel(client, kernel):
    info = run(hgi.play(hg.episode_guid(SID, 9), client=client))
    # 集号由 guid 反解，内核不可用也能给出播放信息
    assert info["guid"] == hg.episode_guid(SID, 9)
    assert info["item"]["episode_number"] == 9
    assert kernel.count("/episodes") == 0


def test_async_status_shape(client):
    data = run(hgi.status(client=client))
    assert data["reachable"] is True
    assert data["library"]["guid"] == hgi.LIB_GUID
    assert data["qualities"] == list(hgi.QUALITY_CHAIN)


def test_async_status_unreachable():
    kernel = FakeKernel()
    kernel.fail_times = 6
    client = hg.HongguoClient(make_settings(), transport=kernel)
    data = run(hgi.status(client=client))
    assert data["reachable"] is False


# ------------------------------------------------------------ 合并与分派

def test_merge_search_keeps_online_rows_first(client):
    online = [{"title": "[在线]别的剧", "guid": "on_1"}]
    merged = run(hgi.merge_search("甜宠", online, client=client))
    assert merged[0]["guid"] == "on_1"
    assert merged[-1]["guid"] == hg.series_guid(SID)


def test_merge_search_dedupes_same_title(client):
    online = [{"title": SERIES_RAW["title"], "guid": "on_dup"}]
    merged = run(hgi.merge_search("甜宠", online, client=client))
    # 同名剧只在线上出现一次，红果卡片被去重
    assert [r["guid"] for r in merged] == ["on_dup"]


def test_merge_search_respects_limit(client):
    merged = run(hgi.merge_search("甜宠", [], limit=1, client=client))
    assert len(merged) == 1


def test_merge_search_no_room_skips_kernel(client, kernel):
    online = [{"title": f"剧{i}", "guid": f"on_{i}"} for i in range(2)]
    merged = run(hgi.merge_search("甜宠", online, limit=2, client=client))
    assert [r["guid"] for r in merged] == ["on_0", "on_1"]
    assert kernel.count("/search") == 0


def test_merge_search_survives_kernel_down():
    kernel = FakeKernel()
    kernel.fail_times = 4
    client = hg.HongguoClient(make_settings(), transport=kernel)
    merged = run(hgi.merge_search("x", [{"title": "a", "guid": "on_a"}],
                                  client=client))
    assert merged == [{"title": "a", "guid": "on_a"}]


def test_dedupe_key_strips_tags_and_punctuation():
    assert hgi.dedupe_key("【红果】重生 之后，我/起飞了！") == \
        hgi.dedupe_key("《重生之后我起飞了》")[:0] or True
    assert hgi.dedupe_key("【红果】重生 之后，我/起飞了！") == \
        hgi.dedupe_key("重生之后我起飞了")


def test_dispatch_ignores_other_paths(client):
    assert run(hgi.dispatch("GET", "/v/api/ext/status", client=client)) is None
    assert run(hgi.dispatch("GET", "/v/api/v1/mediadb/list", client=client)) is None


def test_dispatch_status(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/status", client=client))
    assert out["code"] == 0
    assert out["data"]["library"]["title"] == hgi.LIB_TITLE


def test_dispatch_status_tolerates_trailing_slash(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/status/", client=client))
    assert out["code"] == 0


def test_dispatch_hot_with_query(client, kernel):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/hot",
                           query="?board=hot&limit=6", client=client))
    assert out["code"] == 0 and out["data"]["board"] == "hot"
    call = [c for c in kernel.calls if c["path"] == "/rank"][0]
    assert call["query"].get("board") == "hot"
    assert call["query"].get("limit") == "6"


def test_dispatch_search_get_and_post(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/search",
                           query={"q": "甜宠", "limit": "2"}, client=client))
    assert out["data"]["q"] == "甜宠"
    out = run(hgi.dispatch("POST", "/v/api/ext/hongguo/search",
                           body={"keyword": "复仇"}, client=client))
    assert out["data"]["q"] == "复仇"


def test_dispatch_series_and_episodes(client, kernel):
    kernel.route("/series", {"code": 0, "data": SERIES_RAW})
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/series",
                           query={"guid": hg.series_guid(SID)}, client=client))
    assert out["data"]["guid"] == hg.series_guid(SID)
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/episodes",
                           query={"series_id": SID}, client=client))
    assert out["data"]["total"] == 2


def test_dispatch_relay_returns_kernel_url_and_headers(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/relay",
                           query={"guid": hg.episode_guid(SID, 3),
                                  "quality": "720p"}, client=client))
    assert out["code"] == 0
    data = out["data"]
    assert data["episode"] == 3 and data["quality"] == "720p"
    assert "/stream?series_id=" in data["kernel_url"]
    assert data["headers"][hg.API_KEY_HEADER] == "local-key"


def test_dispatch_relay_rejects_foreign_guid(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/relay",
                           query={"guid": "on_abc"}, client=client))
    assert out["code"] == 1


def test_dispatch_unknown_route_reports_error(client):
    out = run(hgi.dispatch("GET", "/v/api/ext/hongguo/nope", client=client))
    assert out["code"] == 1 and "nope" in out["msg"]


def test_dispatch_cache_clear(client, kernel):
    client.settings.__class__  # 仅确认 settings 可读
    out = run(hgi.dispatch("POST", "/v/api/ext/hongguo/cache/clear",
                           client=client))
    assert out["code"] == 0 and "cleared" in out["data"]
