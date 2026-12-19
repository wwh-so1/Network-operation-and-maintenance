# -*- coding: utf-8 -*-
"""知识库边界输入测试。"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import (  # noqa: E402
    KnowledgeBaseError,
    MAX_KNOWLEDGE_BASE_BYTES,
    load_knowledge_base,
    load_knowledge_base_bytes,
)


class KnowledgeBaseValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.valid_payload = json.loads(
            (PROJECT_DIR / "data" / "fault_knowledge_base.json").read_text(
                encoding="utf-8"
            )
        )

    @staticmethod
    def encode(payload: dict) -> bytes:
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def assert_invalid(self, payload: dict, expected: str) -> None:
        with self.assertRaises(KnowledgeBaseError) as caught:
            load_knowledge_base_bytes(self.encode(payload))
        self.assertIn(expected, str(caught.exception))

    def test_builtin_and_valid_bytes_build_engine(self) -> None:
        builtin = load_knowledge_base()
        loaded = load_knowledge_base_bytes(self.encode(self.valid_payload))
        self.assertEqual(loaded.case_count, builtin.case_count)
        self.assertEqual(DiagnosisEngine(loaded).engine_info()["case_count"], builtin.case_count)

    def test_diagnosis_benchmark_covers_all_cases_with_valid_references(self) -> None:
        kb = load_knowledge_base()
        path = PROJECT_DIR / "evaluation" / "diagnosis_benchmark.jsonl"
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreaterEqual(len(rows), 100)
        self.assertLessEqual(len(rows), 500)
        for row in rows:
            self.assertGreaterEqual(len(str(row["query"])), 2)
            self.assertTrue(row["expected"])
            for case_id in row["expected"]:
                self.assertIsNotNone(kb.get_case(str(case_id)))

    def test_adversarial_cases_are_independent_and_valid(self) -> None:
        kb = load_knowledge_base()
        path = PROJECT_DIR / "evaluation" / "adversarial_cases.jsonl"
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreaterEqual(len(rows), 30)
        self.assertEqual(
            len({str(row["query"]) for row in rows}),
            len(rows),
        )
        for row in rows:
            self.assertTrue(row["expected"])
            for case_id in row["expected"]:
                self.assertIsNotNone(kb.get_case(str(case_id)))

    def test_followup_benchmark_has_history_and_valid_expected_cases(self) -> None:
        kb = load_knowledge_base()
        path = PROJECT_DIR / "evaluation" / "followup_cases.jsonl"
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreaterEqual(len(rows), 15)
        for row in rows:
            self.assertTrue(row["history"])
            self.assertEqual(row["history"][0]["role"], "user")
            self.assertTrue(row["follow_up"])
            self.assertTrue(row["expected"])
            for case_id in row["expected"]:
                self.assertIsNotNone(kb.get_case(str(case_id)))

    def test_no_answer_benchmark_contains_only_non_diagnostic_queries(self) -> None:
        path = PROJECT_DIR / "evaluation" / "no_answer_cases.jsonl"
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreaterEqual(len(rows), 20)
        self.assertEqual(
            len({str(row["query"]) for row in rows}),
            len(rows),
        )
        for row in rows:
            self.assertNotIn("expected", row)
            self.assertTrue(row["category"])

    def test_list_elements_and_text_fields_must_be_strings(self) -> None:
        payload = copy.deepcopy(self.valid_payload)
        payload["faults"][0]["symptoms"] = [123]
        self.assert_invalid(payload, "symptoms[1] 必须是字符串")

        payload = copy.deepcopy(self.valid_payload)
        payload["faults"][0]["title"] = 123
        self.assert_invalid(payload, "title 必须是字符串")

    def test_levels_and_category_references_are_validated(self) -> None:
        payload = copy.deepcopy(self.valid_payload)
        payload["faults"][0]["severity"] = "紧急"
        self.assert_invalid(payload, "严重程度只能是高、中、低")

        payload = copy.deepcopy(self.valid_payload)
        payload["faults"][0]["category"] = "不存在"
        self.assert_invalid(payload, "引用了不存在的分类")

    def test_list_length_and_file_size_are_bounded(self) -> None:
        payload = copy.deepcopy(self.valid_payload)
        payload["faults"][0]["tags"] = ["标签"] * 51
        self.assert_invalid(payload, "不能超过 50 项")

        with self.assertRaises(KnowledgeBaseError) as caught:
            load_knowledge_base_bytes(b" " * (MAX_KNOWLEDGE_BASE_BYTES + 1))
        self.assertIn("不能超过 2 MB", str(caught.exception))

    def test_utf8_and_json_errors_are_domain_errors(self) -> None:
        with self.assertRaises(KnowledgeBaseError) as caught:
            load_knowledge_base_bytes(b"\xff")
        self.assertIn("UTF-8", str(caught.exception))
        with self.assertRaises(KnowledgeBaseError) as caught:
            load_knowledge_base_bytes(b"{")
        self.assertIn("JSON 解析失败", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
