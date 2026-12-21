# -*- coding: utf-8 -*-
"""论文实验工具：标注一致性、消融置信区间、证据单元与用户实验测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from expert_queries import ExpertQueryError, build_expert_dataset  # noqa: E402
from grounding import validate_answer_grounding  # noqa: E402
from pilot_readiness import evaluate_pilot_readiness  # noqa: E402
from scripts.evaluate_retrieval import bootstrap_confidence_interval  # noqa: E402
from scripts.evaluate_grounding_calibration import evaluate_thresholds  # noqa: E402
from user_study import (  # noqa: E402
    UserStudyError,
    analyze_user_study,
)


class ResearchToolTests(unittest.TestCase):
    def test_expert_annotation_builds_consensus_and_agreement(self) -> None:
        rows = [
            {
                "query_id": "Q-1",
                "query": "电脑一直获取不到地址",
                "annotator_id": "expert-a",
                "expected_case_ids": "DHCP-01",
                "difficulty": "easy",
                "source": "interview",
            },
            {
                "query_id": "Q-1",
                "query": "电脑一直获取不到地址",
                "annotator_id": "expert-b",
                "expected_case_ids": "DHCP-01",
                "difficulty": "easy",
                "source": "interview",
            },
        ]
        result = build_expert_dataset(
            rows,
            {"DHCP-01", "DNS-01"},
        )
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(result["records"][0]["expected"], ["DHCP-01"])
        self.assertEqual(result["mean_agreement"], 1.0)
        with self.assertRaises(ExpertQueryError):
            build_expert_dataset(
                [{**rows[0], "expected_case_ids": "NOPE-01"}],
                {"DHCP-01"},
            )

    def test_bootstrap_interval_is_deterministic(self) -> None:
        first = bootstrap_confidence_interval(
            [True, False, True, True, True],
            rounds=200,
            seed=7,
        )
        second = bootstrap_confidence_interval(
            [True, False, True, True, True],
            rounds=200,
            seed=7,
        )
        self.assertEqual(first, second)
        self.assertLessEqual(first[0], first[1])
        self.assertEqual(
            bootstrap_confidence_interval([True, True]),
            [1.0, 1.0],
        )

    def test_claim_level_grounding_returns_bounded_evidence_units(self) -> None:
        case = {
            "id": "INET-01",
            "title": "无法访问互联网",
            "phenomenon": "内网正常但访问外网失败",
            "symptoms": ["能上内网不能上外网"],
            "causes": ["NAT 配置错误", "默认路由缺失"],
            "troubleshooting": ["检查 NAT 会话和默认路由"],
            "solutions": ["修正出口 NAT"],
            "commands": ["show ip route"],
            "tags": ["NAT", "出口"],
        }
        result = validate_answer_grounding(
            "NAT配置错误并且默认路由缺失，需要检查NAT会话与默认路由 [INET-01]。",
            ["INET-01"],
            [case],
        )
        self.assertEqual(result["status"], "supported")
        self.assertIn(result["confidence"], {"medium", "strong"})
        self.assertGreater(result["grounding_score"], 0.06)
        self.assertLessEqual(
            len(result["matches"][0]["evidence_units"]),
            2,
        )

    def test_grounding_threshold_calibration_returns_valid_metrics(self) -> None:
        rows = [
            {
                "answer": "NAT配置错误并且默认路由缺失 [INET-01]。",
                "references": ["INET-01"],
                "label": "supported",
            },
            {
                "answer": "重新安装操作系统并更换硬盘 [INET-01]。",
                "references": ["INET-01"],
                "label": "weak",
            },
            {
                "answer": "检查NAT配置 [DNS-99]。",
                "references": ["INET-01"],
                "label": "invalid",
            },
        ]
        reports = evaluate_thresholds(rows)
        self.assertTrue(reports)
        for report in reports:
            self.assertGreaterEqual(float(report["precision"]), 0.0)
            self.assertLessEqual(float(report["precision"]), 1.0)
            self.assertGreaterEqual(float(report["accuracy"]), 0.0)

    def test_user_study_analysis_computes_paired_comparisons(self) -> None:
        rows = [
            self._study_row("p1", "proposed", "t1", 1, 1, 0, 30, 82),
            self._study_row("p1", "llm_baseline", "t1", 1, 0, 1, 50, 65),
            self._study_row("p1", "keyword_baseline", "t1", 1, 1, 0, 40, 70),
            self._study_row("p2", "proposed", "t2", 1, 1, 0, 25, 88),
            self._study_row("p2", "llm_baseline", "t2", 1, 1, 0, 45, 72),
            self._study_row("p2", "keyword_baseline", "t2", 1, 1, 0, 35, 72),
        ]
        report = analyze_user_study(rows)
        proposed = report["summaries"]["proposed"]
        self.assertEqual(proposed["correct_rate"], 1.0)
        self.assertEqual(
            report["comparisons"]["llm_baseline"]["proposed_correct_wins"],
            1,
        )
        self.assertEqual(
            report["comparisons"]["llm_baseline"]["proposed_faster_wins"],
            2,
        )
        self.assertEqual(
            report["comparisons"]["keyword_baseline"]["proposed_faster_wins"],
            2,
        )
        self.assertIn(
            "mcnemar_exact_p",
            report["comparisons"]["llm_baseline"],
        )
        self.assertIn(
            "completion_time_wilcoxon_p",
            report["comparisons"]["llm_baseline"],
        )
        self.assertEqual(
            report["comparisons"]["llm_baseline"][
                "completion_rank_biserial"
            ],
            1.0,
        )
        with self.assertRaises(UserStudyError):
            analyze_user_study(
                [self._study_row("p1", "unknown", "t1", 1, 1, 0, 30, 80)]
            )

    def test_pilot_readiness_reports_blockers_and_ready_state(self) -> None:
        expert_rows = [
            {
                "query_id": "Q-1",
                "query": "电脑获取不到地址",
                "annotator_id": "expert-a",
                "expected_case_ids": "DHCP-01",
                "difficulty": "easy",
                "source": "interview",
            },
            {
                "query_id": "Q-1",
                "query": "电脑获取不到地址",
                "annotator_id": "expert-b",
                "expected_case_ids": "DHCP-01",
                "difficulty": "easy",
                "source": "interview",
            },
            {
                "query_id": "Q-2",
                "query": "今天午饭吃什么",
                "annotator_id": "expert-a",
                "expected_case_ids": "NONE",
                "difficulty": "easy",
                "source": "interview",
            },
            {
                "query_id": "Q-2",
                "query": "今天午饭吃什么",
                "annotator_id": "expert-b",
                "expected_case_ids": "NONE",
                "difficulty": "easy",
                "source": "interview",
            },
        ]
        user_rows = [
            self._study_row("p1", "proposed", "t1", 1, 1, 0, 30, 82),
            self._study_row("p1", "llm_baseline", "t1", 1, 0, 1, 50, 65),
            self._study_row("p1", "keyword_baseline", "t1", 1, 1, 0, 40, 70),
        ]
        strict = evaluate_pilot_readiness(
            expert_rows,
            user_rows,
            {"DHCP-01"},
        )
        self.assertFalse(strict["ready"])
        self.assertTrue(strict["blockers"])
        relaxed = evaluate_pilot_readiness(
            expert_rows,
            user_rows,
            {"DHCP-01"},
            min_expert_queries=2,
            min_experts=2,
            min_user_participants=1,
        )
        self.assertTrue(relaxed["ready"])
        self.assertEqual(relaxed["metrics"]["negative_expert_ratio"], 0.5)
        self.assertEqual(relaxed["metrics"]["paired_task_coverage"], 1.0)

    @staticmethod
    def _study_row(
        participant: str,
        mode: str,
        task: str,
        completed: int,
        correct: int,
        unsafe: int,
        seconds: float,
        sus: float,
    ) -> dict[str, object]:
        return {
            "participant_id": participant,
            "mode": mode,
            "task_id": task,
            "completed": completed,
            "correct": correct,
            "unsafe_command": unsafe,
            "completion_seconds": seconds,
            "sus_score": sus,
        }


if __name__ == "__main__":
    unittest.main(verbosity=2)
