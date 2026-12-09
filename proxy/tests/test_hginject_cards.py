"""hginject 卡片构造：字段形状、端侧严格模型契约、选集与播放负载。"""
from __future__ import annotations

import pytest

import hongguo as hg
import hginject as hgi
from conftest import EPISODES_PAYLOAD, SERIES_RAW


@pytest.fixture()
def brief():
    return hg.series_from_raw(SERIES_RAW).to_brief()


# ------------------------------------------------------------ 小工具

@pytest.mark.parametrize("raw,expected", [
    ("2024", "2024-01-01"),
    ("2024-06-08", "2024-06-08"),
    ("2024-6-8", "2024-06-08"),
    ("2024-13-40", "2024-12-28"),
    ("0", ""),
    ("", ""),
    (None, ""),
    ("abc", ""),
    (2023, "2023-01-01"),
])
def test_full_date_is_strict_model_safe(raw, expected):
    out = hgi.full_date(raw)
    assert out == expected
    if out:
        assert len(out) == 10 and out[4] == "-" and out[7] == "-"


def test_poster_uses_takeover_proxy_token():
    path = hgi.poster(SERIES_RAW["cover"])
    assert path.startswith("/online/") and path.endswith(".jpg")
    assert "fqnovelpic" not in path.split("/online/")[0]


def test_backdrop_adds_landscape_crop():
    assert hgi.backdrop(SERIES_RAW["cover"]).endswith(".jpg?crop=16x9")


def test_poster_empty_for_blank_cover():
    assert hgi.poster("") == "" and hgi.poster(None) == ""


# ------------------------------------------------------------ 搜索/详情

def test_search_item_title_tagged(brief):
    card = hgi.search_item(brief)
    # 标题不再挂【红果】前缀，避免污染搜索/列表展示
    assert card["title"] == "闪婚后，傅爷他每天都在吃醋"
    assert not card["title"].startswith(hgi.HG_TAG)
    assert SERIES_RAW["title"] in card["title"]


def test_search_item_carries_guid_pairs(brief):
    card = hgi.search_item(brief)
    assert card["guid"] == brief["guid"]
    assert hgi.owns(card["guid"])
    assert card["video_guid"] == hg.video_guid(brief["guid"])
    # 列表卡可直接起播，避免 TV 端必须先进详情
    assert card["can_play"] == 1
    assert card["play_item_guid"] == brief["guid"]


def test_search_item_tv_contract_fields(brief):
    card = hgi.search_item(brief)
    assert card["type"] == "TV"
    assert card["status"] == hgi.CARD_STATUS == "1"
    assert card["number_of_episodes"] == 3
    assert card["number_of_seasons"] == 1
    assert card["path"] == "" and card["runtime"] == 0
    assert card["release_date"] == "2024-01-01"
    assert isinstance(card["genres"], list)
    assert card["media_stream"] == {"resolutions": None, "audio_type": None,
                                    "color_range_type": None}


def test_search_item_single_episode_is_movie():
    card = hgi.search_item(hg.series_from_raw(
        {"series_id": "1", "title": "单集短剧", "total": 1}).to_brief())
    assert card["type"] == "Movie"
    assert card["number_of_seasons"] == 0


def test_search_item_blank_input_returns_empty():
    assert hgi.search_item({}) == {}
    assert hgi.search_item(None) == {}


def test_detail_item_contract(brief):
    card = hgi.detail_item(brief)
    assert card["guid"] == brief["guid"]
    assert card["can_play"] == 1
    assert card["play_item_guid"] == brief["guid"]
    # 飞牛详情模型的 genres 是整型类型 ID，字符串会让端侧 fromJson 崩
    assert card["genres"] == []
    assert card["status"] == "1"
    assert card["posters"] == card["backdrops"]
    assert card["number_of_episodes"] == 3
    assert "标签：甜宠 / 先婚后爱" in card["overview"]


def test_detail_item_blank_input():
    assert hgi.detail_item({"title": "x"}) == {}


# ------------------------------------------------------------ 季/集

def test_season_item_is_packaging_only(brief):
    card = hgi.season_item(brief, 1)
    assert card["type"] == "Season"
    assert card["number_of_episodes"] == 0
    assert card["can_play"] is None  # 季卡不可播，否则 Web 端会隐藏选集
    assert card["guid"] == hg.season_guid(SERIES_RAW["series_id"], 1)
    assert card["parent_guid"] == brief["guid"]
    assert card["status"] == "1"


