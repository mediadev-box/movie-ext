"""接管失守防护：inode 归属校验、孤儿 upstream 清理、回滚与重夺限流。

对应 2026-12-03 官方影视更新导致的接管失效事故：
官方更新/重启会删掉 /var/run/trim_media.sock 后重建，旧逻辑在退出时
无条件 unlink TARGET，把官方刚重建的 socket 删掉；同时孤儿 upstream
会让 wait_official 立刻短路失败，形成每 10s 一次的重启循环。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

import supervise


class _TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.target = self.dir / "trim_media.sock"
        self.upstream = self.dir / "trim_media_upstream.sock"
        self.patches = [
            patch.object(supervise, "TARGET", self.target),
            patch.object(supervise, "UPSTREAM", self.upstream),
            patch.object(supervise, "STATE", self.dir),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()


class InodeOwnershipTests(_TmpCase):
    def test_lost_when_path_is_replaced_by_official(self):
        self.target.write_bytes(b"")
        why = supervise.takeover_lost(12345)
        self.assertIsNotNone(why)
        self.assertIn("已被官方重建", why)

    def test_healthy_when_inode_matches(self):
        self.target.write_bytes(b"")
        ino = supervise.sock_inode(self.target)
        self.assertIsNone(supervise.takeover_lost(ino))

    def test_lost_when_path_disappeared(self):
        self.assertIsNotNone(supervise.takeover_lost(1))


class OrphanUpstreamTests(_TmpCase):
    def test_orphan_upstream_is_removed(self):
        self.upstream.write_bytes(b"")
        self.assertTrue(supervise.drop_orphan_upstream())
        self.assertFalse(self.upstream.exists())

    def test_missing_upstream_is_noop(self):
        self.assertFalse(supervise.drop_orphan_upstream())


class RollbackTests(_TmpCase):
    def test_rollback_skips_when_official_already_rebuilt_target(self):
        """官方已重建 TARGET 时不能把 upstream 死文件搬回来覆盖它。"""
        self.target.write_text("official-new")
        self.upstream.write_text("stale")
        supervise.rollback()
        self.assertEqual(self.target.read_text(), "official-new")
        self.assertTrue(self.upstream.exists())

    def test_rollback_cleans_orphan_upstream_when_target_missing(self):
        self.upstream.write_bytes(b"")
        supervise.rollback()
        self.assertFalse(self.upstream.exists())


class GuardBudgetTests(_TmpCase):
    def test_budget_blocks_after_limit(self):
        with patch.object(supervise, "GUARD_MAX_RESTARTS", 2), \
                patch.object(supervise, "GUARD_WINDOW", 600.0):
            self.assertTrue(supervise.guard_budget_ok())
            self.assertTrue(supervise.guard_budget_ok())
            self.assertFalse(supervise.guard_budget_ok())


if __name__ == "__main__":
    unittest.main()
