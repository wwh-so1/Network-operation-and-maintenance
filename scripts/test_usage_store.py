# -*- coding: utf-8 -*-
"""持久化调用额度与登录锁定测试。"""

from __future__ import annotations

import sys
import sqlite3
import tempfile
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from usage_store import UsageStore, UsageStoreError  # noqa: E402
from quality_ui import feedback_csv  # noqa: E402


class UsageStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "state.sqlite3"
        self.store = UsageStore(self.path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_quota_persists_across_store_and_session_instances(self) -> None:
        first = self.store.reserve_model_call("user-a", 1, "chat", now=1000)
        self.assertTrue(first.allowed)
        second_store = UsageStore(self.path)
        second = second_store.reserve_model_call("user-b", 1, "chat", now=1001)
        self.assertTrue(second.allowed, "不同账号的额度应相互独立")
        blocked = second_store.reserve_model_call("user-a", 1, "chat", now=1002)
        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "quota_exhausted")
        self.assertEqual(blocked.retry_after, 3598)
        after_window = second_store.reserve_model_call(
            "user-a", 1, "chat", now=4601
        )
        self.assertTrue(after_window.allowed)

    def test_test_call_has_cooldown_and_counts_toward_quota(self) -> None:
        first = self.store.reserve_model_call(
            "user-a", 3, "test", cooldown_seconds=60, now=1000
        )
        self.assertTrue(first.allowed)
        cooldown = self.store.reserve_model_call(
            "user-a", 3, "test", cooldown_seconds=60, now=1010
        )
        self.assertFalse(cooldown.allowed)
        self.assertEqual(cooldown.reason, "test_cooldown")
        snapshot = self.store.usage_snapshot(
            "user-a", 3, cooldown_seconds=60, now=1010
        )
        self.assertEqual(snapshot["used"], 1)
        self.assertEqual(snapshot["remaining"], 2)
        self.assertEqual(snapshot["test_retry_after"], 50)

    def test_login_failures_lock_persist_and_success_clears(self) -> None:
        for index in range(4):
            remaining, locked = self.store.record_login_failure(
                "shared-access", now=1000 + index
            )
            self.assertGreater(remaining, 0)
            self.assertEqual(locked, 0)
        remaining, locked = self.store.record_login_failure(
            "shared-access", now=1004
        )
        self.assertEqual(remaining, 0)
        self.assertEqual(locked, 60)
        self.assertEqual(
            self.store.login_retry_after("shared-access", now=1005), 59
        )
        self.store.clear_login_failures("shared-access")
        self.assertEqual(
            self.store.login_retry_after("shared-access", now=1005), 0
        )

    def test_feedback_export_contains_only_metadata(self) -> None:
        self.store.save_feedback(
            "message-1",
            "alice",
            True,
            ["INET-01", "DNS-01"],
            "model-a",
            now=1000,
        )
        self.store.save_feedback(
            "message-2",
            "bob",
            False,
            [],
            "model-b",
            now=1001,
        )
        self.assertEqual(
            self.store.feedback_summary(), {"total": 2, "helpful": 1}
        )
        records = self.store.feedback_records()
        self.assertEqual(
            set(records[0]),
            {"message_id", "principal", "helpful", "references", "model", "created_at"},
        )
        exported = feedback_csv(records).decode("utf-8-sig")
        self.assertIn("有帮助", exported)
        self.assertIn("INET-01", exported)
        self.assertIn("未解决", exported)
        self.assertNotIn("回答正文", exported)

    def test_knowledge_versions_are_deduplicated_and_downloadable(self) -> None:
        content = b'{"categories": [], "faults": []}'
        first = self.store.save_knowledge_version(
            content,
            "team-kb.json",
            "admin",
            12,
            3,
            "首版",
            now=2000,
        )
        self.assertTrue(first["created"])
        second = self.store.save_knowledge_version(
            content,
            "renamed.json",
            "admin-2",
            12,
            3,
            "更新说明",
            now=2001,
        )
        self.assertFalse(second["created"])
        self.assertEqual(first["digest"], second["digest"])
        versions = self.store.list_knowledge_versions()
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["filename"], "renamed.json")
        self.assertEqual(versions[0]["note"], "更新说明")
        loaded = self.store.load_knowledge_version(str(first["digest"]))
        assert loaded is not None
        self.assertEqual(loaded["content"], content)
        self.assertEqual(loaded["case_count"], 12)
        self.assertTrue(
            self.store.publish_knowledge_version(
                str(first["digest"]), "admin", now=2100
            )
        )
        published = self.store.published_knowledge_version()
        assert published is not None
        self.assertEqual(published["digest"], first["digest"])
        self.assertTrue(published["is_published"])
        second_content = b'{"categories":[1],"faults":[1,2]}'
        second_version = self.store.save_knowledge_version(
            second_content, "v2.json", "admin", 2, 1, "第二版", now=2200
        )
        self.assertTrue(
            self.store.publish_knowledge_version(
                str(second_version["digest"]), "admin-2", now=2300
            )
        )
        versions = self.store.list_knowledge_versions()
        self.assertEqual(
            [item["digest"] for item in versions if item["is_published"]],
            [second_version["digest"]],
        )
        self.store.unpublish_knowledge_version()
        self.assertIsNone(self.store.published_knowledge_version())
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(
                "UPDATE knowledge_versions SET content = ? WHERE digest = ?",
                (b"tampered", second_version["digest"]),
            )
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(UsageStoreError) as caught:
            self.store.load_knowledge_version(str(second_version["digest"]))
        self.assertIn("摘要不一致", str(caught.exception))

    def test_audit_log_keeps_action_metadata(self) -> None:
        self.store.record_audit(
            "admin",
            "model_config_saved",
            {"model": "demo", "tested": True},
            now=3000,
        )
        records = self.store.audit_records()
        self.assertEqual(records[0]["principal"], "admin")
        self.assertEqual(records[0]["action"], "model_config_saved")
        self.assertEqual(
            records[0]["details"], {"model": "demo", "tested": True}
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
