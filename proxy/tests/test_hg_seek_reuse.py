"""定位进程不许被「下一片」反复砍掉。

现场：TV 播放一顿一顿，比 1.4.111 之前更卡。
根因（1.4.112 引入）：定位进程按「片号是否等于当前起点」复用。播放器顺序取片，
定位到 100 后下一次要 101，判据认为片号变了 → 杀掉进程从 101 重起；再要 102
又重起。等于每 2 秒砍一次 ffmpeg，画面一顿一顿、CPU 还翻倍。
这里钉住复用窗口：同一次定位里，往前 30 片都沿用同一个进程。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hgtrans


def test_next_segment_reuses_running_seek():
    assert hgtrans._seek_reuse(100, True, 101) is True


def test_whole_window_reuses():
    for idx in range(100, 100 + hgtrans._SEEK_REUSE_AHEAD + 1):
        assert hgtrans._seek_reuse(100, True, idx) is True


def test_jump_far_ahead_restarts():
    assert hgtrans._seek_reuse(100, True, 100 + hgtrans._SEEK_REUSE_AHEAD + 1) is False


def test_seek_already_ahead_is_kept():
    """播放器往回要片时，不因为「起点片号更大」把进程杀了。"""
    assert hgtrans._seek_reuse(300, True, 120) is True


def test_dead_process_restarts():
    assert hgtrans._seek_reuse(100, False, 101) is False


def test_no_seek_yet_starts_one():
    assert hgtrans._seek_reuse(None, True, 100) is False


def test_spawn_seek_uses_the_same_decision():
    src = (Path(__file__).resolve().parents[1] / "hgtrans.py").read_text(encoding="utf-8")
    assert "_seek_reuse(cur," in src, "_spawn_seek 必须走 _seek_reuse，不许另写一份判据"
    assert 'if sess.get("seek_index") == idx:' not in src, \
        "「片号一变就重起」的老判据不许回来"
