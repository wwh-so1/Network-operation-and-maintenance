# -*- coding: utf-8 -*-
"""案例编辑与文档差异测试。"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from knowledge_diff import deactivate_case, diff_documents, update_case  # noqa: E402
from knowledge_base import load_knowledge_base_bytes  # noqa: E402


class KnowledgeEditorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = json.loads(
            (PROJECT_DIR / "data" / "fault_knowledge_base.json").read_text(encoding="utf-8")
        )
        self.original = copy.deepcopy(self.payload)
        self.case = copy.deepcopy(self.payload["faults"][0])

    def test_add_edit_and_diff(self) -> None:
        new_case = copy.deepcopy(self.case)
        new_case["id"] = "TEST-99"
        new_case["title"] = "测试新增案例"
        added = update_case(self.payload, new_case)
        diff = diff_documents(self.original, added)
        self.assertEqual(diff["added"], ["TEST-99"])
        self.assertEqual(diff["unchanged"], len(self.original["faults"]))
        self.assertEqual(self.original["faults"][0]["title"], self.case["title"])

        edited_case = copy.deepcopy(self.case)
        edited_case["title"] = "已修改标题"
        edited = update_case(self.original, edited_case, self.case["id"])
        diff = diff_documents(self.original, edited)
        self.assertEqual(diff["modified"], [{"id": self.case["id"], "fields": ["title"]}])
        self.assertEqual(
            diff["unchanged"], len(self.original["faults"]) - 1
        )

    def test_deactivate_is_reversible_draft_and_validates(self) -> None:
        removed = deactivate_case(self.original, self.case["id"])
        self.assertEqual(len(removed["faults"]), len(self.original["faults"]) - 1)
        self.assertEqual(len(self.original["faults"]), 68)
        diff = diff_documents(self.original, removed)
        self.assertEqual(diff["removed"], [self.case["id"]])
        self.assertEqual(diff["unchanged"], 67)
        validated = load_knowledge_base_bytes(
            json.dumps(removed, ensure_ascii=False).encode("utf-8")
        )
        self.assertEqual(validated.case_count, 67)
        with self.assertRaises(ValueError):
            update_case(self.original, self.case)


if __name__ == "__main__":
    unittest.main(verbosity=2)
