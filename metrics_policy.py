# -*- coding: utf-8 -*-
"""模型与接口性能指标的可配置告警策略。"""

from __future__ import annotations

from statistics_standards import format_rate, safe_rate


def evaluate_metric_alerts(
    model_metrics: list[dict[str, object]],
    performance: list[dict[str, object]],
    *,
    min_success_rate: float = 0.9,
    max_avg_ms: float = 30_000,
    max_p95_ms: float = 30_000,
    min_calls: int = 1,
) -> dict[str, object]:
    """返回模型汇总和性能百分位告警，不包含任何请求正文。"""
    calls = sum(int(item.get("calls", 0)) for item in model_metrics)
    successful = sum(int(item.get("success", 0)) for item in model_metrics)
    total_duration = sum(
        float(item.get("avg_duration_ms", 0)) * int(item.get("calls", 0))
        for item in model_metrics
    )
    success_rate = safe_rate(successful, calls)
    average_ms = total_duration / calls if calls else 0.0
    alerts: list[str] = []
    if calls >= min_calls and success_rate < min_success_rate:
        alerts.append(
            f"模型成功率 {format_rate(successful, calls)} "
            f"低于阈值 {min_success_rate:.1%}"
        )
    if calls >= min_calls and average_ms > max_avg_ms:
        alerts.append(
            f"模型平均耗时 {average_ms:.1f} ms 超过阈值 {max_avg_ms:.1f} ms"
        )
    for item in performance:
        item_calls = int(item.get("calls", 0))
        p95 = float(item.get("p95_ms", 0))
        if item_calls >= min_calls and p95 > max_p95_ms:
            alerts.append(
                f"{item.get('component', '')}.{item.get('operation', '')} "
                f"P95 {p95:.1f} ms 超过阈值 {max_p95_ms:.1f} ms"
            )
    return {
        "model_calls": calls,
        "success_rate": success_rate,
        "average_ms": average_ms,
        "alerts": alerts,
        "ok": not alerts,
    }
