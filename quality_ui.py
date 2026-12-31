# -*- coding: utf-8 -*-
"""管理员回答质量反馈概览与脱敏导出。"""

from __future__ import annotations

import csv
import io
import os
from collections import defaultdict
from datetime import datetime

import streamlit as st

from statistics_standards import (
    MODEL_METRICS_WINDOW_DAYS,
    format_rate,
    safe_rate,
)
from time_utils import local_datetime
from usage_store import UsageStore, UsageStoreError


def summarize_model_metrics(
    records: list[dict[str, object]],
    *,
    success_rate_threshold: float = 0.9,
    slow_duration_ms: float = 30_000,
) -> dict[str, object]:
    """汇总模型调用指标并生成可配置的可靠性告警。"""
    calls = sum(int(item.get("calls", 0)) for item in records)
    successful = sum(int(item.get("success", 0)) for item in records)
    total_duration = sum(
        float(item.get("avg_duration_ms", 0)) * int(item.get("calls", 0))
        for item in records
    )
    total_attempts = sum(
        float(item.get("avg_attempts", 0)) * int(item.get("calls", 0))
        for item in records
    )
    success_rate = safe_rate(successful, calls)
    average_duration = total_duration / calls if calls else 0.0
    average_attempts = total_attempts / calls if calls else 0.0
    alerts: list[str] = []
    if calls and success_rate < success_rate_threshold:
        alerts.append(
            f"模型调用成功率 {format_rate(successful, calls)} 低于阈值 "
            f"{success_rate_threshold:.1%}"
        )
    if calls and average_duration > slow_duration_ms:
        alerts.append(
            f"模型平均耗时 {average_duration / 1000:.2f} 秒超过阈值 "
            f"{slow_duration_ms / 1000:.2f} 秒"
        )
    return {
        "calls": calls,
        "successful": successful,
        "success_rate": success_rate,
        "average_duration_ms": average_duration,
        "average_attempts": average_attempts,
        "prompt_tokens": sum(
            int(item.get("prompt_tokens", 0)) for item in records
        ),
        "completion_tokens": sum(
            int(item.get("completion_tokens", 0)) for item in records
        ),
        "alerts": alerts,
    }


def state_backup_filename(now: datetime | None = None) -> str:
    """生成带本地时间戳的状态数据库备份文件名。"""
    current = datetime.now() if now is None else now
    return "console-state-" + current.strftime("%Y%m%d-%H%M%S") + ".sqlite3"


