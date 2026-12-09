"""回归护栏：这些「已修好的 BUG」不许再长回来。

每一条都对应一个真实发生过的故障，以及一句「以后别再这么写」的设计结论。
测试方式有一半是读源码——不是偷懒，而是这些坑的共同点就是「多写一处就多一处
打架的可能」，行为测试抓不住「又偷偷加了一条旁路」，只有把「不许出现这个词」
钉死才有效。

历史对应关系：
  * 强制转码/强制直连名单、TV 画质 → 1.4.107/108 删除（同一件事写三遍必打架）
  * 「电视选了 h264 就顺手转码」 → 1.4.108 删除（把能硬解的电视拖进转码）
  * 直连请求里同步探测/重封装、失败改走转码 → 1.4.110 删除（黑屏的根源）
  * 片数向下取整 → 1.4.111 改向上取整（少几秒）
  * 转码只能从头开始 → 1.4.112 加按需定位（看过的集播不了）
  * 面板转码标记写死 False → 1.4.112 改如实记录
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

PROXY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROXY))


def _src(name: str) -> str:
    return (PROXY / name).read_text(encoding="utf-8", errors="ignore")


def _func_body(src: str, name: str) -> str:
    m = re.search(rf"^(?:async )?def {re.escape(name)}\(", src, re.M)
    assert m, f"函数 {name} 不见了"
    rest = src[m.end():]
    nxt = re.search(r"\n(?:async )?def |\nclass ", rest)
    body = rest[:nxt.start()] if nxt else rest
    # 去掉函数自己的 docstring 与注释行：说明文字里提到旧规则不算违规，
    # 只有在代码里真去判它才算。
    body = re.sub(r'"""[\s\S]*?"""', "", body, count=1)
    lines = [ln for ln in body.splitlines()
             if not ln.lstrip().startswith("#")]
    return "\n".join(lines)


# ---------------------------------------------------------- 只认三个勾
def test_defaults_have_no_transcode_lists():
    import config as configmod
    d = configmod.DEFAULTS
    for k in ("hongguo_transcode_list", "hongguo_direct_list",
              "hongguo_tv_quality"):
        assert k not in d, f"{k} 又回到默认配置里了（1.4.108 已删）"


def test_default_clients_is_empty_means_all_direct():
    import config as configmod
    assert configmod.DEFAULTS["hongguo_transcode_clients"] == []


def test_admin_ui_has_no_force_lists_or_tv_quality():
    ui = _src("admin_ui.py")
    for bad in ("ForceTc", "ForceDc", "hongguo_tv_quality",
                "hongguo_transcode_list", "hongguo_direct_list"):
        assert bad not in ui, f"管理台又出现了 {bad}（1.4.107/108 已删）"


def test_want_transcode_has_no_quality_special_case():
    body = _func_body(_src("app.py"), "_hg_want_transcode")
    assert "h264" not in body, "「优先H.264 就自动转码」的规则不许回来"
    assert "enabled_total" in body and "enabled_for" in body


def test_target_groups_never_falls_back_to_tv():
    body = _func_body(_src("hgtrans.py"), "target_groups")
    assert '{"tv"}' not in body and "'tv'" not in body, "空集合不许兜底成 TV"


# ---------------------------------------------------------- 直连＝拿到就发
def test_direct_path_never_probes_in_request():
    """请求路径里只允许出现一次 _hg_probe_direct —— 在后台整理协程里。"""
    src = _src("app.py")
    calls = re.findall(r"await _hg_probe_direct\(", src)
    assert len(calls) == 1, f"_hg_probe_direct 在请求路径里被调了 {len(calls)} 次"
    i = src.index("await _hg_probe_direct(")
    seg = src[max(0, i - 2000):i]
    assert "_hg_bg_tidy" in seg or "loop.create_task" in seg, "探测必须留在后台协程里"


def test_no_inline_remux_budget_left():
    for name in ("app.py", "hgtrans.py"):
        assert "_HG_REMUX_INLINE" not in _src(name), "请求内等重封装的预算又回来了"


# ---------------------------------------------------------- 时长/片数
def test_playlist_uses_ceil_not_floor():
    body = _func_body(_src("hgtrans.py"), "playlist_text_vod")
    assert "math.ceil" in body, "片数必须向上取整（向下取整就是少几秒）"
    assert "// seg" not in body.replace("total // seg", ""), "不许再用整除算片数"


def test_declared_duration_shown_as_ceil():
    src = _src("app.py")
    assert "int(total // hgtrans._HLS_TIME)" not in src


# ---------------------------------------------------------- 转码：按需定位
def test_wait_segment_can_locate_forward():
    body = _func_body(_src("hgtrans.py"), "wait_segment")
    assert "_needs_seek" in body and "_spawn_seek" in body


def test_seek_cmd_has_ss_and_start_number():
    import hgtrans
    import tempfile
    from pathlib import Path as P
    with tempfile.TemporaryDirectory() as td:
        cmd = hgtrans._build_cmd("/usr/bin/ffmpeg", "vaapi", "http://h/s", {},
                                 720, 1800, P(td), seek=120.0, start_number=60,
                                 pl_name="seek.m3u8")
    assert cmd.index("-ss") < cmd.index("-i"), "-ss 必须在 -i 前，否则等于没定位"
    assert cmd[cmd.index("-start_number") + 1] == "60"
    assert cmd[-1].endswith("seek.m3u8"), "定位那一路不许覆盖 index.m3u8"


def test_normal_cmd_still_starts_at_zero():
    import hgtrans
    import tempfile
    from pathlib import Path as P
    with tempfile.TemporaryDirectory() as td:
        cmd = hgtrans._build_cmd("/usr/bin/ffmpeg", "soft", "http://h/s", {},
                                 720, 1800, P(td))
    assert "-ss" not in cmd
    assert cmd[cmd.index("-start_number") + 1] == "0"
    assert cmd[-1].endswith("index.m3u8")


def test_seek_proc_is_reaped_on_retire():
    body = _func_body(_src("hgtrans.py"), "_retire")
    assert "seek_proc" in body, "会话退役时必须连定位那一路一起收掉"


# ---------------------------------------------------------- 面板不许再写假值
def test_payload_note_records_real_transcode_flag():
    body = _func_body(_src("hgtrans.py"), "note_payload")
    assert '"transcode": False' not in body, "转码标记不许再写死 False"
    assert "transcode" in body.split("def ", 1)[0] or "bool(transcode)" in body


def test_admin_hides_verbose_play_request_line():
    ui = _src("admin_ui.py")
    assert "最近播放请求：识别为" not in ui, "转码面板的常驻诊断行已删，别再加回来"


# ---------------------------------------------------------- 多季不许乱合并
def test_kernel_seasons_use_base_title_not_similarity():
    """「同一主标题、不同副标题」是两部剧，不能靠相似度当季合并。"""
    js = (PROXY.parent / "kernel" / "hongguo" / "server" / "src"
          / "service" / "client.js").read_text(encoding="utf-8")
    assert "matchSeason" in js, "季归并必须走 SeasonUtil.matchSeason（基础名相等）"
    assert "similarity < 30" not in js, "相似度阈值那条老规则不许回来"


def test_build_excludes_runtime_credentials():
    """内核运行时会写 apikeys.json（含 admin_token / device_id），不许进镜像。"""
    build = _src("tools/build_fpk.py") if (PROXY / "tools").is_dir() else (
        PROXY.parent / "tools" / "build_fpk.py").read_text(encoding="utf-8")
    assert "apikeys.json" in build, "打包必须排除 apikeys.json"
    assert "assert_no_runtime_secrets" in build, "打包要有一道凭据兜底校验"


# --------------------------------------------------- 搜索不许再把单集当整部
def test_search_expansion_appends_not_prepends():
    """补充搜索的结果只能排后面。它一前置，源站「一集一条」的短剧就顶到第一条。"""
    src = _src("app.py")
    assert "online = _flat + online" not in src, \
        "补搜结果不许前置（1.4.115 的坑：点开只有 1 分 17 秒）"
    assert "online = online + _flat" in src, "补搜结果应追加在已有结果之后"


def test_search_drops_lone_episode_cards():
    """整部剧却只有一条播放地址的条目，不能出现在搜索结果里。"""
    body = _func_body(_src("app.py"), "search_list")
    assert "_lone_episode_card" in body, "搜索结果必须过滤「单集冒充整部」的在线条目"


# --------------------------------------------------- 季卡集数不许信搜索结果
def test_season_card_count_is_verified():
    """季卡集数取自搜索结果时经常是 1，TV 就把整季当单片。必须现查。"""
    body = _func_body(_src("hginject.py"), "seasons")
    assert "_season_real_count" in body, "季卡集数必须现查，不能信 episode_cnt"