def test_season_card_keeps_real_count_for_subtitle(brief):
    """季卡副标题要真实集数，但 number_of_episodes 必须仍是 0。

    两个集数字段都写 0 时，客户端没有副标题可显示，就把季名兜底再显示一遍
    （现场：季卡上下两行都写「第1季」）。number_of_episodes 一旦给真值，飞牛
    Web 会把包装季当真实季、把选集入口藏掉——所以只放开 local_*。
    """
    card = hgi.season_item(brief, 2, member={"season": 2, "episodes": 24})
    assert card["number_of_episodes"] == 0
    assert card["can_play"] is None
    assert card["local_number_of_episodes"] == 24


def test_season_list_defaults_to_one_season(brief):
    rows = hgi.season_list(brief)
    assert len(rows) == 1 and rows[0]["season_number"] == 1


def test_season_list_accepts_real_seasons(brief):
    rows = hgi.season_list(brief, [{"season": 1}, {"season": 2}])
    assert [r["season_number"] for r in rows] == [1, 2]


def test_episode_item_binds_media_and_video(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 2, "第2集", vid="v2", duration=95)
    card = hgi.episode_item(brief, ep)
    assert card["guid"] == ep.guid
    assert card["media_guid"] == hg.media_guid(ep.guid)
    assert card["video_guid"] == hg.video_guid(ep.guid)
    assert card["episode_number"] == 2
    assert card["season_number"] == 1
    assert card["parent_guid"] == hg.season_guid(SERIES_RAW["series_id"], 1)
    assert card["can_play"] == 1
    assert card["duration"] == 95
    assert card["type"] == "Episode"


def test_episode_item_accepts_raw_dict(brief):
    card = hgi.episode_item(brief, {"episode": 3, "series_id": SERIES_RAW["series_id"]})
    assert card["episode_number"] == 3
    assert card["guid"] == hg.episode_guid(SERIES_RAW["series_id"], 3)


def test_episodes_of_synthesizes_from_count(brief):
    eps = hgi.episodes_of(brief, 3)
    assert [e.episode for e in eps] == [1, 2, 3]
    assert all(e.vid == "" for e in eps)  # vid 缺省，播放时由内核解析


def test_episodes_of_sorts_real_rows(brief):
    eps = hgi.episodes_of(brief, [{"episode": 2}, {"episode": 1}, {"episode": 2}])
    assert [e.episode for e in eps] == [1, 2]


def test_episode_list_cards_match_count(brief):
    rows = hgi.episode_list(brief, hg.episodes_from_payload(
        EPISODES_PAYLOAD, SERIES_RAW["series_id"]))
    assert len(rows) == 2
    assert [r["episode_number"] for r in rows] == [1, 2]
    assert all(r["number_of_episodes"] == 3 for r in rows)


def test_episode_list_accepts_season_override(brief):
    """按季拉集时集卡要认这个季号（第 3 季页面必须出 :g3 的集）。"""
    rows = hgi.episode_list(brief, hg.episodes_from_payload(
        EPISODES_PAYLOAD, SERIES_RAW["series_id"]), season=3)
    assert len(rows) == 2
    assert all(r["season_number"] == 3 for r in rows)
    assert all(r["parent_guid"] == hg.season_guid(SERIES_RAW["series_id"], 3)
               for r in rows)


# ------------------------------------------------------------ 播放负载

def test_qualities_are_unique_relay_urls(brief):
    rows = hgi.qualities(brief)
    urls = [r["url"] for r in rows]
    assert len(set(urls)) == len(urls) == len(hgi.QUALITY_CHAIN)
    assert all(r["wrapper"] == "MP4" for r in rows)
    assert all(u.startswith(hgi.MEDIA_PREFIX) for u in urls)
    assert all("8788" not in u for u in urls)  # 不泄露内核端口


def test_qualities_for_episode_carry_episode(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 5)
    rows = hgi.qualities(brief, ep)
    relay = hgi.parse_media_path(rows[0]["url"])
    assert relay is not None
    assert relay.episode == 5 and relay.quality == rows[0]["resolution"]


