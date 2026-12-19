# -*- coding: utf-8 -*-
"""评估无关、概念类和信息不足问题是否被错误返回故障候选。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "no_answer_cases.jsonl",
    )
    parser.add_argument("--max-false-positive-rate", type=float, default=0.1)
    args = parser.parse_args()
    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    engine = DiagnosisEngine(load_knowledge_base())
    false_positives: list[dict[str, object]] = []
    for row in rows:
        hits = engine.diagnose(str(row["query"]), top_k=3)
        if hits:
            false_positives.append(
                {
                    "query": row["query"],
                    "category": row.get("category", ""),
                    "top_case": hits[0].case["id"],
                    "score": round(hits[0].score, 4),
                }
            )
    rate = len(false_positives) / len(rows) if rows else 0
    print(
        json.dumps(
            {
                "cases": len(rows),
                "false_positives": len(false_positives),
                "false_positive_rate": rate,
                "details": false_positives,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if rate <= args.max_false_positive_rate else 1


if __name__ == "__main__":
    sys.exit(main())
