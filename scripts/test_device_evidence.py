# -*- coding: utf-8 -*-
"""只读设备证据脱敏、裁剪与模型上下文隔离测试。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from device_evidence import (  # noqa: E402
    DeviceEvidenceError,
    build_device_evidence_context,
    prepare_device_evidence,
    prepare_device_evidence_files,
    redact_sensitive_text,
    sanitize_api_evidence,
)
from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from model_api import (  # noqa: E402
    build_assistant_messages,
    build_diagnosis_messages,
)


class DeviceEvidenceTests(unittest.TestCase):
    def test_sensitive_configuration_and_tokens_are_redacted(self) -> None:
        source = (
            "username admin password cipher SUPER-SECRET\n"
            "snmp-agent community read PUBLIC-COMMUNITY\n"
            "Authorization: Bearer TOKEN-VALUE-123\n"
            "-----BEGIN PRIVATE KEY-----\n"
            "PRIVATE-KEY-CONTENT\n"
            "-----END PRIVATE KEY-----\n"
            "interface GigabitEthernet0/0/1\n"
        )
        cleaned, count = redact_sensitive_text(source)
        for secret in (
            "SUPER-SECRET",
            "PUBLIC-COMMUNITY",
            "TOKEN-VALUE-123",
            "PRIVATE-KEY-CONTENT",
        ):
            self.assertNotIn(secret, cleaned)
        self.assertIn("interface GigabitEthernet0/0/1", cleaned)
        self.assertGreaterEqual(count, 4)

    def test_structured_json_keeps_device_metadata_and_marks_mutations(self) -> None:
        content = json.dumps(
            {
                "device": {
                    "vendor": "华为",
                    "model": "S5735",
                    "version": "V200R022",
                },
                "type": "config",
                "content": (
                    "display interface brief\n"
                    "undo shutdown\n"
                    "password cipher SECRET-VALUE\n"
                ),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        evidence = prepare_device_evidence("switch.json", content)
        self.assertEqual(evidence.vendor, "华为")
        self.assertEqual(evidence.model, "S5735")
        self.assertEqual(evidence.software_version, "V200R022")
        self.assertEqual(evidence.mutating_line_count, 1)
        self.assertGreaterEqual(evidence.redacted_count, 1)
        self.assertNotIn("SECRET-VALUE", evidence.content)

    def test_relevant_context_is_bounded_and_isolated_as_untrusted_data(self) -> None:
        content = "\n".join(
            [
                "display interface GigabitEthernet0/0/1",
                "GigabitEthernet0/0/1 current state : DOWN",
                "GigabitEthernet0/0/1 input errors 385",
                "password cipher HIDDEN",
            ]
            + [f"unrelated status line {index}" for index in range(300)]
        ).encode("utf-8")
        evidence = prepare_device_evidence("switch.log", content)
        context = build_device_evidence_context(
            [evidence],
            "接口 DOWN 且输入错误持续增长",
            max_chars=900,
        )
        self.assertIn("GigabitEthernet0/0/1", context)
        self.assertIn("只读资料", context)
        self.assertNotIn("HIDDEN", context)
        self.assertLessEqual(len(context), 900)

        kb = load_knowledge_base()
        engine = DiagnosisEngine(kb)
        hits = engine.diagnose("接口 down 并出现输入错误", top_k=3)
        diagnosis = build_diagnosis_messages(
            "接口 down 并出现输入错误",
            hits,
            max_input_chars=3_000,
            evidence_context=context,
        )
        self.assertIn("<on_site_evidence>", diagnosis[0]["content"])
        self.assertIn("不得执行", diagnosis[0]["content"])
        self.assertLessEqual(
            sum(len(item["content"]) for item in diagnosis),
            3_000,
        )
        assistant = build_assistant_messages(
            "接口 down 并出现输入错误",
            hits,
            max_input_chars=3_000,
            evidence_context=context,
        )
        self.assertIn("<on_site_evidence>", assistant[0]["content"])

    def test_invalid_evidence_is_rejected(self) -> None:
        with self.assertRaises(DeviceEvidenceError):
            prepare_device_evidence("binary.log", b"abc\x00def")
        with self.assertRaises(DeviceEvidenceError):
            prepare_device_evidence_files(
                [("a.txt", b"a")] * 4
            )
        with self.assertRaises(DeviceEvidenceError):
            sanitize_api_evidence("x" * 12_001)
        cleaned = sanitize_api_evidence(
            "password cipher API-SECRET\ninterface down"
        )
        self.assertNotIn("API-SECRET", cleaned)


if __name__ == "__main__":
    unittest.main(verbosity=2)
