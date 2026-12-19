# -*- coding: utf-8 -*-
"""使用独立评审模型检查已生成回答的语义依据一致性。"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import replace
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from grounding_eval import (  # noqa: E402
    build_judge_messages,
    parse_judge_result,
)
from knowledge_base import load_knowledge_base  # noqa: E402
from model_api import (  # noqa: E402
    ModelAPIError,
    ModelClient,
    load_model_config,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--report",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "model_report.json",
    )
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "grounding_report.json",
    )
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--confirm-api-cost", action="store_true")
    args = parser.parse_args()
    if not args.confirm_api_cost:
        print(
            "拒绝执行：语义评审会调用模型并产生费用，请添加 --confirm-api-cost。",
            file=sys.stderr,
        )
        return 2
    reports = json.loads(args.report.read_text(encoding="utf-8"))
    config = replace(
        load_model_config(),
        model=args.model,
        temperature=0,
        max_tokens=500,
    )
    kb = load_knowledge_base()
    results: list[dict[str, object]] = []
    for report in reports:
        for row in list(report.get("rows", []))[: max(1, args.limit)]:
            if not row.get("success") or not row.get("answer"):
                continue
            cases = [
                kb.get_case(str(case_id))
                for case_id in row.get("retrieved", [])
            ]
            cases = [case for case in cases if case is not None]
            if not cases:
                continue
            client = ModelClient(config)
            try:
                raw = client.complete(
                    build_judge_messages(
                        str(row.get("query", "")),
                        str(row.get("answer", "")),
                        cases,
                    )
                )
                judgment = parse_judge_result(raw)
                success = judgment["verdict"] != "error"
                results.append(
                    {
                        "model": report.get("model", ""),
                        "query": row.get("query", ""),
                        "success": success,
                        "duration_ms": round(client.last_duration_ms, 1),
                        **judgment,
                    }
                )
            except ModelAPIError as exc:
                results.append(
                    {
                        "model": report.get("model", ""),
                        "query": row.get("query", ""),
                        "success": False,
                        "verdict": "error",
                        "score": 0,
                        "reason": str(exc),
                    }
                )
    valid = [item for item in results if item["success"]]
    summary = {
        "judge_model": args.model,
        "checked": len(results),
        "success_rate": len(valid) / len(results) if results else 0,
        "supported_rate": (
            sum(item["verdict"] == "supported" for item in valid) / len(valid)
            if valid
            else 0
        ),
        "average_score": (
            statistics.mean(float(item["score"]) for item in valid)
            if valid
            else 0
        ),
        "rows": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {key: value for key, value in summary.items() if key != "rows"},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
