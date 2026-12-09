"""hongguo 模块：内核返回体解析与 HTTP 客户端行为（全部走假内核）。"""
from __future__ import annotations

import pytest

import hongguo as hg
from conftest import EPISODES_PAYLOAD, SERIES_RAW, FakeKernel, make_settings, run


# ------------------------------------------------------------ 响应体解析

def test_series_from_raw_camel_case_keys():
    row = {
        "seriesId": "8888",
        "name": "  重生之我在飞牛当运维  ",
        "img": "https://cdn.example.com/p.jpg",
        "desc": "简介",
        "episode_count": 42,
        "category": "短剧",
        "vote_average": 8.1,
        "publish_year": 2025,
    }
    series = hg.series_from_raw(row)
    assert series.series_id == "8888"
    assert series.title == "重生之我在飞牛当运维"
    assert series.cover == "https://cdn.example.com/p.jpg"
    assert series.overview == "简介"
    assert series.episodes == 42
    assert series.score == "8.1"
    assert series.year == "2025"
    assert series.guid == "hg:s8888"


def test_series_from_raw_requires_id():
    with pytest.raises(ValueError):
        hg.series_from_raw({"title": "无 id"})


def test_series_from_raw_detects_comic():
    assert hg.series_from_raw({"series_id": "1", "genre": "漫剧"}).is_comic is True
    assert hg.series_from_raw({"series_id": "1", "genre": "短剧"}).is_comic is False


def test_series_from_raw_tags_string_split():
    series = hg.series_from_raw({"series_id": "1", "tags": "甜宠/复仇|逆袭"})
    assert series.tags == ("甜宠", "复仇", "逆袭")


def test_series_to_brief_is_self_contained():
    brief = hg.series_from_raw(SERIES_RAW).to_brief()
    assert brief["guid"] == hg.series_guid(SERIES_RAW["series_id"])
    assert brief["locator"] == {"kind": "hongguo",
                               "series_id": SERIES_RAW["series_id"]}
    # 封面已归一化：不再是签名 HEIC
    assert "fqnovelpic" not in brief["poster"]
    assert brief["episodes"] == 3


def test_episode_from_raw_normalizes_duration_and_index():
    ep = hg.episode_from_raw({"vid": "v1", "duration_ms": 95000}, "9", 0)
    assert ep.episode == 1  # 集号缺失 -> index+1
    assert ep.duration == 95
    assert ep.guid == "hg:s9:e1"
    assert ep.index == 0


def test_episode_from_raw_keeps_explicit_number():
    ep = hg.episode_from_raw({"episode": 12, "ep_title": "决战"}, "9", 3)
    assert ep.episode == 12 and ep.title == "决战"
    assert ep.index == 11 and ep.season == 1


def test_episodes_from_payload_sorted_and_deduped():
    eps = hg.episodes_from_payload(EPISODES_PAYLOAD, SERIES_RAW["series_id"])
    assert [e.episode for e in eps] == [1, 2]
    assert eps[0].vid == "v1" and eps[1].title == "第2集"


def test_episodes_from_payload_supports_dict_shape():
    payload = {"episodes": {"3": {"vid": "v3"}, "1": {"vid": "v1"}}}
    eps = hg.episodes_from_payload(payload, "1")
    assert [e.episode for e in eps] == [1, 3]


def test_episodes_from_payload_empty_payload():
    assert hg.episodes_from_payload(None, "1") == []
    assert hg.episodes_from_payload({"list": []}, "1") == []


def test_series_list_from_payload_dedupes_by_id():
    rows = {"list": [{"series_id": "1", "title": "a"},
                     {"series_id": "1", "title": "a again"},
                     {"series_id": "2", "title": "b"},
                     {"title": "no id"}]}
    out = hg.series_list_from_payload(rows)
    assert [s.series_id for s in out] == ["1", "2"]


# ------------------------------------------------------------ 客户端：基础

def test_client_health_true(client):
    assert run(client.health()) is True


def test_client_status_reports_unreachable(kernel):
    kernel.route("/health", (500, b"boom"))
    client = hg.HongguoClient(make_settings(), transport=kernel)
    snapshot = run(client.status())
    assert snapshot["reachable"] is False
    assert snapshot["latency_ms"] == -1
    assert snapshot["port"] == 8788


