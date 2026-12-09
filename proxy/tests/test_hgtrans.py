# -*- coding: utf-8 -*-
"""红果服务端转码（hgtrans）单元与端到端测试。"""
from __future__ import annotations

import asyncio
import subprocess
import time

import pytest

import hgtrans


class FakeReq:
    def __init__(self, ua: str):
        self.headers = {"user-agent": ua}


class FakeRelay:
    def __init__(self, sid: str = "s1", ep=1):
        self.series_id = sid
        self.episode = ep


@pytest.fixture(autouse=True)
def _clean():
    hgtrans.stop_all()
    yield
    hgtrans.stop_all()


def test_hls_dest_switches_suffix():
    """要回 HLS 时，.mp4 地址必须 302 到 .m3u8（播放器按后缀挑解析器）。"""
    import app as appmod

    assert appmod._hls_dest("/v/api/v1/sys/hgmedia/abc.mp4") == \
        "/v/api/v1/sys/hgmedia/abc.m3u8"
    assert appmod._hls_dest("/v/api/v1/sys/hgmedia/abc.ts", "a=1") == \
        "/v/api/v1/sys/hgmedia/abc.m3u8?a=1"
    # 已经是 m3u8 / 非法路径：不再跳，避免自跳循环
    assert appmod._hls_dest("/v/api/v1/sys/hgmedia/abc.m3u8") == ""
    assert appmod._hls_dest("abc.mp4") == ""
    assert appmod._hls_dest("") == ""


def test_ready_sid_reuses_existing_session(tmp_path, monkeypatch):
    """会话在手时直接复用 sid，不再探 1MB、不再起第二路 ffmpeg。"""
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    monkeypatch.setattr(hgtrans, "probe", lambda force=False: {
        "ffmpeg": "/usr/bin/false", "vaapi": True, "ready": True,
        "encoder": "h264_vaapi", "note": "", "ts": 0.0})

    class Relay:
        series_id = "s1"
        episode = 4

        def __init__(self, quality=""):
            self.quality = quality

    key = hgtrans._session_key(Relay(), hgtrans.out_height())
    d = tmp_path / "t" / "deadbeef0001"
    d.mkdir(parents=True)
    (d / "seg00000.ts").write_bytes(b"x")
    (d / "index.m3u8").write_text("#EXTM3U\n#EXTINF:2,\nseg00000.ts\n", encoding="utf-8")
    hgtrans._sessions[key] = {"sid": "deadbeef0001", "key": key, "proc": None,
                              "dir": str(d), "ready": True, "last": time.time()}

    # TV 档与空档请求的是同一个源 → 同一个会话
    assert hgtrans.ready_sid(Relay("h264")) == "deadbeef0001"
    assert hgtrans.ready_sid(Relay("")) == "deadbeef0001"


def test_accel_chain_prefers_hardware_then_soft():
    """运行期回退链：探测到核显就先硬转，起不来再退软转，最后一档必是 soft。

    probe() 只证明 ffmpeg「编得动」，证不了这台机器的核显真能起 h264_vaapi；
    没有这条回退，硬转秒退就等于 TV 完全播不了。
    """
    assert hgtrans._accel_chain({"vaapi": True, "qsv": True}) == ["vaapi", "qsv", "soft"]
    assert hgtrans._accel_chain({"vaapi": True, "qsv": False}) == ["vaapi", "soft"]
    assert hgtrans._accel_chain({"vaapi": False, "qsv": False}) == ["soft"]


def test_note_media_result_surfaces_reason():
    """最近播放请求要能说清「为什么没转码」，管理台照着这一行就能定位。"""
    hgtrans.note_media_result("转码器不可用（无 /dev/dri/renderD128）")
    assert hgtrans.stats()["last_media"]["why"].startswith("转码器不可用")


def test_failure_recorded_even_without_stderr():
    """ffmpeg 秒退且没有任何输出时，管理台也要看到一条失败记录。"""
    sess = {"key": "k", "encoder": "h264_vaapi", "accel": "vaapi",
            "log": "", "proc": None}
    hgtrans._record_failure(sess)
    assert "vaapi" in hgtrans._last_failure["err"]
    assert hgtrans.last_failure_line()


def test_should_convert_detects_hevc():
    assert hgtrans.should_convert('#EXT-X-STREAM-INF:CODECS="hvc1.1.6.L120.90"')
    assert hgtrans.should_convert('#EXT-X-STREAM-INF:CODECS="hev1.1.6.L120.90"')
    assert not hgtrans.should_convert('#EXT-X-STREAM-INF:CODECS="avc1.640028"')
    # 判断不出编码时按需要转码处理（用户要的是"不卡"，宁转勿漏）
    assert hgtrans.should_convert("#EXTM3U")
    assert hgtrans.should_convert("")


