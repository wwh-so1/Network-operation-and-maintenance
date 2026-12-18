# -*- coding: utf-8 -*-
"""管理员回答质量反馈概览与脱敏导出。"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
import streamlit as st

from time_utils import local_datetime
from usage_store import UsageStore, UsageStoreError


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

    helpful_rate = summary["helpful"] / summary["total"]
    total_col, helpful_col, rate_col = st.columns(3)
    total_col.metric("反馈总数", summary["total"])
    helpful_col.metric("认为有帮助", summary["helpful"])
    rate_col.metric("有帮助占比", f"{helpful_rate:.1%}")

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
                "有帮助占比": f"{values[1] / values[0]:.1%}",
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
                    "有帮助占比": f"{values[1] / values[0]:.1%}"
                    if values[0]
                    else "—",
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
    st.caption("备份包含额度、反馈、审计、私有知识库版本和发布状态，请按敏感文件保管。")
    if st.button("生成状态数据库备份", key="state_backup_generate"):
        try:
            st.session_state["state_backup_bytes"] = store.backup_database()
            st.session_state["state_backup_name"] = (
                "console-state-"
                + datetime.now().strftime("%Y%m%d-%H%M%S")
                + ".sqlite3"
            )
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


def render_model_metrics(administrator: bool) -> None:
    """显示最近 30 天模型逻辑调用的成功率、延迟和重试指标。"""
    st.markdown("### 模型调用运行指标")
    if not administrator:
        st.info("模型调用指标仅对管理员显示。")
        return
    try:
        records = UsageStore().model_call_metrics(30)
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if not records:
        st.caption("还没有已完成的新版模型调用记录。")
        return
    calls = sum(int(item["calls"]) for item in records)
    successful = sum(int(item["success"]) for item in records)
    total_duration = sum(
        float(item["avg_duration_ms"]) * int(item["calls"]) for item in records
    )
    cols = st.columns(4)
    cols[0].metric("逻辑调用", calls)
    cols[1].metric("成功率", f"{successful / calls:.1%}" if calls else "—")
    cols[2].metric("平均耗时", f"{total_duration / calls / 1000:.2f} 秒" if calls else "—")
    cols[3].metric("平均尝试", f"{sum(float(item['avg_attempts']) * int(item['calls']) for item in records) / calls:.2f}" if calls else "—")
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
