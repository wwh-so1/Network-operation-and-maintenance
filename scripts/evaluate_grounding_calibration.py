# -*- coding: utf-8 -*-
"""在小规模人工标注断言集上扫描证据一致性阈值。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from grounding import validate_answer_grounding  # noqa: E402

DEFAULT_CASE = {
    "id": "INET-01",
    "title": "能访问内网但无法访问互联网",
    "phenomenon": "内网正常但访问公网失败",
    "symptoms": ["能上内网但不能上外网"],
    "causes": ["出口NAT配置错误或默认路由缺失"],
    "troubleshooting": ["检查默认路由", "检查NAT会话是否命中"],
    "solutions": ["修正出口NAT配置"],
    "commands": ["show ip route", "display nat session all"],
    "tags": ["NAT", "出口", "默认路由"],
}


def evaluate_thresholds(
    rows: list[dict],
    thresholds: tuple[float, ...] = (0.03, 0.06, 0.10, 0.14, 0.18),
) -> list[dict[str, object]]:
    reports: list[dict[str, object]] = []
    for threshold in thresholds:
        tp = fp = fn = tn = 0
        for row in rows:
            result = validate_answer_grounding(
                str(row["answer"]),
                list(row.get("references", [])),
                [DEFAULT_CASE],
                min_score=threshold,
            )
            predicted = result["status"] == "supported"
            expected = row["label"] == "supported"
            if predicted and expected:
                tp += 1
            elif predicted and not expected:
                fp += 1
            elif not predicted and expected:
                fn += 1
            else:
                tn += 1
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        reports.append(
            {
                "threshold": threshold,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "accuracy": round((tp + tn) / len(rows), 4) if rows else 0.0,
            }
        )
    return reports


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "grounding_calibration.jsonl",
    )
    args = parser.parse_args()
    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    reports = evaluate_thresholds(rows)
    best = max(reports, key=lambda item: float(item["f1"]))
    print(
        json.dumps(
            {"best_by_f1": best, "thresholds": reports},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
