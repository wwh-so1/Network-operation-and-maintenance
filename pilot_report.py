# -*- coding: utf-8 -*-
"""团队试运行汇总，只聚合元数据，不包含问答正文。"""

from __future__ import annotations

from metrics_policy import evaluate_metric_alerts
from statistics_standards import (
    format_rate,
    verification_rates,
)
from usage_store import UsageStore


def build_pilot_report(
    store: UsageStore,
    days: int = 30,
    *,
    now: float | None = None,
) -> dict[str, object]:
    """按同一滚动窗口汇总模型、性能、反馈和现场验证。"""
    period_days = max(1, int(days))
    model_metrics = store.model_call_metrics(period_days, now=now)
    performance = store.performance_summary(period_days, now=now)
    verification = store.verification_summary(
        days=period_days,
        now=now,
    )
    alerts = evaluate_metric_alerts(
        model_metrics,
        performance,
    )
    review_priority = [
        str(item["case_id"])
        for item in verification
        if int(item["rejected"]) > int(item["confirmed"])
    ]
    return {
        "days": period_days,
        "model_metrics": model_metrics,
        "performance": performance,
        "alerts": alerts,
        "feedback": store.feedback_summary(
            days=period_days,
            now=now,
        ),
        "verification": verification,
        "review_priority": review_priority,
        "state": store.state_stats(),
    }


def render_pilot_markdown(report: dict[str, object]) -> str:
    """生成便于团队复盘的 Markdown 摘要。"""
    alerts = report.get("alerts", {})
    alert_items = (
        list(alerts.get("alerts", []))
        if isinstance(alerts, dict)
        else []
    )
    feedback = report.get("feedback", {})
    feedback_total = (
        int(feedback.get("total", 0))
        if isinstance(feedback, dict)
        else 0
    )
    helpful = (
        int(feedback.get("helpful", 0))
        if isinstance(feedback, dict)
        else 0
    )
    verification = report.get("verification", [])
    verification_rows = (
        list(verification) if isinstance(verification, list) else []
    )
    verification_sum = {
        "total": sum(int(item.get("total", 0)) for item in verification_rows),
        "confirmed": sum(
            int(item.get("confirmed", 0)) for item in verification_rows
        ),
        "rejected": sum(
            int(item.get("rejected", 0)) for item in verification_rows
        ),
        "uncertain": sum(
            int(item.get("uncertain", 0)) for item in verification_rows
        ),
    }
    verification_stats = verification_rates(verification_sum)
    lines = [
        "# 团队试运行汇总",
        "",
        f"- 统计周期：最近 {report.get('days', 0)} 天",
        f"- 反馈数量：{feedback_total}",
        "- 有帮助占比："
        + (
            format_rate(helpful, feedback_total)
            if feedback_total
            else "暂无反馈"
        ),
        f"- 告警数量：{len(alert_items)}",
        f"- 优先复审案例：{'、'.join(report.get('review_priority', [])) or '无'}",
        "",
        "## 现场验证",
        "",
        f"- 验证次数：{verification_stats['total']}",
        f"- 明确结论：{verification_stats['decided']}",
        "- 确认率（已决）："
        + format_rate(
            verification_stats["confirmed"],
            verification_stats["decided"],
        ),
        "- 未决占比："
        + format_rate(
            verification_stats["uncertain"],
            verification_stats["total"],
        ),
        "",
        "## 模型调用",
        "",
    ]
    model_metrics = report.get("model_metrics", [])
    if isinstance(model_metrics, list) and model_metrics:
        for item in model_metrics:
            lines.append(
                f"- {item.get('model', '未知')}："
                f"{item.get('calls', 0)} 次，成功 {item.get('success', 0)} 次，"
                f"平均 {float(item.get('avg_duration_ms', 0)) / 1000:.2f} 秒"
            )
    else:
        lines.append("- 暂无模型调用记录")
    lines.extend(["", "## 性能阶段", ""])
    performance = report.get("performance", [])
    if isinstance(performance, list) and performance:
        for item in performance:
            lines.append(
                f"- {item.get('component')}.{item.get('operation')}："
                f"{item.get('calls')} 次，P50 {item.get('p50_ms')} ms，"
                f"P95 {item.get('p95_ms')} ms"
            )
    else:
        lines.append("- 暂无性能记录")
    lines.extend(["", "## 告警", ""])
    if alert_items:
        lines.extend(f"- {item}" for item in alert_items)
    else:
        lines.append("- 暂无告警")
    lines.extend(
        [
            "",
            "> 本报告仅聚合调用元数据，不包含问题、回答、密钥、设备口令或现场证据正文。",
            "",
        ]
    )
    return "\n".join(lines)