def test_target_groups_parsing(monkeypatch):
    monkeypatch.setattr(hgtrans, "_cfg",
                        lambda: {"hongguo_transcode_clients": ["tv", "web"]})
    assert hgtrans.target_groups() == {"tv", "web"}

    monkeypatch.setattr(hgtrans, "_cfg",
                        lambda: {"hongguo_transcode_clients": "tv，mobile,bogus"})
    assert hgtrans.target_groups() == {"tv", "mobile"}

    monkeypatch.setattr(hgtrans, "_cfg",
                        lambda: {"hongguo_transcode_clients": ["bogus"]})
    assert hgtrans.target_groups() == set()

    # 没配这一项（或配成空/None）＝一个都不勾＝全部直连
    monkeypatch.setattr(hgtrans, "_cfg",
                        lambda: {"hongguo_transcode_clients": None})
    assert hgtrans.target_groups() == set()


def test_enabled_for_matches_client_kind(monkeypatch):
    monkeypatch.setattr(hgtrans, "_cfg", lambda: {
        "hongguo_transcode": True,
        "hongguo_transcode_clients": ["tv", "web"]})

    assert hgtrans.enabled_for(FakeReq("com.trim.tv/1.2.3 (Android)"))
    assert hgtrans.enabled_for(FakeReq("Mozilla/5.0 (Windows NT 10.0) Chrome/120"))
    assert not hgtrans.enabled_for(FakeReq(
        "com.trim.media.ios/1.0 (iPhone; iOS 17)"))

    monkeypatch.setattr(hgtrans, "_cfg", lambda: {
        "hongguo_transcode": False,
        "hongguo_transcode_clients": ["tv"]})
    assert not hgtrans.enabled_for(FakeReq("com.trim.tv/1.2.3"))


def test_probe_reports_ffmpeg(monkeypatch):
    monkeypatch.setattr(hgtrans, "_probe_cache", {"ts": 0.0, "v": None})
    p = hgtrans.probe(force=True)
    if not p["ready"]:
        # 本机没装 ffmpeg 时 probe 只该走降级分支：ready=False 且不报编码器，
        # 不能假装可用（真机上 ffmpeg 由系统提供，与 test_session_end_to_end 同一口径）。
        assert not p["ffmpeg"]
        assert not p["encoder"]
        pytest.skip("本机无 ffmpeg")
    assert p["encoder"] in ("h264_qsv", "libx264")
    assert p["ffmpeg"]


def test_session_end_to_end(tmp_path, monkeypatch):
    p = hgtrans.probe(force=True)
    if not p["ready"]:
        pytest.skip("本机无 ffmpeg")

    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "hgtrans")
    monkeypatch.setattr(hgtrans, "_cfg", lambda: {
        "hongguo_transcode": True,
        "hongguo_transcode_clients": ["tv"],
        "hongguo_transcode_height": 480,
        "hongguo_transcode_bitrate": 600})

    src = tmp_path / "src.mp4"
    subprocess.run(
        [p["ffmpeg"], "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=duration=6:size=320x240:rate=25",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
         "-shortest", str(src)],
        check=True, capture_output=True, timeout=120)

    sid = asyncio.run(hgtrans.ensure_session(FakeRelay(), str(src), {}))
    assert sid, "转码会话应能启动"

    # ensure_session 只保证「首片出来了」就返回（TV 端等不了更久）。第二片要
    # 再等一个切片时长（-hls_time 2，关键帧对齐后约 4 秒），所以这里必须等，
    # 不能拿返回瞬间的清单去断言——快机器上刚好没赶上就会假失败。
    text = hgtrans.playlist_text(sid)
    deadline = time.time() + 15
    while time.time() < deadline and "seg00001.ts" not in text:
        time.sleep(0.25)
        text = hgtrans.playlist_text(sid)
    assert "#EXTINF" in text
    assert f"/v/api/v1/sys/hgtrans/{sid}/seg00001.ts" in text

    seg = hgtrans.segment_path(sid, "seg00001.ts")
    assert seg is not None and seg.exists() and seg.stat().st_size > 0

    # 目录穿越必须被拒
    assert hgtrans.segment_path(sid, "../index.m3u8") is None
    assert hgtrans.segment_path(sid, "index.m3u8") is None

    st = hgtrans.stats()
    assert st["active"] >= 1
    assert st["cache_limit_mb"] == 1024 or st["cache_limit_mb"] > 0
    assert st["cache_used_mb"] > 0


