# -*- coding: utf-8 -*-
"""团队试运行汇总，只聚合元数据，不包含问答正文。"""

from __future__ import annotations

from metrics_policy import evaluate_metric_alerts
from usage_store import UsageStore


def build_pilot_report(store: UsageStore, days: int = 30) -> dict[str, object]:
    """汇总模型、性能、反馈、验证和复审候选。"""
    model_metrics = store.model_call_metrics(days)
    performance = store.performance_summary(days)
    verification = store.verification_summary()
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
        "days": max(1, int(days)),
        "model_metrics": model_metrics,
        "performance": performance,
        "alerts": alerts,
        "feedback": store.feedback_summary(),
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
    lines = [
        "# 团队试运行汇总",
        "",
        f"- 统计周期：最近 {report.get('days', 0)} 天",
        f"- 反馈数量：{feedback_total}",
        f"- 有帮助占比：{helpful / feedback_total:.1%}"
        if feedback_total
        else "- 有帮助占比：暂无反馈",
        f"- 告警数量：{len(alert_items)}",
        f"- 优先复审案例：{'、'.join(report.get('review_priority', [])) or '无'}",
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
