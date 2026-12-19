# -*- coding: utf-8 -*-
"""在独立专家共识集上输出检索消融、难度分组和无答案误返回率。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from scripts.evaluate_retrieval import evaluate  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "expert_queries.jsonl",
    )
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    if not args.dataset.exists():
        print(
            "尚未找到独立专家集。请先运行 scripts/import_expert_queries.py。",
            file=sys.stderr,
        )
        return 2
    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    positive = [item for item in rows if item.get("expected")]
    negative = [item for item in rows if not item.get("expected")]
    engine = DiagnosisEngine(load_knowledge_base())
    report: dict[str, object] = {
        "queries": len(rows),
        "positive": len(positive),
        "negative": len(negative),
        "mean_annotation_agreement": (
            sum(float(item.get("agreement", 0)) for item in rows) / len(rows)
            if rows
            else 0
        ),
        "overall": [
            evaluate(engine, positive, mode, args.top_k)
            for mode in (
                "tfidf",
                "keyword",
                "tfidf_keyword",
                "hybrid_full",
            )
        ],
    }
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in positive:
        grouped[str(item.get("difficulty", "medium"))].append(item)
    report["by_difficulty_hybrid"] = {
        difficulty: evaluate(
            engine,
            values,
            "hybrid_full",
            args.top_k,
        )
        for difficulty, values in sorted(grouped.items())
    }
    if negative:
        false_positives = sum(
            bool(engine.diagnose(str(item["query"]), top_k=args.top_k))
            for item in negative
        )
        report["negative_false_positive_rate"] = (
            false_positives / len(negative)
        )
    else:
        report["negative_false_positive_rate"] = 0.0
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