def test_stream_list_shape(brief):
    # 档位显式给：不给就走管理台「画质偏好」，而那台机器上可能是「优先H.264」
    # （=转码后按 HLS 下发），本机配置不同断言就该不一样，测试不能靠机器状态。
    payload = hgi.stream_list(brief, quality="1080p")
    assert set(payload) == {"files", "video_streams", "audio_streams",
                            "subtitle_streams", "qualities"}
    file_row, video = payload["files"][0], payload["video_streams"][0]
    assert file_row["can_play"] == 1
    assert file_row["guid"] == hg.media_guid(brief["guid"])
    assert file_row["path"].endswith(".mp4")
    assert video["media_guid"] == file_row["guid"]
    # 红果源只给 HEVC（TV 软解卡顿、网页无解码器的根因），这里锁死事实
    assert video["codec_name"] == "hevc"
    assert video["wrapper"] == "MP4"


def test_stream_list_episode_uses_episode_guid(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 2, "第2集")
    payload = hgi.stream_list(brief, ep)
    assert payload["files"][0]["guid"] == hg.media_guid(ep.guid)
    # path 必须是可反解的转发 token（客户端只认 path，剧名放 file_name）
    relay = hgi.parse_media_path(payload["files"][0]["path"])
    assert relay is not None and relay.episode == 2
    assert "第2集" in payload["files"][0]["file_name"]


def test_play_info_series(brief):
    info = hgi.play_info(brief)
    assert info["type"] == "TV"
    assert info["guid"] == brief["guid"]
    assert info["parent_guid"] == ""
    assert info["media_guid"] == hg.media_guid(brief["guid"])
    assert info["video_guid"] == hg.video_guid(brief["guid"])
    assert info["play_config"]["enable"] is False
    assert info["direct_link_audio_index"] == -1
    assert info["item"]["guid"] == brief["guid"]


def test_play_info_episode(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 4)
    info = hgi.play_info(brief, ep)
    assert info["type"] == "Episode"
    assert info["guid"] == ep.guid
    assert info["parent_guid"] == hg.season_guid(SERIES_RAW["series_id"], 1)
    assert info["item"]["episode_number"] == 4


def test_play_config_blank_shape():
    cfg = hgi.play_config("hg:s1")
    assert set(cfg) == {"guid", "enable", "skip_intro", "skip_ending",
                        "intro_start", "intro_end", "ending_start", "ending_end"}
    assert cfg["guid"] == "hg:s1" and cfg["enable"] is False


# ------------------------------------------------------------ 播放历史/库

def test_history_item_keeps_progress(brief):
    rec = {"ts": 30, "duration": 95, "updated_at": 1700000000}
    row = hgi.history_item(brief, rec)
    assert row["ts"] == 30 and row["duration"] == 95
    assert row["runtime"] == 1  # 95s -> 1min
    assert row["type"] == "Movie"  # 剧集级历史按单片展示
    assert row["_hongguo"] is True
    assert row["media_guid"] == hg.media_guid(brief["guid"])


def test_history_item_episode_progress(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 12, "第12集")
    row = hgi.history_item(brief, {"ts": 10, "duration": 100}, ep)
    assert row["type"] == "Episode"
    assert row["episode_number"] == 12
    assert row["tv_title"] == SERIES_RAW["title"]
    assert row["parent_guid"] == hg.season_guid(SERIES_RAW["series_id"], 1)


def test_history_item_resets_nearly_finished(brief):
    ep = hg.HgEpisode(SERIES_RAW["series_id"], 1)
    row = hgi.history_item(brief, {"ts": 99, "duration": 100}, ep)
    assert row["ts"] == 0


def test_history_item_landscape_poster(brief):
    row = hgi.history_item(brief, {})
    assert row["poster"].endswith("?crop=16x9")
    assert row["posters"] == row["backdrops"] == row["poster"]


def test_library_card_identity():
    card = hgi.library_card()
    assert card["guid"] == hgi.LIB_GUID
    assert card["title"] == hgi.LIB_TITLE
    # 库卡走 mediadb 卡片模型：用 category/refresh_disabled 表达身份，
    # 不再带 stream 侧的 status 字段
    assert card["category"] == "Mix"
    assert card["refresh_disabled"] is True
    assert card["guid"] != hgi.LIB_KEY


def test_owns_only_hg_namespace():
    assert hgi.owns("hg:s1")
    assert hgi.is_hongguo(hgi.LIB_GUID) is False
    assert hgi.owns("on_abc") is False


def test_brief_of_dict_roundtrip(brief):
    again = hgi.brief_of(brief)
    assert again["guid"] == brief["guid"]
    assert again["series_id"] == brief["series_id"]
    assert again["locator"]["kind"] == "hongguo"