def test_client_search_hits_kernel_with_params(client, kernel):
    rows = run(client.search("甜宠", limit=3))
    assert len(rows) == 1 and rows[0].series_id == SERIES_RAW["series_id"]
    call = [c for c in kernel.calls if c["path"] == "/search"][0]
    assert call["query"] == {"q": "甜宠", "offset": "0", "limit": "3"}


def test_client_search_empty_keyword_short_circuits(client, kernel):
    assert run(client.search("   ")) == []
    assert kernel.count("/search") == 0


def test_client_uses_local_api_key_header(client, kernel):
    run(client.search("x"))
    paths = kernel.paths()
    assert paths[0] == "/api-key"
    search_call = [c for c in kernel.calls if c["path"] == "/search"][0]
    assert search_call["headers"][hg.API_KEY_HEADER] == "local-key"


def test_client_configured_api_key_skips_signature_call(kernel):
    client = hg.HongguoClient(make_settings(hongguo_api_key="preset"),
                              transport=kernel)
    run(client.search("x"))
    assert kernel.count("/api-key") == 0
    assert kernel.calls[0]["headers"][hg.API_KEY_HEADER] == "preset"


def test_client_reports_unreachable_kernel(kernel):
    kernel.fail_times = 3
    client = hg.HongguoClient(make_settings(), transport=kernel)
    with pytest.raises(hg.HongguoUnavailable):
        run(client.search("x"))


def test_client_retries_5xx_then_succeeds(kernel):
    attempts = {"n": 0}

    def flaky(k, parsed, query):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return 503, b"busy"
        return 200, {"code": 0, "data": {"list": [SERIES_RAW]}}

    kernel.route("/search", flaky)
    client = hg.HongguoClient(make_settings(hongguo_attempts=2), transport=kernel)
    rows = run(client.search("x"))
    assert len(rows) == 1
    assert kernel.count("/search") == 2


def test_client_gives_up_after_attempts(kernel):
    kernel.route("/search", (502, b"bad gateway"))
    client = hg.HongguoClient(make_settings(hongguo_attempts=2), transport=kernel)
    with pytest.raises(hg.HongguoBadResponse):
        run(client.search("x"))


def test_client_refreshes_api_key_on_401(kernel):
    state = {"first": True}

    def guarded(k, parsed, query):
        if state["first"]:
            state["first"] = False
            return 401, b'{"code":401}'
        return 200, {"code": 0, "data": {"list": [SERIES_RAW]}}

    kernel.route("/search", guarded)
    client = hg.HongguoClient(make_settings(), transport=kernel)
    rows = run(client.search("x"))
    assert len(rows) == 1
    # 刷新时又签了一次密钥
    assert kernel.count("/api-key") == 2


def test_client_maps_upstream_error_code(kernel):
    kernel.route("/search", {"code": 100103, "msg": "PARAM_INVALID"})
    client = hg.HongguoClient(make_settings(), transport=kernel)
    with pytest.raises(hg.HongguoError) as ctx:
        run(client.search("x"))
    assert "100103" in str(ctx.value)
    assert ctx.value.status == 100103


def test_client_maps_http_error_status(kernel):
    client = hg.HongguoClient(make_settings(), transport=kernel)
    with pytest.raises(hg.HongguoError) as ctx:
        run(client.request("/nope", cache_ttl=0))
    assert ctx.value.status == 404


def test_client_rejects_non_json_body(kernel):
    kernel.route("/search", (200, b"<html>oops</html>"))
    client = hg.HongguoClient(make_settings(), transport=kernel)
    with pytest.raises(hg.HongguoBadResponse):
        run(client.search("x"))


def test_client_get_cache_and_clear(kernel):
    client = hg.HongguoClient(make_settings(hongguo_cache_ttl=60),
                              transport=kernel)
    run(client.search("x"))
    run(client.search("x"))
    assert kernel.count("/search") == 1
    assert client.cache_size() >= 1
    assert client.clear_cache() >= 1
    run(client.search("x"))
    assert kernel.count("/search") == 2


