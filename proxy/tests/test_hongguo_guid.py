"""hongguo 模块：guid 命名空间、封面归一、配置与内核描述。"""
from __future__ import annotations

import pytest

import hongguo as hg
from conftest import make_settings


# ------------------------------------------------------------ guid 构造

def test_series_guid_prefix_and_shape():
    guid = hg.series_guid("7301234567890123456")
    assert guid == "hg:s7301234567890123456"
    assert guid.startswith(hg.HG_PREFIX)


def test_all_hg_guids_share_prefix():
    sid = "7301"
    for guid in (hg.series_guid(sid), hg.season_guid(sid, 1),
                 hg.episode_guid(sid, 7), hg.media_guid(hg.episode_guid(sid, 7)),
                 hg.video_guid(hg.series_guid(sid))):
        assert guid.startswith("hg:"), guid


def test_episode_guid_is_one_based():
    assert hg.episode_guid("123", 1) == "hg:s123:e1"
    with pytest.raises(ValueError):
        hg.episode_guid("123", 0)
    with pytest.raises(ValueError):
        hg.episode_guid("123", -3)


def test_season_guid_bad_season_falls_back_to_one():
    assert hg.season_guid("123", 0) == "hg:s123:g1"
    assert hg.season_guid("123", "abc") == "hg:s123:g1"


def test_guid_rejects_empty_or_missing_id():
    for bad in ("", "   ", None, "///"):
        with pytest.raises(ValueError):
            hg.series_guid(bad)


def test_guid_sanitizes_illegal_chars():
    assert hg.series_guid(" 73/01 2345 ") == "hg:s73012345"


def test_media_and_video_guid_wrap_item_guid():
    item = hg.episode_guid("7301", 3)
    assert hg.media_guid(item) == "hg:m:s7301:e3"
    assert hg.video_guid(item) == "hg:v:s7301:e3"


def test_media_guid_rejects_non_hg_input():
    with pytest.raises(ValueError):
        hg.media_guid("on_abcdef")
    with pytest.raises(ValueError):
        hg.video_guid("")


# ------------------------------------------------------------ guid 反解

def test_parse_series_guid():
    ref = hg.parse_guid(hg.series_guid("7301"))
    assert ref is not None
    assert (ref.kind, ref.series_id, ref.season, ref.episode) == (
        "series", "7301", 1, 0)
    assert ref.view == "item"


def test_parse_season_guid():
    ref = hg.parse_guid(hg.season_guid("7301", 2))
    assert ref is not None and ref.kind == "season"
    assert ref.season == 2 and ref.episode == 0


def test_parse_episode_guid_roundtrip():
    ref = hg.parse_guid(hg.episode_guid("7301", 95))
    assert ref is not None and ref.kind == "episode"
    assert ref.series_id == "7301" and ref.episode == 95
    assert ref.item_guid == "hg:s7301:e95"


def test_parse_media_and_video_views():
    item = hg.episode_guid("7301", 2)
    media = hg.parse_guid(hg.media_guid(item))
    video = hg.parse_guid(hg.video_guid(item))
    assert media is not None and media.view == "media"
    assert video is not None and video.view == "video"
    # 折叠回 item guid 后与原来一致
    assert media.item_guid == item and video.item_guid == item


def test_parse_guid_rejects_foreign_or_broken():
    for bad in ("on_abc123", "", None, "hg:", "hg:abc", "hg:s", "hg:s1:x9",
                "hg:m:", 123):
        assert hg.parse_guid(bad) is None, bad


def test_is_hg_guid():
    assert hg.is_hg_guid("hg:s1")
    assert not hg.is_hg_guid("on_s1")
    assert not hg.is_hg_guid(None)


def test_item_guid_of_passthrough():
    assert hg.item_guid_of("on_xxx") == "on_xxx"
    assert hg.item_guid_of(hg.media_guid(hg.series_guid("9"))) == "hg:s9"


