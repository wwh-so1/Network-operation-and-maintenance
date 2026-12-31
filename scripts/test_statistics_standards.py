# -*- coding: utf-8 -*-
"""运行统计标准的口径、空样本和时间窗口测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from statistics_standards import (  # noqa: E402
    SECONDS_PER_DAY,
    format_rate,
    helpful_rate,
    rolling_window_cutoff,
    safe_rate,
    verification_rates,
)


class StatisticsStandardsTests(unittest.TestCase):
    def test_rate_preserves_empty_denominator_semantics(self) -> None:
        self.assertEqual(safe_rate(1, 4), 0.25)
        self.assertEqual(safe_rate(1, 0), 0.0)
        self.assertEqual(safe_rate(0, 0), 0.0)
        self.assertEqual(format_rate(1, 4), "25.0%")
        self.assertEqual(format_rate(1, 0), "—")
        self.assertEqual(format_rate(0, 0, empty="暂无样本"), "暂无样本")

    def test_helpful_rate_uses_explicit_feedback_as_denominator(self) -> None:
        self.assertAlmostEqual(
            helpful_rate({"total": 4, "helpful": 3}),
            0.75,
        )
        self.assertEqual(helpful_rate({"total": 0, "helpful": 0}), 0.0)

    def test_verification_rate_excludes_uncertain_from_decided_denominator(
        self,
    ) -> None:
        rates = verification_rates(
            {
                "total": 6,
                "confirmed": 2,
                "rejected": 1,
                "uncertain": 3,
            }
        )
        self.assertEqual(rates["decided"], 3)
        self.assertAlmostEqual(float(rates["confirmation_rate"]), 2 / 3)
        self.assertAlmostEqual(float(rates["uncertain_rate"]), 0.5)
        self.assertAlmostEqual(float(rates["decision_rate"]), 0.5)

        uncertain_only = verification_rates(
            {
                "total": 2,
                "confirmed": 0,
                "rejected": 0,
                "uncertain": 2,
            }
        )
        self.assertEqual(uncertain_only["decided"], 0)
        self.assertEqual(
            format_rate(
                int(uncertain_only["confirmed"]),
                int(uncertain_only["decided"]),
            ),
            "—",
        )

    def test_rolling_window_uses_whole_days_and_minimum_one_day(self) -> None:
        now = 1_000_000.0
        self.assertEqual(
            rolling_window_cutoff(30, now),
            now - 30 * SECONDS_PER_DAY,
        )
        self.assertEqual(
            rolling_window_cutoff(0, now),
            now - SECONDS_PER_DAY,
        )
        self.assertEqual(
            rolling_window_cutoff(-5, now),
            now - SECONDS_PER_DAY,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
