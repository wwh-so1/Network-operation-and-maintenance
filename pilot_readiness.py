# -*- coding: utf-8 -*-
"""团队试运行数据是否达到论文分析门槛的自动检查。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from expert_queries import build_expert_dataset
from user_study import ALLOWED_MODES, normalize_user_study


def evaluate_pilot_readiness(
    expert_rows: Iterable[Mapping[str, object]],
    user_rows: Iterable[Mapping[str, object]],
    valid_case_ids: set[str],
    *,
    min_expert_queries: int = 100,
    min_experts: int = 3,
    min_user_participants: int = 12,
    min_annotation_agreement: float = 0.67,
    min_negative_ratio: float = 0.2,
    min_paired_coverage: float = 0.8,
) -> dict[str, object]:
    """汇总专家标注和用户实验规模，返回阻断项与改进建议。"""
    expert_records = list(expert_rows)
    user_records = list(user_rows)
    expert = build_expert_dataset(
        expert_records,
        valid_case_ids,
        min_annotators=2,
        min_agreement=min_annotation_agreement,
    )
    expert_names = {
        str(row.get("annotator_id", "")).strip()
        for row in expert_records
        if str(row.get("annotator_id", "")).strip()
    }
    accepted = list(expert["records"])
    negative = sum(not item["expected"] for item in accepted)
    negative_ratio = negative / len(accepted) if accepted else 0.0

    normalized_users = normalize_user_study(user_records)
    participants = {
        str(item["participant_id"])
        for item in normalized_users
    }
    modes = {str(item["mode"]) for item in normalized_users}
    paired_groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in normalized_users:
        paired_groups[
            (str(item["participant_id"]), str(item["task_id"]))
        ].add(str(item["mode"]))
    complete_pairs = sum(
        ALLOWED_MODES <= group for group in paired_groups.values()
    )
    paired_coverage = (
        complete_pairs / len(paired_groups)
        if paired_groups
        else 0.0
    )

    blockers: list[str] = []
    if len(accepted) < int(min_expert_queries):
        blockers.append(
            f"独立专家共识问题 {len(accepted)} 条，低于目标 {min_expert_queries} 条"
        )
    if len(expert_names) < int(min_experts):
        blockers.append(
            f"参与专家 {len(expert_names)} 人，低于目标 {min_experts} 人"
        )
    if float(expert["mean_agreement"]) < float(min_annotation_agreement):
        blockers.append(
            f"专家平均一致性 {float(expert['mean_agreement']):.2f}，"
            f"低于目标 {min_annotation_agreement:.2f}"
        )
    if negative_ratio < float(min_negative_ratio):
        blockers.append(
            f"无答案共识问题占比 {negative_ratio:.1%}，低于目标 "
            f"{min_negative_ratio:.1%}"
        )
    if len(participants) < int(min_user_participants):
        blockers.append(
            f"用户实验参与者 {len(participants)} 人，低于目标 "
            f"{min_user_participants} 人"
        )
    missing_modes = ALLOWED_MODES - modes
    if missing_modes:
        blockers.append(
            "用户实验缺少条件：" + "、".join(sorted(missing_modes))
        )
    if paired_coverage < float(min_paired_coverage):
        blockers.append(
            f"三种条件的完整配对任务覆盖率 {paired_coverage:.1%}，低于目标 "
            f"{min_paired_coverage:.1%}"
        )
    return {
        "ready": not blockers,
        "blockers": blockers,
        "metrics": {
            "expert_queries": len(accepted),
            "excluded_expert_queries": len(expert["excluded"]),
            "expert_annotators": len(expert_names),
            "mean_expert_agreement": expert["mean_agreement"],
            "negative_expert_ratio": round(negative_ratio, 4),
            "user_participants": len(participants),
            "user_modes": sorted(modes),
            "complete_paired_tasks": complete_pairs,
            "paired_task_coverage": round(paired_coverage, 4),
        },
        "expert_exclusions": expert["excluded"],
    }
