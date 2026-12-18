# -*- coding: utf-8 -*-
"""会话状态失效规则测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from session_state import (  # noqa: E402
    clear_assistant_conversation,
    clear_knowledge_dependent_state,
)


class SessionStateTests(unittest.TestCase):
    def populated_state(self) -> dict:
        return {
            "diagnosis_results": ["旧案例"],
            "diagnosis_query": "旧查询",
            "diagnosis_ai_signature": "旧签名",
            "diagnosis_ai_result": {"answer": "旧研判"},
            "diagnosis_ai_error": "旧错误",
            "console_results": ["旧结果"],
            "console_query_text": "旧控制台查询",
            "assistant_messages": [{"role": "assistant", "content": "旧回答"}],
            "assistant_pending": "待重试",
            "assistant_pending_images": [{"filename": "screen.png"}],
            "assistant_pending_mode": "deep",
            "assistant_error": "旧错误",
            "wizard_key": "旧查询|OLD-01",
            "wizard_path": ["check-1", "check-1::finding"],
            "wizard_log": [{"action": "abnormal"}],
            "console_query": "保留用户输入",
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
        self.assertEqual(state["diagnosis_results"], ["旧案例"])
        self.assertEqual(state["assistant_request_times"], [1.0, 2.0])

    def test_knowledge_switch_clears_results_and_conversation_but_not_quota(self) -> None:
        state = self.populated_state()
        clear_knowledge_dependent_state(state)
        for key in (
            "diagnosis_results",
            "diagnosis_ai_signature",
            "diagnosis_ai_result",
            "diagnosis_ai_error",
            "console_results",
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
        self.assertEqual(state["console_query"], "保留用户输入")
        self.assertEqual(state["assistant_request_times"], [1.0, 2.0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
