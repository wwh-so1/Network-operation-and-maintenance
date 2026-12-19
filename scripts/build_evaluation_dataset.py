# -*- coding: utf-8 -*-
"""从内置知识库生成覆盖全部案例的可重复离线诊断基准集。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from knowledge_base import load_knowledge_base  # noqa: E402


def build_cases() -> list[dict[str, object]]:
    kb = load_knowledge_base()
    rows: list[dict[str, object]] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()

    def add(query: object, expected: list[str], source: str) -> None:
        clean = " ".join(str(query or "").split())
        key = (clean.casefold(), tuple(expected))
        if len(clean) < 2 or key in seen:
            return
        seen.add(key)
        rows.append(
            {
                "query": clean,
                "expected": expected,
                "source": source,
            }
        )

    curated_path = PROJECT_DIR / "evaluation" / "retrieval_cases.jsonl"
    if curated_path.exists():
        for line in curated_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            expected = [str(value) for value in item.get("expected", [])]
            if expected:
                add(item.get("query", ""), expected, "curated")

    for case in kb.iter_cases():
        case_id = str(case["id"])
        expected = [case_id]
        add(case["title"], expected, "title")
        add(case["phenomenon"], expected, "phenomenon")
        for index, symptom in enumerate(case.get("symptoms", [])[:2], start=1):
            add(symptom, expected, f"symptom-{index}")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "diagnosis_benchmark.jsonl",
    )
    args = parser.parse_args()
    rows = build_cases()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "\n".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            for item in rows
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"已生成 {len(rows)} 条诊断基准：{args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
