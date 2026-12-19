# -*- coding: utf-8 -*-
"""在固定评测集上比较模糊匹配开关的检索质量。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


def evaluate(engine: DiagnosisEngine, cases: list[dict], use_fuzzy: bool, top_k: int) -> dict:
    hits_at_1 = hits_at_k = relevant_total = 0
    reciprocal_rank = 0.0
    for case in cases:
        expected = set(case["expected"])
        ids = [hit.case["id"] for hit in engine.diagnose(case["query"], top_k=top_k, use_fuzzy=use_fuzzy)]
        if ids and ids[0] in expected:
            hits_at_1 += 1
        matched = [index for index, case_id in enumerate(ids, 1) if case_id in expected]
        if matched:
            hits_at_k += 1
            reciprocal_rank += 1 / matched[0]
        relevant_total += len(expected)
    count = len(cases)
    return {
        "name": "fuzzy" if use_fuzzy else "tfidf-keyword",
        "cases": count,
        "top1": hits_at_1 / count if count else 0,
        "topk": hits_at_k / count if count else 0,
        "mrr": reciprocal_rank / count if count else 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=PROJECT_DIR / "evaluation" / "diagnosis_benchmark.jsonl")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    cases = [json.loads(line) for line in args.dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    engine = DiagnosisEngine(load_knowledge_base())
    reports = [evaluate(engine, cases, mode, args.top_k) for mode in (False, True)]
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
