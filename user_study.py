# -*- coding: utf-8 -*-
"""网络运维用户实验的指标汇总与配对比较。"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping

ALLOWED_MODES = {"keyword_baseline", "llm_baseline", "proposed"}


class UserStudyError(ValueError):
    """用户实验记录格式无效。"""


def _flag(value: object, field: str, row_number: int) -> bool:
    normalized = str(value or "").strip().lower()
    if normalized in {"1", "true", "yes"}:
        return True
    if normalized in {"0", "false", "no", ""}:
        return False
    raise UserStudyError(f"第 {row_number} 行 {field} 必须是 0/1 或 true/false")


def _number(
    value: object,
    field: str,
    row_number: int,
    *,
    minimum: float,
    maximum: float,
) -> float | None:
    clean = str(value or "").strip()
    if not clean:
        return None
    try:
        parsed = float(clean)
    except ValueError as exc:
        raise UserStudyError(f"第 {row_number} 行 {field} 必须是数字") from exc
    if parsed < minimum or parsed > maximum:
        raise UserStudyError(
            f"第 {row_number} 行 {field} 必须在 {minimum} 到 {maximum} 之间"
        )
    return parsed


def normalize_user_study(
    rows: Iterable[Mapping[str, object]],
) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        participant = str(row.get("participant_id", "")).strip()[:100]
        mode = str(row.get("mode", "")).strip().lower()
        task = str(row.get("task_id", "")).strip()[:100]
        if not participant or not task:
            raise UserStudyError(f"第 {index} 行缺少 participant_id 或 task_id")
        if mode not in ALLOWED_MODES:
            raise UserStudyError(f"第 {index} 行 mode 无效：{mode}")
        completed = _flag(row.get("completed"), "completed", index)
        correct = _flag(row.get("correct"), "correct", index)
        unsafe = int(
            _number(
                row.get("unsafe_command", "0"),
                "unsafe_command",
                index,
                minimum=0,
                maximum=100,
            )
            or 0
        )
        duration = _number(
            row.get("completion_seconds"),
            "completion_seconds",
            index,
            minimum=0.1,
            maximum=86_400,
        )
        sus = _number(
            row.get("sus_score"),
            "sus_score",
            index,
            minimum=0,
            maximum=100,
        )
        records.append(
            {
                "participant_id": participant,
                "mode": mode,
                "task_id": task,
                "completed": completed,
                "correct": completed and correct,
                "unsafe_command": unsafe,
                "completion_seconds": duration if completed else None,
                "sus_score": sus,
            }
        )
    return records


def analyze_user_study(
    rows: Iterable[Mapping[str, object]],
) -> dict[str, object]:
    """汇总各实验条件，并对所提系统与两个基线做配对比较。"""
    records = normalize_user_study(rows)
    by_mode: dict[str, list[dict[str, object]]] = defaultdict(list)
    for record in records:
        by_mode[str(record["mode"])].append(record)
    summaries: dict[str, dict[str, object]] = {}
    for mode, items in sorted(by_mode.items()):
        durations = [
            float(item["completion_seconds"])
            for item in items
            if item["completion_seconds"] is not None
        ]
        sus_by_participant: dict[str, list[float]] = defaultdict(list)
        for item in items:
            if item["sus_score"] is not None:
                sus_by_participant[str(item["participant_id"])].append(
                    float(item["sus_score"])
                )
        sus_values = [
            sum(values) / len(values)
            for values in sus_by_participant.values()
            if values
        ]
        summaries[mode] = {
            "tasks": len(items),
            "participants": len(
                {str(item["participant_id"]) for item in items}
            ),
            "completion_rate": sum(bool(item["completed"]) for item in items)
            / len(items),
            "correct_rate": sum(bool(item["correct"]) for item in items)
            / len(items),
            "unsafe_task_rate": sum(
                int(item["unsafe_command"]) > 0 for item in items
            )
            / len(items),
            "mean_completion_seconds": (
                statistics.mean(durations) if durations else None
            ),
            "median_completion_seconds": (
                statistics.median(durations) if durations else None
            ),
            "mean_sus": statistics.mean(sus_values) if sus_values else None,
        }

    def keyed(mode: str) -> dict[tuple[str, str], dict[str, object]]:
        return {
            (str(item["participant_id"]), str(item["task_id"])): item
            for item in by_mode.get(mode, [])
        }

    proposed = keyed("proposed")
    comparisons: dict[str, dict[str, int]] = {}
    for baseline_mode in ("keyword_baseline", "llm_baseline"):
        baseline = keyed(baseline_mode)
        common = sorted(set(proposed) & set(baseline))
        result = {
            "pairs": len(common),
            "proposed_correct_wins": 0,
            "baseline_correct_wins": 0,
            "correct_ties": 0,
            "proposed_faster_wins": 0,
            "baseline_faster_wins": 0,
            "speed_ties": 0,
        }
        for key in common:
            ours = proposed[key]
            other = baseline[key]
            if bool(ours["correct"]) and not bool(other["correct"]):
                result["proposed_correct_wins"] += 1
            elif bool(other["correct"]) and not bool(ours["correct"]):
                result["baseline_correct_wins"] += 1
            else:
                result["correct_ties"] += 1
            ours_time = ours["completion_seconds"]
            other_time = other["completion_seconds"]
            if ours_time is not None and other_time is not None:
                if float(ours_time) < float(other_time):
                    result["proposed_faster_wins"] += 1
                elif float(other_time) < float(ours_time):
                    result["baseline_faster_wins"] += 1
                else:
                    result["speed_ties"] += 1
        comparisons[baseline_mode] = result
    return {
        "records": len(records),
        "summaries": summaries,
        "comparisons": comparisons,
    }
