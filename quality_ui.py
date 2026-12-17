# -*- coding: utf-8 -*-
"""管理员回答质量反馈概览与脱敏导出。"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime

import streamlit as st

from usage_store import UsageStore, UsageStoreError


def feedback_csv(records: list[dict[str, object]]) -> bytes:
    """生成不含问题和回答正文的 UTF-8 CSV。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["消息编号", "用户标识", "评价", "引用案例", "模型", "反馈时间"]
    )
    for record in records:
        created = datetime.fromtimestamp(float(record["created_at"])).astimezone()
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
    }
    st.dataframe(
        [
            {
                "时间": datetime.fromtimestamp(
                    float(record["created_at"])
                )
                .astimezone()
                .isoformat(timespec="seconds"),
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
