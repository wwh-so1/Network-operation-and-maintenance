# -*- coding: utf-8 -*-
"""在固定问题集上显式确认费用后比较多个兼容模型。"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import replace
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from grounding import validate_answer_grounding  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from model_api import ModelAPIError, ModelClient, build_assistant_messages, load_model_config, validate_case_citations  # noqa: E402


def score_answer(
    answer: str,
    expected: list[str],
    retrieved: list[str],
    candidates: list[dict] | None = None,
) -> dict:
    citations = validate_case_citations(answer, retrieved)
    upper = answer.upper()
    grounding = (
        validate_answer_grounding(answer, retrieved, candidates)
        if candidates is not None
        else {}
    )
    grounding_status = str(grounding.get("status", ""))
    return {
        "expected_mentioned": [case_id for case_id in expected if case_id.upper() in upper],
        "valid_citations": citations["valid"],
        "invalid_citations": citations["invalid"],
        "grounded": not citations["invalid"]
        and grounding_status not in {"weak_evidence", "invalid_citations"},
        "grounding_status": grounding_status or "citations_only",
        "evidence_support_rate": float(grounding.get("support_rate", 0)),
        "unsupported_citations": [
            item["case_id"]
            for item in grounding.get("unsupported", [])
            if isinstance(item, dict)
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="模型对比会产生供应商费用")
    parser.add_argument("--models", required=True, help="逗号分隔的模型名称")
    parser.add_argument("--dataset", type=Path, default=PROJECT_DIR / "evaluation" / "diagnosis_benchmark.jsonl")
    parser.add_argument("--output", type=Path, default=PROJECT_DIR / "evaluation" / "model_report.json")
    parser.add_argument("--confirm-api-cost", action="store_true", help="确认允许发送固定问题并产生模型费用")
    parser.add_argument(
        "--include-answers",
        action="store_true",
        help="在本地报告中保存模型回答，供后续语义依据评审；报告需按内部资料保管",
    )
    args = parser.parse_args()
    if not args.confirm_api_cost:
        print("拒绝执行：模型对比会调用收费接口。确认后添加 --confirm-api-cost。", file=sys.stderr)
        return 2
    cases = [json.loads(line) for line in args.dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    engine = DiagnosisEngine(load_knowledge_base())
    base_config = load_model_config()
    reports = []
    for model_name in [item.strip() for item in args.models.split(",") if item.strip()]:
        config = replace(base_config, model=model_name)
        rows = []
        for case in cases:
            hits = engine.diagnose(case["query"], top_k=3)
            retrieved = [hit.case["id"] for hit in hits]
            messages = build_assistant_messages(case["query"], hits, max_input_chars=config.max_input_chars)
            client = ModelClient(config)
            try:
                answer = client.complete(messages)
                metrics = score_answer(
                    answer,
                    case["expected"],
                    retrieved,
                    [hit.case for hit in hits],
                )
                row = {
                    "query": case["query"],
                    "success": True,
                    "duration_ms": round(client.last_duration_ms, 1),
                    "attempts": client.last_attempts,
                    "usage": client.last_usage,
                    "retrieved": retrieved,
                    **metrics,
                }
                if args.include_answers:
                    row["answer"] = answer
                rows.append(row)
            except ModelAPIError as exc:
                rows.append({"query": case["query"], "success": False, "error": str(exc)})
        successful = [row for row in rows if row["success"]]
        reports.append({
            "model": model_name,
            "cases": len(rows),
            "success_rate": len(successful) / len(rows) if rows else 0,
            "average_duration_ms": statistics.mean([row["duration_ms"] for row in successful]) if successful else 0,
            "expected_mention_rate": sum(bool(row["expected_mentioned"]) for row in successful) / len(successful) if successful else 0,
            "grounded_rate": sum(row["grounded"] for row in successful) / len(successful) if successful else 0,
            "average_evidence_support_rate": statistics.mean(
                [row["evidence_support_rate"] for row in successful]
            )
            if successful
            else 0,
            "rows": rows,
        })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps([{key: value for key, value in report.items() if key != "rows"} for report in reports], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