def test_gc_enforces_cache_limit(tmp_path, monkeypatch):
    """总容量超上限时，从最久未访问的会话开始淘汰。"""
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    monkeypatch.setattr(hgtrans, "cache_limit_mb", lambda: 64)
    base = tmp_path / "t"
    for i in range(2):
        d = base / f"s{i}"
        d.mkdir(parents=True)
        f = d / "seg00001.ts"
        with open(f, "wb") as fh:
            fh.truncate(40 * 1024 * 1024)      # 稀疏文件，不真占磁盘
        hgtrans._sessions[f"k{i}"] = {
            "sid": f"s{i}", "key": f"k{i}", "proc": None, "dir": str(d),
            "started": time.time(), "last": time.time() - (i + 1) * 60,
            "ready": True}
    hgtrans._gc()
    assert len(hgtrans._sessions) == 1, "80MB 超过 64MB 上限，应淘汰到 1 个"
    assert "k1" not in hgtrans._sessions, "最久未访问的 k1 应先被淘汰"


def test_gc_keeps_playing_session_under_pressure(tmp_path, monkeypatch):
    """容量超限也不许动正在播的会话：宁可超限，也不能让人断流。"""
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    monkeypatch.setattr(hgtrans, "cache_limit_mb", lambda: 64)
    base = tmp_path / "t"
    for i in range(2):
        d = base / f"s{i}"
        d.mkdir(parents=True)
        with open(d / "seg00001.ts", "wb") as fh:
            fh.truncate(40 * 1024 * 1024)
        hgtrans._sessions[f"k{i}"] = {
            "sid": f"s{i}", "key": f"k{i}", "proc": None, "dir": str(d),
            "started": time.time(), "last": time.time() - 2,   # 2 秒前刚取过分片
            "ready": True}
    hgtrans._gc()
    assert len(hgtrans._sessions) == 2, "两路都在播，不能淘汰任何一路"
    assert not hgtrans._retired, "在播会话不该进退役队列"


def test_session_key_shares_same_source(monkeypatch):
    """TV（h264 档）与网页（空档）请求的是同一个源，必须共用一个会话。

    各起一路会让 N150 同时跑两路 VA-API 转码，后起的那路首片超时，
    先起的那路跟着卡死——就是「TV 一开，网页也播不了」。
    """
    class R:
        series_id = "s1"
        episode = 3
        quality = ""

    class Rtv(R):
        quality = "h264"

    class R720(R):
        quality = "720p"

    web = hgtrans._session_key(R(), 720)
    tv = hgtrans._session_key(Rtv(), 720)
    assert web == tv == "s1:3:720:"
    # 源档位不同（TV 单独降到 720P 源）时才是两路
    assert hgtrans._session_key(R720(), 720) == "s1:3:720:720p"


def test_sid_survives_session_drop(tmp_path, monkeypatch):
    """会话被摘掉索引后，手里拿着旧 sid 的客户端仍能取清单与分片。

    这正是「网页本来正常，TV 一开，网页分片 404、必须刷新」的现场：
    只要 sid 还能直连到目录，谁建会话、谁淘汰会话都不会打断已经在播的那条。
    """
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    d = tmp_path / "t" / "abcdef123456"
    d.mkdir(parents=True)
    (d / "index.m3u8").write_text(
        "#EXTM3U\n#EXTINF:2.0,\nseg00001.ts\n", encoding="utf-8")
    with open(d / "seg00001.ts", "wb") as fh:
        fh.write(b"ts")

    # 会话表里根本没有它（被替换/淘汰/重建）
    assert hgtrans._session_by_sid("abcdef123456") is None
    text = hgtrans.playlist_text("abcdef123456")
    assert "/v/api/v1/sys/hgtrans/abcdef123456/seg00001.ts" in text
    seg = hgtrans.segment_path("abcdef123456", "seg00001.ts")
    assert seg is not None and seg.exists()

    # 非法 sid 仍然一律拒绝
    assert hgtrans.playlist_text("../../etc") == ""
    assert hgtrans.segment_path("../../etc", "seg00001.ts") is None