def feedback_csv(records: list[dict[str, object]]) -> bytes:
    """生成不含问题和回答正文的 UTF-8 CSV。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["消息编号", "用户标识", "评价", "引用案例", "模型", "反馈时间"]
    )
    for record in records:
        created = local_datetime(float(record["created_at"]))
        writer.writerow(
            [
                record["message_id"],
                record["principal"],
                "有帮助" if record["helpful"] else "未解决",
                "、".join(record.get("references", [])),
                record["model"],
                created.isoformat(timespec="seconds"),
            ]
        )
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def render_feedback_dashboard(administrator: bool) -> None:
    """仅在管理员已验证时展示汇总、模型分布和导出入口。"""
    st.markdown("### 回答质量反馈")
    if not administrator:
        st.info("反馈明细仅对管理员显示。")
        return
    try:
        store = UsageStore()
        summary = store.feedback_summary()
        records = store.feedback_records()
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if summary["total"] == 0:
        st.caption("还没有用户反馈。对话回答下方的“有帮助／未解决”会汇总到这里。")
        return

    total_col, helpful_col, rate_col = st.columns(3)
    total_col.metric("反馈总数", summary["total"])
    helpful_col.metric("认为有帮助", summary["helpful"])
    rate_col.metric(
        "有帮助占比",
        format_rate(summary["helpful"], summary["total"]),
    )
    st.caption("统计范围：全部历史明确反馈；未评价回答不计入分母。")

    by_model: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for record in records:
        model = str(record["model"])
        by_model[model][0] += 1
        if record["helpful"]:
            by_model[model][1] += 1
    st.markdown("**按模型统计**")
    st.dataframe(
        [
            {
                "模型": model,
                "反馈数": values[0],
                "有帮助": values[1],
                "有帮助占比": format_rate(values[1], values[0]),
            }
            for model, values in sorted(by_model.items())
        ],
        hide_index=True,
        width="stretch",
    )
    by_reference: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for record in records:
        references = record.get("references", [])
        if not isinstance(references, list):
            continue
        for case_id in references:
            by_reference[str(case_id)][0] += 1
            if record["helpful"]:
                by_reference[str(case_id)][1] += 1
    if by_reference:
        st.markdown("**按引用案例统计**")
        st.dataframe(
            [
                {
                    "案例编号": case_id,
                    "被引用次数": values[0],
                    "有帮助": values[1],
                    "未解决": values[0] - values[1],
                    "有帮助占比": format_rate(values[1], values[0]),
                }
                for case_id, values in sorted(
                    by_reference.items(),
                    key=lambda item: (
                        item[1][1] / item[1][0] if item[1][0] else 1,
                        -item[1][0],
                        item[0],
                    ),
                )
            ],
            hide_index=True,
            width="stretch",
        )
    st.download_button(
        "导出脱敏反馈明细（CSV）",
        data=feedback_csv(records),
        file_name="assistant_feedback.csv",
        mime="text/csv",
        width="stretch",
    )
    st.caption("导出内容只含消息编号、用户标识、评价、引用案例、模型和时间，不含问答正文。")


def render_audit_dashboard(administrator: bool) -> None:
    """显示关键管理操作的时间、身份与无密钥摘要。"""
    st.markdown("### 管理操作审计")
    if not administrator:
        st.info("操作审计仅对管理员显示。")
        return
    try:
        records = UsageStore().audit_records(100)
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if not records:
        st.caption("还没有管理操作记录。")
        return
    action_labels = {
        "model_config_saved": "保存模型配置",
        "model_config_reset": "恢复服务端模型配置",
        "knowledge_version_saved": "保存知识库版本",
        "knowledge_version_loaded": "载入知识库版本",
        "knowledge_version_published": "发布服务端默认版本",
        "knowledge_version_unpublished": "取消服务端默认版本",
        "knowledge_version_submitted": "提交知识库审核",
        "knowledge_version_rejected": "退回知识库版本",
        "api_client_created": "创建 API 调用方",
        "api_client_updated": "更新 API 调用方",
        "api_client_revoked": "吊销 API 调用方",
    }
    st.dataframe(
        [
            {
                "时间": local_datetime(
                    float(record["created_at"])
                ).isoformat(timespec="seconds"),
                "用户": record["principal"],
                "操作": action_labels.get(
                    str(record["action"]), str(record["action"])
                ),
                "摘要": ", ".join(
                    f"{key}={value}"
                    for key, value in record["details"].items()
                ),
            }
            for record in records
        ],
        hide_index=True,
        width="stretch",
    )


def render_api_client_dashboard(
    administrator: bool, principal: str = "管理员"
) -> None:
    """管理员创建、限额、观察和吊销独立 API 调用方。"""
    st.markdown("### API 调用方与限流")
    if not administrator:
        st.info("API 调用方、额度和吊销状态仅对管理员显示。")
        return
    try:
        store = UsageStore()
        records = store.api_client_records()
    except UsageStoreError as exc:
        st.error(str(exc))
        return

    if st.session_state.get("api_client_notice"):
        st.warning(st.session_state.pop("api_client_notice"))

    def record_change(
        action: str, details: dict[str, object]
    ) -> None:
        try:
            store.record_audit(principal, action, details)
        except UsageStoreError as exc:
            st.session_state["api_client_notice"] = (
                f"调用方设置已经生效，但审计记录写入失败：{exc}"
            )

    one_time = st.session_state.get("new_api_client_secret")
    if isinstance(one_time, dict) and one_time.get("secret"):
        st.warning("新密钥只显示这一次。请在关闭或刷新会话前保存到受保护的密钥管理系统。")
        st.code(str(one_time["secret"]), language=None)
        st.caption(f"调用方编号：{one_time.get('client_id', '')}")
        if st.button("我已保存，关闭密钥显示", key="api_client_secret_close"):
            st.session_state.pop("new_api_client_secret", None)
            st.rerun()

    if records:
        st.caption(
            "请求先通过分钟突发限制，再检查小时额度和并发上限。"
            "上限填 0 表示不限制；状态库只保存密钥摘要，不保存明文。"
        )
        st.dataframe(
            [
                {
                    "调用方": item["display_name"],
                    "编号": item["client_id"],
                    "状态": "启用" if item["enabled"] else "已吊销",
                    "本分钟": f"{item['minute_used']} / {item['requests_per_minute'] or '不限'}",
                    "本小时": f"{item['hour_used']} / {item['requests_per_hour'] or '不限'}",
                    "并发": f"{item['active']} / {item['max_concurrency'] or '不限'}",
                    "最近使用": local_datetime(float(item["last_used_at"])).isoformat(
                        timespec="seconds"
                    )
                    if item["last_used_at"]
                    else "从未",
                }
                for item in records
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("还没有调用方。可创建新调用方，或通过 OPS_API_KEY／OPS_API_KEYS 启动时登记。")

    create_expander = st.expander(
        "创建新的 API 调用方", expanded=not records
    )
    with create_expander:
        with st.form("api_client_create_form", clear_on_submit=False):
            display_name = st.text_input(
                "调用方名称",
                placeholder="例如：监控平台生产环境",
                max_chars=100,
                key="api_client_create_name",
            )
            create_columns = st.columns(3)
            create_minute = create_columns[0].number_input(
                "每分钟请求上限",
                min_value=0,
                max_value=60_000,
                value=60,
                step=1,
                key="api_client_create_minute",
            )
            create_hour = create_columns[1].number_input(
                "每小时请求上限",
                min_value=0,
                max_value=1_000_000,
                value=1_000,
                step=10,
                key="api_client_create_hour",
            )
            create_concurrency = create_columns[2].number_input(
                "并发请求上限",
                min_value=0,
                max_value=1_000,
                value=2,
                step=1,
                key="api_client_create_concurrency",
            )
            if st.form_submit_button("生成调用方和一次性密钥", width="stretch"):
                try:
                    record, secret = store.create_api_client(
                        display_name,
                        requests_per_minute=int(create_minute),
                        requests_per_hour=int(create_hour),
                        max_concurrency=int(create_concurrency),
                    )
                    st.session_state["new_api_client_secret"] = {
                        "client_id": record["client_id"],
                        "secret": secret,
                    }
                    record_change(
                        "api_client_created",
                        {
                            "client_id": record["client_id"],
                            "requests_per_minute": int(create_minute),
                            "requests_per_hour": int(create_hour),
                            "max_concurrency": int(create_concurrency),
                        },
                    )
                    st.rerun()
                except UsageStoreError as exc:
                    st.error(str(exc))

    if records:
        labels = {
            str(item["client_id"]): (
                f"{item['display_name']}（{item['client_id']}）"
                + ("" if item["enabled"] else " · 已吊销")
            )
            for item in records
        }
        selected_id = st.selectbox(
            "管理现有调用方",
            options=list(labels),
            format_func=labels.get,
            key="api_client_manage_selected",
        )
        selected = next(
            item for item in records if item["client_id"] == selected_id
        )
        with st.form("api_client_update_form", clear_on_submit=False):
            enabled = st.checkbox(
                "启用该调用方",
                value=bool(selected["enabled"]),
                key=f"api_client_enabled_{selected_id}",
            )
            update_columns = st.columns(3)
            update_minute = update_columns[0].number_input(
                "每分钟请求上限",
                min_value=0,
                max_value=60_000,
                value=int(selected["requests_per_minute"]),
                step=1,
                key=f"api_client_minute_{selected_id}",
            )
            update_hour = update_columns[1].number_input(
                "每小时请求上限",
                min_value=0,
                max_value=1_000_000,
                value=int(selected["requests_per_hour"]),
                step=10,
                key=f"api_client_hour_{selected_id}",
            )
            update_concurrency = update_columns[2].number_input(
                "并发请求上限",
                min_value=0,
                max_value=1_000,
                value=int(selected["max_concurrency"]),
                step=1,
                key=f"api_client_concurrency_{selected_id}",
            )
            if st.form_submit_button("保存调用方设置", width="stretch"):
                try:
                    store.configure_api_client(
                        selected_id,
                        enabled=bool(enabled),
                        requests_per_minute=int(update_minute),
                        requests_per_hour=int(update_hour),
                        max_concurrency=int(update_concurrency),
                    )
                    record_change(
                        "api_client_updated",
                        {
                            "client_id": selected_id,
                            "enabled": bool(enabled),
                            "requests_per_minute": int(update_minute),
                            "requests_per_hour": int(update_hour),
                            "max_concurrency": int(update_concurrency),
                        },
                    )
                    st.rerun()
                except UsageStoreError as exc:
                    st.error(str(exc))
        revoke_confirmed = (
            selected["enabled"]
            and st.checkbox(
                f"确认吊销 {selected['display_name']}："
                "后续请求会立即被拒绝，可在本页重新启用",
                key=f"api_client_revoke_confirm_{selected_id}",
            )
        )
        if selected["enabled"] and st.button(
            f"立即吊销 {selected['display_name']}",
            key=f"api_client_revoke_{selected_id}",
            disabled=not revoke_confirmed,
        ):
            try:
                store.configure_api_client(
                    selected_id,
                    enabled=False,
                    requests_per_minute=int(selected["requests_per_minute"]),
                    requests_per_hour=int(selected["requests_per_hour"]),
                    max_concurrency=int(selected["max_concurrency"]),
                )
                record_change(
                    "api_client_revoked",
                    {"client_id": selected_id},
                )
                st.rerun()
            except UsageStoreError as exc:
                st.error(str(exc))


def render_state_maintenance(administrator: bool) -> None:
    """管理员查看状态库占用并按需生成一致性备份。"""
    st.markdown("### 状态数据库维护")
    if not administrator:
        st.info("状态数据库维护仅对管理员开放。")
        return
    try:
        store = UsageStore()
        stats = store.state_stats()
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    columns = st.columns(4)
    columns[0].metric("知识库版本", stats["knowledge_versions"])
    columns[1].metric("版本占用", f"{stats['knowledge_version_bytes'] / 1024:.0f} KB")
    columns[2].metric("反馈记录", stats["feedback"])
    columns[3].metric("审计记录", stats["audit_events"])
    st.caption(
        f"当前登记 {stats['api_clients']} 个 API 调用方，保留 {stats['api_request_log']} 条"
        "一小时内的接口调用记录。备份包含密钥摘要、额度、并发租约、反馈、审计、私有知识库"
        "版本和发布状态，请按敏感文件保管。"
    )
    if st.button("生成状态数据库备份", key="state_backup_generate"):
        try:
            st.session_state["state_backup_bytes"] = store.backup_database()
            st.session_state["state_backup_name"] = state_backup_filename()
        except UsageStoreError as exc:
            st.error(str(exc))
    if st.session_state.get("state_backup_bytes"):
        st.download_button(
            "下载状态数据库备份",
            data=st.session_state["state_backup_bytes"],
            file_name=st.session_state.get("state_backup_name", "console-state.sqlite3"),
            mime="application/vnd.sqlite3",
            width="stretch",
            key="state_backup_download",
        )
    st.code(
        "python scripts/manage_state.py backup --output console-backup.sqlite3\n"
        "python scripts/manage_state.py stats\n"
        "python scripts/manage_state.py prune --audit-days 365 --feedback-days 365 --keep-unpublished 50",
        language="powershell",
    )


def render_model_metrics(administrator: bool, *, config=None) -> None:
    """显示最近 30 天模型逻辑调用的成功率、延迟和重试指标。"""
    st.markdown("### 模型调用运行指标")
    if not administrator:
        st.info("模型调用指标仅对管理员显示。")
        return
    try:
        records = UsageStore().model_call_metrics(
            MODEL_METRICS_WINDOW_DAYS
        )
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if not records:
        st.caption("还没有已完成的新版模型调用记录。")
        return
    try:
        success_threshold = float(
            os.environ.get("MODEL_METRICS_MIN_SUCCESS_RATE", "0.9")
        )
        slow_duration = float(
            os.environ.get("MODEL_METRICS_SLOW_MS", "30000")
        )
    except ValueError:
        success_threshold = 0.9
        slow_duration = 30_000
    summary = summarize_model_metrics(
        records,
        success_rate_threshold=success_threshold,
        slow_duration_ms=slow_duration,
    )
    calls = int(summary["calls"])
    cols = st.columns(4)
    cols[0].metric("逻辑调用", calls)
    cols[1].metric(
        "成功率",
        f"{float(summary['success_rate']):.1%}" if calls else "—",
    )
    cols[2].metric(
        "平均耗时",
        f"{float(summary['average_duration_ms']) / 1000:.2f} 秒"
        if calls
        else "—",
    )
    cols[3].metric(
        "平均尝试",
        f"{float(summary['average_attempts']):.2f}" if calls else "—",
    )
    for alert in summary["alerts"]:
        st.warning(str(alert))
    if config is not None and (
        float(getattr(config, "input_cost_per_million", 0)) > 0
        or float(getattr(config, "output_cost_per_million", 0)) > 0
    ):
        estimated_cost = (
            int(summary["prompt_tokens"])
            / 1_000_000
            * float(config.input_cost_per_million)
            + int(summary["completion_tokens"])
            / 1_000_000
            * float(config.output_cost_per_million)
        )
        st.metric(
            "按当前单价估算费用",
            f"{estimated_cost:.2f} {config.cost_currency}",
        )
        st.caption("估算费用仅按当前模型单价计算，不代表供应商实际账单。")
    st.dataframe(
        [
            {
                "模型": item["model"],
                "调用数": item["calls"],
                "成功": item["success"],
                "平均耗时（毫秒）": round(float(item["avg_duration_ms"]), 1),
                "平均尝试": round(float(item["avg_attempts"]), 2),
                "输入令牌": item["prompt_tokens"],
                "输出令牌": item["completion_tokens"],
            }
            for item in records
        ],
        hide_index=True,
        width="stretch",
        alt="最近三十天各模型的调用量、成功率、延迟、重试次数和令牌统计",
    )


def render_evaluation_samples(administrator: bool) -> None:
    st.markdown("### 用户确认的评测样本")
    if not administrator:
        st.info("评测样本仅管理员可见。")
        return
    try:
        samples = UsageStore().evaluation_samples()
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if not samples:
        st.caption("还没有用户主动提交的脱敏样本。模型回答下方提供独立的确认保存入口。")
        return
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["消息编号", "问题", "模型回答", "引用案例", "模型", "时间"])
    for sample in samples:
        writer.writerow([
            sample["message_id"], sample["query"], sample["answer"],
            "、".join(sample["references"]), sample["model"],
            local_datetime(float(sample["created_at"])).isoformat(timespec="seconds"),
        ])
    st.caption(f"当前共有 {len(samples)} 条经用户确认保存的样本，可能包含业务信息，请按内部数据管理。")
    st.download_button(
        "导出评测样本（CSV）",
        data=("\ufeff" + buffer.getvalue()).encode("utf-8"),
        file_name="evaluation_samples.csv",
        mime="text/csv",
        width="stretch",
    )
