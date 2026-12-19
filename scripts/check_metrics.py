# -*- coding: utf-8 -*-
"""定时检查模型与接口指标，异常时返回非零退出码。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from metrics_policy import evaluate_metric_alerts  # noqa: E402
from usage_store import UsageStore, UsageStoreError  # noqa: E402


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--min-success-rate",
        type=float,
        default=env_float("MODEL_METRICS_MIN_SUCCESS_RATE", 0.9),
    )
    parser.add_argument(
        "--max-average-ms",
        type=float,
        default=env_float("MODEL_METRICS_SLOW_MS", 30_000),
    )
    parser.add_argument(
        "--max-p95-ms",
        type=float,
        default=env_float("OPERATION_METRICS_MAX_P95_MS", 30_000),
    )
    parser.add_argument("--min-calls", type=int, default=1)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    try:
        store = UsageStore()
        result = evaluate_metric_alerts(
            store.model_call_metrics(args.days),
            store.performance_summary(args.days),
            min_success_rate=max(0.0, min(1.0, args.min_success_rate)),
            max_avg_ms=max(1.0, args.max_average_ms),
            max_p95_ms=max(1.0, args.max_p95_ms),
            min_calls=max(1, args.min_calls),
        )
    except UsageStoreError as exc:
        print(json.dumps({"ok": False, "alerts": [str(exc)]}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
