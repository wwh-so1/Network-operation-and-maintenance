# -*- coding: utf-8 -*-
"""在固定评测集上比较模糊匹配开关的检索质量。"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


def bootstrap_confidence_interval(
    outcomes: list[bool],
    *,
    rounds: int = 1_000,
    seed: int = 42,
) -> list[float]:
    """用固定随机种子估计指标 95% 置信区间。"""
    if not outcomes:
        return [0.0, 0.0]
    generator = random.Random(seed)
    values: list[float] = []
    size = len(outcomes)
    for _ in range(max(1, rounds)):
        sample = [
            outcomes[generator.randrange(size)]
            for _ in range(size)
        ]
        values.append(sum(sample) / size)
    values.sort()
    low_index = max(0, int(0.025 * len(values)) - 1)
    high_index = min(len(values) - 1, int(0.975 * len(values)))
    return [round(values[low_index], 4), round(values[high_index], 4)]


def _ranked(engine: DiagnosisEngine, query: str, mode: str) -> list[str]:
    hits = engine.diagnose(
        query,
        top_k=len(engine.cases),
        min_score=0.0,
        use_fuzzy=True,
    )
    if mode == "tfidf":
        key = lambda item: item.tfidf_score
    elif mode == "keyword":
        key = lambda item: item.keyword_score
    elif mode == "tfidf_keyword":
        key = lambda item: (
            0.78 * item.tfidf_score + 0.22 * item.keyword_score
        )
    else:
        key = lambda item: item.score
    ordered = sorted(hits, key=key, reverse=True)
    return [hit.case["id"] for hit in ordered]


def evaluate(
    engine: DiagnosisEngine,
    cases: list[dict],
    mode: str,
    top_k: int,
) -> dict:
    hits_at_1: list[bool] = []
    hits_at_k: list[bool] = []
    reciprocal_rank = 0.0
    for case in cases:
        expected = set(case["expected"])
        ids = _ranked(engine, case["query"], mode)[:top_k]
        hits_at_1.append(bool(ids and ids[0] in expected))
        matched = [
            index
            for index, case_id in enumerate(ids, 1)
            if case_id in expected
        ]
        hits_at_k.append(bool(matched))
        if matched:
            reciprocal_rank += 1 / matched[0]
    count = len(cases)
    top1 = sum(hits_at_1) / count if count else 0
    topk = sum(hits_at_k) / count if count else 0
    return {
        "name": mode,
        "cases": count,
        "top1": top1,
        "top1_95ci": bootstrap_confidence_interval(hits_at_1),
        "topk": topk,
        "topk_95ci": bootstrap_confidence_interval(hits_at_k),
        "mrr": reciprocal_rank / count if count else 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=PROJECT_DIR / "evaluation" / "diagnosis_benchmark.jsonl")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    cases = [json.loads(line) for line in args.dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    engine = DiagnosisEngine(load_knowledge_base())
    modes = ("tfidf", "keyword", "tfidf_keyword", "hybrid_full")
    reports = [
        evaluate(engine, cases, mode, args.top_k)
        for mode in modes
    ]
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
