# -*- coding: utf-8 -*-
"""运行统计的标准口径、时间窗口与比例计算。"""

from __future__ import annotations

from collections.abc import Mapping

SECONDS_PER_DAY = 86_400
MODEL_METRICS_WINDOW_DAYS = 30
OPERATIONS_METRICS_WINDOW_DAYS = 30


def safe_rate(numerator: float, denominator: float) -> float:
    """计算比例；无有效分母时返回 0，调用方必须同时保留分母信息。"""
    safe_denominator = float(denominator)
    if safe_denominator <= 0:
        return 0.0
    return float(numerator) / safe_denominator


def format_rate(
    numerator: float,
    denominator: float,
    *,
    empty: str = "—",
) -> str:
    """按统一的一位小数百分比展示；无样本时显示占位符。"""
    if float(denominator) <= 0:
        return empty
    return f"{safe_rate(numerator, denominator):.1%}"


def rolling_window_cutoff(days: int, now: float) -> float:
    """返回滚动 N 天窗口的起点；N 小于 1 时按 1 天处理。"""
    return float(now) - max(1, int(days)) * SECONDS_PER_DAY


def helpful_rate(summary: Mapping[str, object]) -> float:
    """回答有帮助率 = 有帮助反馈数 / 全部明确反馈数。"""
    return safe_rate(
        int(summary.get("helpful", 0)),
        int(summary.get("total", 0)),
    )


def verification_rates(summary: Mapping[str, object]) -> dict[str, float | int]:
    """计算现场验证口径。

    确认率只以已作出明确结论的“确认 + 排除”为分母；未决单独展示，
    不计入确认率分母，避免把尚未完成的验证误判为知识错误。
    """
    total = max(0, int(summary.get("total", 0)))
    confirmed = max(0, int(summary.get("confirmed", 0)))
    rejected = max(0, int(summary.get("rejected", 0)))
    uncertain = max(0, int(summary.get("uncertain", 0)))
    decided = confirmed + rejected
    return {
        "total": total,
        "decided": decided,
        "confirmed": confirmed,
        "rejected": rejected,
        "uncertain": uncertain,
        "confirmation_rate": safe_rate(confirmed, decided),
        "uncertain_rate": safe_rate(uncertain, total),
        "decision_rate": safe_rate(decided, total),
    }