# ------------------------------------------------------------ 封面归一

def test_normalize_cover_rewrites_signed_heic_host():
    src = ("https://reading-sign.fqnovelpic.com/novel-pic/abcDEF123"
           "~tplv-resize:225:300.webp?x-expires=1&x-signature=xx")
    out = hg.normalize_cover(src)
    assert out.startswith("https://p3-novel.byteimg.com/novel-pic/abcDEF123")
    assert "x-signature" not in out
    assert out.endswith(".image")


def test_normalize_cover_upgrades_http_and_protocol_relative():
    assert hg.normalize_cover("http://img.example.com/a.jpg") == \
        "https://img.example.com/a.jpg"
    assert hg.normalize_cover("//img.example.com/a.jpg") == \
        "https://img.example.com/a.jpg"


def test_normalize_cover_keeps_plain_hosts_and_empty():
    assert hg.normalize_cover("https://cdn.example.com/a.jpg") == \
        "https://cdn.example.com/a.jpg"
    assert hg.normalize_cover("") == ""
    assert hg.normalize_cover(None) == ""


def test_image_path_encodes_url():
    path = hg.image_path("https://cdn.example.com/a b.jpg")
    assert path.startswith("/img?u=")
    assert " " not in path


def test_image_path_can_be_disabled():
    st = make_settings(hongguo_cover_proxy=False)
    assert hg.image_path("https://cdn.example.com/a.jpg", st) == \
        "https://cdn.example.com/a.jpg"


# ------------------------------------------------------------ 配置

def test_default_port_is_8788():
    st = make_settings()
    assert st.port == hg.DEFAULT_PORT == 8788
    assert st.root == "http://127.0.0.1:8788"


def test_base_url_override_wins_and_is_trimmed():
    st = make_settings(hongguo_base_url="http://10.0.0.2:9000/")
    assert st.root == "http://10.0.0.2:9000"


def test_dirty_settings_fall_back_to_defaults():
    st = hg.load_settings({
        "hongguo_port": "not-a-port",
        "hongguo_timeout": -5,
        "hongguo_search_limit": "x",
        "hongguo_enabled": False,
    })
    assert st.port == 8788
    assert st.timeout == 8.0
    assert st.search_limit == 20
    assert st.enabled is False


def test_enabled_helper_toggle():
    assert hg.enabled({"hongguo_enabled": True}) is True
    assert hg.enabled({"hongguo_enabled": "0"}) is False


def test_url_builds_query_and_skips_none():
    st = make_settings()
    url = st.url("/search", {"q": "甜宠", "offset": 0, "extra": None})
    assert url.startswith("http://127.0.0.1:8788/search?")
    assert "q=%E7%94%9C%E5%AE%A0" in url
    assert "extra" not in url


def test_kernel_paths_point_into_plugin_tree():
    st = make_settings()
    paths = hg.kernel_paths(st)
    assert paths["main_js"].replace("\\", "/").endswith("server/src/main.js")
    assert paths["arch"] == "x86_64"
    root = str(hg.plugin_root())
    assert paths["kernel_dir"].startswith(root)


def test_kernel_env_port_and_browser_off():
    st = make_settings()
    env = hg.kernel_env({}, st)
    assert env["PORT"] == "8788"
    assert env["BIND_HOST"] == "127.0.0.1"
    # 内核自带“启动即开浏览器”，插件侧必须关掉
    assert env["HG_HG_OPEN_BROWSER"] == "0"
    assert "HG_HONGGUO_STREAM_CACHE" in env


def test_kernel_env_never_invents_admin_token():
    env = hg.kernel_env({"PATH": "x"}, make_settings())
    assert "ADMIN_TOKEN" not in env
    assert env["PATH"] == "x"


def test_describe_shape():
    info = hg.describe(make_settings(hongguo_search_limit=7))
    assert info["port"] == 8788 and info["arch"] == "x86_64"
    assert info["search_limit"] == 7 and info["enabled"] is True