def test_client_cache_separates_params(kernel):
    client = hg.HongguoClient(make_settings(hongguo_cache_ttl=60),
                              transport=kernel)
    run(client.search("a"))
    run(client.search("b"))
    assert kernel.count("/search") == 2


def test_client_cache_ttl_zero_disables_cache(kernel):
    client = hg.HongguoClient(make_settings(hongguo_cache_ttl=0), transport=kernel)
    run(client.search("x"))
    run(client.search("x"))
    assert kernel.count("/search") == 2


# ------------------------------------------------------------ 客户端：业务

def test_client_episodes_returns_parsed_list(client):
    eps = run(client.episodes(SERIES_RAW["series_id"]))
    assert [e.episode for e in eps] == [1, 2]


def test_client_series_fills_total_from_episodes(kernel):
    kernel.route("/episodes", {"code": 0, "data": {"list": [
        {"episode": 1, "vid": "v1"}, {"episode": 2, "vid": "v2"}]}})
    client = hg.HongguoClient(make_settings(), transport=kernel)
    series = run(client.series("7301"))
    assert series.series_id == "7301"
    assert series.total == 2


def test_client_seasons_defaults_to_single_season(kernel):
    client = hg.HongguoClient(make_settings(), transport=kernel)
    seasons = run(client.seasons("7301"))
    assert len(seasons) == 1
    assert seasons[0]["season"] == 1
    assert seasons[0]["series_id"] == "7301"


def test_client_seasons_keeps_member_series_ids(kernel):
    kernel.route("/seasons", {"code": 0, "data": {
        "series_id": "7301", "series_title": "测试剧第三季",
        "base_title": "测试剧", "season": 3, "copyright": "c1",
        "seasons": [
            {"series_id": "7311", "title": "测试剧第一季",
             "cover": "https://x/1.jpg", "episode_cnt": 63,
             "season": 1, "copyright": "c1"},
            {"series_id": "7312", "title": "测试剧第二季",
             "cover": "https://x/2.jpg", "episode_cnt": 93,
             "season": 2, "copyright": "c1"},
        ]}})
    client = hg.HongguoClient(make_settings(), transport=kernel)
    seasons = run(client.seasons("7301", "测试剧第三季"))
    assert [s["season"] for s in seasons] == [1, 2, 3]
    assert seasons[1]["series_id"] == "7312"
    assert seasons[1]["episodes"] == 93
    assert seasons[2]["series_id"] == "7301"


def test_client_play_normalizes_payload(client):
    info = run(client.play("7301", 1))
    assert info["vid"] == "v1"
    assert info["episode"] == 1
    assert info["quality"] == "1080p"


def test_client_stream_path_contains_vid_and_quality(client):
    path = client.stream_path("v1", "720p")
    assert path.startswith("/stream?")
    assert "vid=v1" in path and "quality=720p" in path


def test_client_resolve_share_posts_text(kernel):
    kernel.route("/share/resolve", {"code": 0, "data": {"series_id": "7301",
                                                        "episode": 4}})
    client = hg.HongguoClient(make_settings(), transport=kernel)
    out = run(client.resolve_share("https://v.douyin.com/xxx"))
    assert out["series_id"] == "7301" and out["episode"] == 4
    call = [c for c in kernel.calls
            if c.get("path") == "/share/resolve"][-1]
    assert call["method"] == "POST"
    assert call["json"] == {"text": "https://v.douyin.com/xxx"}


def test_client_auth_headers_empty_without_key(kernel):
    kernel.route("/api-key", (500, b"down"))
    client = hg.HongguoClient(make_settings(), transport=kernel)
    assert run(client.auth_headers()) == {}


def test_module_singleton_rebuilds_on_settings_change():
    hg.reset_client()
    first = hg.client(make_settings())
    again = hg.client(make_settings())
    assert first is again
    other = hg.client(make_settings(hongguo_port=9999))
    assert other is not first
    hg.reset_client()
    assert hg.client(make_settings()) is not other
    hg.reset_client()


def test_empty_response_body_returns_empty_mapping(client, kernel):
    kernel.route("/stats", (200, b""))
    client.settings.cache_ttl  # 触发属性读取，确认 settings 可读
    assert run(client.request("/stats", cache_ttl=0)) == {}
