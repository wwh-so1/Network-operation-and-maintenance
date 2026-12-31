# -*- coding: utf-8 -*-
"""会话状态失效规则测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from session_state import (  # noqa: E402
    archive_assistant_conversation,
    clear_assistant_history,
    clear_assistant_conversation,
    clear_knowledge_dependent_state,
    delete_assistant_history_entry,
    restore_assistant_conversation,
)


class SessionStateTests(unittest.TestCase):
    def populated_state(self) -> dict:
        return {
            "diagnosis_results": ["旧案例"],
            "diagnosis_query": "旧查询",
            "diagnosis_ai_signature": "旧签名",
            "diagnosis_ai_result": {"answer": "旧研判"},
            "diagnosis_ai_error": "旧错误",
            "assistant_messages": [{"role": "assistant", "content": "旧回答"}],
            "assistant_history": [{"id": "old-history", "messages": []}],
            "assistant_pending": "待重试",
            "assistant_pending_images": [{"filename": "screen.png"}],
            "assistant_pending_mode": "deep",
            "assistant_error": "旧错误",
            "wizard_key": "旧查询|OLD-01",
            "wizard_path": ["check-1", "check-1::finding"],
            "wizard_log": [{"action": "abnormal"}],
            "assistant_request_times": [1.0, 2.0],
        }

    def test_model_switch_only_clears_conversation_context(self) -> None:
        state = self.populated_state()
        clear_assistant_conversation(state)
        self.assertEqual(state["assistant_messages"], [])
        self.assertEqual(state["assistant_pending"], "")
        self.assertEqual(state["assistant_pending_images"], [])
        self.assertEqual(state["assistant_pending_mode"], "standard")
        self.assertEqual(state["assistant_error"], "")
        self.assertEqual(state["assistant_history"], [])
        self.assertEqual(state["diagnosis_results"], ["旧案例"])
        self.assertEqual(state["assistant_request_times"], [1.0, 2.0])

    def test_archive_and_restore_conversation_swaps_history_snapshots(
        self,
    ) -> None:
        state = {
            "assistant_messages": [
                {"role": "user", "content": "能上内网不能上网，NAT可能有问题"},
                {"role": "assistant", "content": "旧回答"},
            ],
            "assistant_history": [],
            "assistant_pending": "",
            "assistant_pending_images": [],
            "assistant_pending_mode": "standard",
            "assistant_error": "",
        }
        self.assertTrue(
            archive_assistant_conversation(state, now=1_000)
        )
        history_id = state["assistant_history"][0]["id"]
        self.assertIn(
            "能上内网不能上网",
            state["assistant_history"][0]["title"],
        )
        state["assistant_messages"] = [
            {"role": "user", "content": "新会话"},
            {"role": "assistant", "content": "新回答"},
        ]
        self.assertTrue(
            restore_assistant_conversation(
                state,
                history_id,
                now=2_000,
            )
        )
        self.assertEqual(
            state["assistant_messages"][0]["content"],
            "能上内网不能上网，NAT可能有问题",
        )
        self.assertEqual(
            state["assistant_history"][0]["title"],
            "新会话",
        )
        self.assertEqual(state["assistant_pending"], "")
        self.assertEqual(state["assistant_pending_images"], [])

    def test_clear_can_preserve_history_when_archiving_new_diagnosis(
        self,
    ) -> None:
        state = self.populated_state()
        clear_assistant_conversation(state, preserve_history=True)
        self.assertEqual(state["assistant_messages"], [])
        self.assertEqual(
            state["assistant_history"][0]["id"],
            "old-history",
        )

    def test_history_entries_can_be_deleted_or_cleared(self) -> None:
        state = {
            "assistant_history": [
                {"id": "first", "messages": []},
                {"id": "second", "messages": []},
            ]
        }
        self.assertTrue(
            delete_assistant_history_entry(state, "first")
        )
        self.assertEqual(
            [item["id"] for item in state["assistant_history"]],
            ["second"],
        )
        self.assertFalse(
            delete_assistant_history_entry(state, "missing")
        )
        self.assertEqual(clear_assistant_history(state), 1)
        self.assertEqual(state["assistant_history"], [])

    def test_knowledge_switch_clears_results_and_conversation_but_not_quota(self) -> None:
        state = self.populated_state()
        clear_knowledge_dependent_state(state)
        for key in (
            "diagnosis_results",
            "diagnosis_ai_signature",
            "diagnosis_ai_result",
            "diagnosis_ai_error",
            "assistant_messages",
            "assistant_pending",
            "assistant_pending_images",
            "assistant_error",
            "wizard_key",
            "wizard_path",
            "wizard_log",
        ):
            self.assertFalse(state[key], key)
        self.assertEqual(state["assistant_pending_mode"], "standard")
        self.assertEqual(state["assistant_request_times"], [1.0, 2.0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
