# -*- coding: utf-8 -*-
"""交互式排障向导核心逻辑测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from wizard_core import build_plan, next_state, render_report, resume_after_anomaly  # noqa: E402


class WizardTests(unittest.TestCase):
    def test_plan_and_normal_path(self):
        self.assertEqual(build_plan({"troubleshooting": ["检查链路", "检查地址"]}), ["检查链路", "检查地址"])
        self.assertEqual(build_plan({"causes": ["网关错误"]}), ["核对是否存在：网关错误"])
        step, log, status = next_state("k", ["一", "二"], 0, [], "normal")
        self.assertEqual((step, status), (1, "active"))
        step, log, status = next_state("k", ["一", "二"], 1, log, "normal")
        self.assertEqual((step, status), (2, "complete"))
        self.assertEqual(len(log), 2)

    def test_anomaly_pauses_and_report_contains_evidence(self):
        step, log, status = next_state("k", ["检查网关"], 0, [], "abnormal")
        self.assertEqual((step, status), (0, "anomaly"))
        self.assertEqual(resume_after_anomaly(0, 1), (1, "complete"))
        report = render_report("无法上网", {"id": "INET-01", "title": "出口故障", "solutions": ["检查NAT"], "commands": ["ping 1.1.1.1"]}, ["检查网关"], log)
        self.assertIn("发现异常", report)
        self.assertIn("检查NAT", report)
        self.assertIn("ping 1.1.1.1", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
