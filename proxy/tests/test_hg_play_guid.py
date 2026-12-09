"""红果播放身份折叠：剧集/季 guid 在 Web/安卓/TV 上折成第 1 集。

回归背景（1.4.57）：TV/盒子端播放红果短剧时不显示「选集」，片尾也不会自动
续下一集。原因是 play/info 直接返回 Series 形状（type=TV），播放器没有可反查
的季，既渲染不出选集面板，也不知道这是连载剧。现在三端统一折叠到第 1 集。
"""
from __future__ import annotations

import hongguo as hg
import hginject as hgi

from conftest import run

SID = "7301234567890123456"


def test_tv_series_folds_to_first_episode():
    series = hg.series_guid(SID)
    assert hgi.play_guid_for("tv", series) == hg.episode_guid(SID, 1)


def test_tv_season_folds_to_first_episode():
    season = hg.season_guid(SID, 1)
    assert hgi.play_guid_for("tv", season) == hg.episode_guid(SID, 1)


def test_web_and_android_keep_folding():
    series = hg.series_guid(SID)
    for kind in ("web", "android"):
        assert hgi.play_guid_for(kind, series) == hg.episode_guid(SID, 1)


def test_episode_guid_untouched_on_tv():
    ep = hg.episode_guid(SID, 5)
    assert hgi.play_guid_for("tv", ep) == ep


def test_ios_and_unknown_keep_series_shape():
    series = hg.series_guid(SID)
    for kind in ("ios", "unknown", ""):
        assert hgi.play_guid_for(kind, series) == series


def test_tv_play_info_has_season_parent(kernel, client):
    """折成第 1 集后，play/info 必须带季 parent 与集号，播放器才能续播。"""
    kernel.route("/episodes", {
        "code": 0,
        "data": {
            "series_id": SID,
            "title": "测试短剧",
            "total": 3,
            "list": [{"episode": i + 1, "title": f"第{i + 1}集", "vid": f"v{i}"}
                     for i in range(3)],
        },
    })
    kernel.route("/series", {"code": 0, "data": {
        "series_id": SID, "title": "测试短剧", "total": 3}})

    guid = hgi.play_guid_for("tv", hg.series_guid(SID))
    data = run(hgi.play(guid, client))
    item = data.get("item") or {}
    assert item.get("type") == "Episode"
    assert data.get("parent_guid") == hg.season_guid(SID, 1)
    assert int(item.get("episode_number") or 0) == 1
    assert int(item.get("number_of_episodes") or 0) >= 1


def test_play_media_guid_folds_series_for_tv():
    """播放页大按钮只发系列 guid 就直接取流：media_guid 也要折到第 1 集。"""
    assert hgi.play_media_guid("tv", hg.series_guid(SID)) == \
        hg.media_guid(hg.episode_guid(SID, 1))


def test_play_media_guid_is_idempotent_on_media_guid():
    mg = hg.media_guid(hg.episode_guid(SID, 1))
    assert hgi.play_media_guid("tv", mg) == mg


def test_play_media_guid_keeps_ios_identity():
    series = hg.series_guid(SID)
    assert hgi.play_media_guid("ios", series) == hg.media_guid(series)


def test_stream_and_play_info_share_identity_on_tv():
    """stream 侧折叠后回传的 media guid 必须与 play/info 一致，否则播放器当成两部片。"""
    series = hg.series_guid(SID)
    play_mg = hg.media_guid(hgi.play_guid_for("tv", series))
    stream_mg = hgi.play_media_guid("tv", series)
    assert play_mg == stream_mg


def test_tv_normalize_keeps_episode_shape(kernel, client):
    """TV 严格归一（日期/status）不能把 Episode 形状改坏。"""
    import client as clientmod

    guid = hgi.play_guid_for("tv", hg.series_guid(SID))
    data = run(hgi.play(guid, client))
    tv = clientmod.Client(kind=clientmod.TV, strict_card=True, is_tv=True)
    out = clientmod.normalize_detail(data, tv)
    assert out.get("type") == "Episode"
    assert out.get("parent_guid") == hg.season_guid(SID, 1)
    assert isinstance((out.get("item") or {}).get("release_date", ""), str)
