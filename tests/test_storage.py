"""Unit tests for SQLite persistence and strict per-room context isolation."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))

from matrix_agent.storage import Storage


class TestStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent.db"
        self.storage = Storage(self.db_path)

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()

    def test_draft_persistence_across_restart(self) -> None:
        draft = self.storage.create_draft(
            room_id="!roomA:x",
            sender="@bob:x",
            incoming_text="晚上吃饭吗",
            draft_text="好呀，七点见！",
            adapter_name="echo",
            rule_name="default",
        )
        self.storage.set_draft_approval_event(draft["draft_id"], "$approval_ev_1")
        self.storage.close()

        # Simulate restart by reopening SQLite
        reopened = Storage(self.db_path)
        try:
            loaded = reopened.get_draft(draft["draft_id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["status"], "pending")
            self.assertEqual(loaded["draft_text"], "好呀，七点见！")

            by_ev = reopened.get_draft_by_approval_event("$approval_ev_1")
            self.assertIsNotNone(by_ev)
            self.assertEqual(by_ev["draft_id"], draft["draft_id"])

            self.assertTrue(reopened.resolve_draft(draft["draft_id"], "approved", final_text="改到七点半"))
            self.assertEqual(len(reopened.list_drafts("pending")), 0)
            self.assertEqual(reopened.get_draft(draft["draft_id"])["draft_text"], "改到七点半")
        finally:
            reopened.close()

    def test_scoped_room_context_isolation(self) -> None:
        self.storage.record_message("!roomA:x", "$e1", "@bob:x", "机密项目A", is_self=False)
        self.storage.record_message("!roomB:x", "$e2", "@charlie:x", "周末打球", is_self=False)

        ctx_a = self.storage.get_room_context("!roomA:x", limit=10)
        ctx_b = self.storage.get_room_context("!roomB:x", limit=10)

        self.assertEqual(len(ctx_a), 1)
        self.assertEqual(ctx_a[0]["body"], "机密项目A")
        self.assertEqual(len(ctx_b), 1)
        self.assertEqual(ctx_b[0]["body"], "周末打球")


if __name__ == "__main__":
    unittest.main()
