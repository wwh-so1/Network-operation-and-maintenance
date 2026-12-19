# -*- coding: utf-8 -*-
"""多名专家标注问题的校验、共识生成和标注一致性统计。"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping

ALLOWED_DIFFICULTY = {"easy", "medium", "hard"}
ALLOWED_SOURCE = {"expert", "ticket", "incident", "interview", "other"}


class ExpertQueryError(ValueError):
    """专家标注记录无效。"""


def _expected_set(value: str) -> set[str]:
    clean = str(value or "").strip()
    if not clean or clean.upper() == "NONE":
        return set()
    return {
        item.strip().upper()
        for item in clean.replace(";", "|").split("|")
        if item.strip()
    }


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    return len(left & right) / max(1, len(left | right))


def build_expert_dataset(
    rows: Iterable[Mapping[str, object]],
    valid_case_ids: set[str],
    *,
    min_annotators: int = 2,
    min_agreement: float = 0.67,
) -> dict[str, object]:
    """将逐标注记录合并为共识数据，并返回一致性和排除统计。"""
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for index, row in enumerate(rows, start=1):
        query_id = str(row.get("query_id", "")).strip()
        query = " ".join(str(row.get("query", "")).split())
        annotator = str(row.get("annotator_id", "")).strip()
        difficulty = str(row.get("difficulty", "medium")).strip().lower()
        source = str(row.get("source", "expert")).strip().lower() or "expert"
        expected = _expected_set(str(row.get("expected_case_ids", "")))
        if not query_id or len(query) < 2 or not annotator:
            raise ExpertQueryError(f"第 {index} 行缺少 query_id、query 或 annotator_id")
        if difficulty not in ALLOWED_DIFFICULTY:
            raise ExpertQueryError(f"第 {index} 行 difficulty 无效：{difficulty}")
        if source not in ALLOWED_SOURCE:
            raise ExpertQueryError(f"第 {index} 行 source 无效：{source}")
        unknown = expected - valid_case_ids
        if unknown:
            raise ExpertQueryError(
                f"第 {index} 行包含不存在案例：{'、'.join(sorted(unknown))}"
            )
        grouped[query_id].append(
            {
                "query": query,
                "annotator": annotator,
                "expected": expected,
                "difficulty": difficulty,
                "source": source,
                "notes": str(row.get("notes", "") or "").strip()[:500],
            }
        )
    records: list[dict[str, object]] = []
    excluded: list[dict[str, object]] = []
    agreements: list[float] = []
    for query_id, annotations in sorted(grouped.items()):
        annotators = {item["annotator"] for item in annotations}
        if len(annotators) < max(1, int(min_annotators)):
            excluded.append(
                {
                    "query_id": query_id,
                    "reason": "annotator_count",
                    "annotators": len(annotators),
                }
            )
            continue
        pairwise = [
            _jaccard(left["expected"], right["expected"])
            for left_index, left in enumerate(annotations)
            for right in annotations[left_index + 1:]
        ]
        agreement = sum(pairwise) / len(pairwise) if pairwise else 1.0
        agreements.append(agreement)
        if agreement < float(min_agreement):
            excluded.append(
                {
                    "query_id": query_id,
                    "reason": "low_agreement",
                    "agreement": round(agreement, 4),
                }
            )
            continue
        votes: dict[str, int] = defaultdict(int)
        for annotation in annotations:
            for case_id in annotation["expected"]:
                votes[case_id] += 1
        threshold = len(annotators) // 2 + 1
        consensus = sorted(
            case_id
            for case_id, count in votes.items()
            if count >= threshold
        )
        negative_consensus = not consensus and all(
            not annotation["expected"] for annotation in annotations
        )
        if not consensus and not negative_consensus:
            excluded.append(
                {
                    "query_id": query_id,
                    "reason": "no_majority",
                    "agreement": round(agreement, 4),
                }
            )
            continue
        records.append(
            {
                "query_id": query_id,
                "query": annotations[0]["query"],
                "expected": consensus,
                "agreement": round(agreement, 4),
                "annotators": len(annotators),
                "difficulty": annotations[0]["difficulty"],
                "source": annotations[0]["source"],
                "notes": "；".join(
                    dict.fromkeys(
                        str(item["notes"])
                        for item in annotations
                        if item["notes"]
                    )
                )[:500],
            }
        )
    return {
        "records": records,
        "excluded": excluded,
        "queries": len(grouped),
        "accepted": len(records),
        "mean_agreement": (
            round(sum(agreements) / len(agreements), 4)
            if agreements
            else 0.0
        ),
    }
