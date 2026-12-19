# -*- coding: utf-8 -*-
"""并发检索冒烟测试，验证共享诊断引擎在并行请求下保持只读稳定。"""

from __future__ import annotations

import json
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


def load_queries() -> list[tuple[str, list[str]]]:
    path = PROJECT_DIR / "evaluation" / "adversarial_cases.jsonl"
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [
        (str(item["query"]), [str(value) for value in item["expected"]])
        for item in rows
    ]


def run_load(workers: int = 6, rounds: int = 4) -> dict[str, float]:
    engine = DiagnosisEngine(load_knowledge_base())
    cases = load_queries() * rounds
    started = time.perf_counter()

    def diagnose(item: tuple[str, list[str]]) -> bool:
        query, expected = item
        hits = engine.diagnose(query, top_k=3)
        return bool(hits and hits[0].case["id"] in expected)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(diagnose, cases))
    elapsed = time.perf_counter() - started
    return {
        "requests": float(len(results)),
        "elapsed_seconds": elapsed,
        "requests_per_second": len(results) / max(0.001, elapsed),
        "top1_accuracy": sum(results) / max(1, len(results)),
    }


class ConcurrentRetrievalLoadTests(unittest.TestCase):
    def test_shared_engine_handles_parallel_queries(self) -> None:
        report = run_load()
        self.assertEqual(report["requests"], 120)
        self.assertGreater(report["requests_per_second"], 1)
        self.assertGreaterEqual(report["top1_accuracy"], 0.9)


if __name__ == "__main__":
    result = run_load() if len(sys.argv) == 1 else None
    if result is not None:
        print(
            f"并发检索完成：{int(result['requests'])} 次，"
            f"耗时 {result['elapsed_seconds']:.2f} 秒，"
            f"吞吐 {result['requests_per_second']:.1f} 次/秒，"
            f"Top1 {result['top1_accuracy']:.1%}"
        )
        sys.exit(0 if result["top1_accuracy"] >= 0.9 else 1)
    unittest.main(verbosity=2)