def test_playlist_segments_follow_request_origin(tmp_path, monkeypatch):
    """分片地址要跟着「清单所在 origin」走绝对地址，并标成 EVENT。

    根相对路径（/v/api/ext/hgtrans/...）在播放器心里会拼到它自己以为的
    origin 上；盒子走 IP:端口、App 内部记着另一个地址时，分片请求就发到别处
    —— 表现正是「清单拿到了、一个分片都不请求」。前缀也换成 /v/api/v1/sys/
    下：飞牛网关对 /v/api/v1/* 是必转的，扩展自定义前缀可能被拦。
    """
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    d = tmp_path / "t" / "ddddeeeeffff"
    d.mkdir(parents=True)
    (d / "index.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2.0,\nseg00000.ts\n",
        encoding="utf-8")

    text = hgtrans.playlist_text("ddddeeeeffff", "http://192.168.1.9:5666")
    assert ("http://192.168.1.9:5666/v/api/v1/sys/hgtrans/ddddeeeeffff/"
            "seg00000.ts") in text
    assert "#EXT-X-PLAYLIST-TYPE:EVENT" in text
    assert "#EXT-X-ENDLIST" not in text
    # EVENT 必须紧跟 #EXTM3U，播放器才不会漏读
    lines = [l for l in text.splitlines() if l.strip()]
    assert lines[0] == "#EXTM3U"
    assert lines[1] == "#EXT-X-PLAYLIST-TYPE:EVENT"

    # 不给 base 时退回根相对地址（老调用方不受影响）
    plain = hgtrans.playlist_text("ddddeeeeffff")
    assert "/v/api/v1/sys/hgtrans/ddddeeeeffff/seg00000.ts" in plain


def test_finished_session_is_reused(tmp_path, monkeypatch):
    """ffmpeg 正常转完整集后，重开这一集要复用原 sid，不许重建换地址。"""
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    d = tmp_path / "t" / "aaaabbbbcccc"
    d.mkdir(parents=True)
    segs = "".join(f"#EXTINF:2.0,\nseg{i:05d}.ts\n" for i in range(20))  # 40 秒
    (d / "index.m3u8").write_text("#EXTM3U\n" + segs, encoding="utf-8")
    with open(d / "seg00000.ts", "wb") as fh:
        fh.write(b"ts")

    class DoneProc:
        def poll(self):
            return 0

    sess = {"sid": "aaaabbbbcccc", "key": "k", "proc": DoneProc(),
            "dir": str(d), "ready": True, "last": time.time()}
    assert hgtrans._reusable(sess) is True
    hgtrans._sessions["k"] = sess

    # 转完的清单要标成完整点播，播放器才不会一直等后续分片
    text = hgtrans.playlist_text("aaaabbbbcccc")
    assert text.rstrip().endswith("#EXT-X-ENDLIST")

    class CrashProc:
        def poll(self):
            return 1

    sess["proc"] = CrashProc()
    assert hgtrans._reusable(sess) is False, "异常退出的会话必须重建"


def test_short_output_is_not_treated_as_finished(tmp_path, monkeypatch):
    """退出码 0 但只转出 2 秒 = 上游断流，不是「播完了」。

    这种清单以前会被补上 #EXT-X-ENDLIST，播放器当成完整点播：播完这 2 秒
    就直接自动跳下一集 —— 用户看到的就是「短剧 2 秒自动播放下一集」。
    """
    monkeypatch.setattr(hgtrans, "TRANS_DIR", tmp_path / "t")
    d = tmp_path / "t" / "eeeeffff0000"
    d.mkdir(parents=True)
    (d / "index.m3u8").write_text(
        "#EXTM3U\n#EXTINF:2.0,\nseg00000.ts\n", encoding="utf-8")

    class DoneProc:
        def poll(self):
            return 0

    sess = {"sid": "eeeeffff0000", "key": "short", "proc": DoneProc(),
            "dir": str(d), "ready": True, "last": time.time()}

    text = hgtrans.playlist_text("eeeeffff0000")
    assert "#EXT-X-ENDLIST" not in text, "假完成不能标 ENDLIST"
    assert hgtrans._reusable(sess) is False, "假完成的会话不能复用"
    assert "只出了" in str(hgtrans._last_failure.get("err") or "")


def test_playlist_duration_and_complete_flag():
    assert hgtrans.playlist_duration("#EXTINF:2.0,\na.ts\n#EXTINF:1.5,\nb.ts") == 3.5
    long_text = "".join(f"#EXTINF:2.0,\ns{i}.ts\n" for i in range(12))  # 24 秒
    assert hgtrans.is_complete(0, long_text) is True
    assert hgtrans.is_complete(0, "#EXTINF:2.0,\ns0.ts") is False
    assert hgtrans.is_complete(1, long_text) is False, "非 0 退出永远不算完成"
