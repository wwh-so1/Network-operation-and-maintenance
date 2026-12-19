# -*- coding: utf-8 -*-
"""评估多轮追问能否继承上一轮故障主题并保持正确候选。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from model_api import build_retrieval_query  # noqa: E402


def evaluate(engine: DiagnosisEngine, rows: list[dict]) -> dict[str, object]:
    hits = 0
    topk_hits = 0
    details: list[dict[str, object]] = []
    for row in rows:
        query = build_retrieval_query(
            str(row["follow_up"]),
            row.get("history", []),
        )
        top = engine.diagnose(query, top_k=3)
        ids = [item.case["id"] for item in top]
        ok = bool(ids and ids[0] in row["expected"])
        topk_ok = bool(any(item in row["expected"] for item in ids))
        hits += int(ok)
        topk_hits += int(topk_ok)
        details.append(
            {
                "follow_up": row["follow_up"],
                "retrieval_query": query,
                "top3": ids,
                "passed": ok,
                "topk_passed": topk_ok,
            }
        )
    return {
        "cases": len(rows),
        "top1": hits / len(rows) if rows else 0,
        "topk": topk_hits / len(rows) if rows else 0,
        "rows": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dataset",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "followup_cases.jsonl",
    )
    args = parser.parse_args()
    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = evaluate(
        DiagnosisEngine(load_knowledge_base()),
        rows,
    )
    print(json.dumps({key: value for key, value in report.items() if key != "rows"}, ensure_ascii=False, indent=2))
    return 0 if float(report["top1"]) >= 0.9 else 1


if __name__ == "__main__":
    sys.exit(main())
