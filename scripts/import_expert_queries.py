# -*- coding: utf-8 -*-
"""导入多名专家标注的 CSV，输出可复现的独立问题基准。"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from expert_queries import ExpertQueryError, build_expert_dataset  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "expert_queries.csv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "expert_queries.jsonl",
    )
    parser.add_argument("--min-annotators", type=int, default=2)
    parser.add_argument("--min-agreement", type=float, default=0.67)
    args = parser.parse_args()
    try:
        with args.input.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        valid_ids = {
            str(case["id"])
            for case in load_knowledge_base().iter_cases()
        }
        result = build_expert_dataset(
            rows,
            valid_ids,
            min_annotators=args.min_annotators,
            min_agreement=args.min_agreement,
        )
    except (OSError, ExpertQueryError, ValueError) as exc:
        print(f"导入失败：{exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        "\n".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":"))
            for item in result["records"]
        )
        + ("\n" if result["records"] else ""),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "queries": result["queries"],
                "accepted": result["accepted"],
                "excluded": len(result["excluded"]),
                "mean_agreement": result["mean_agreement"],
                "exclusion_reasons": result["excluded"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
