# -*- coding: utf-8 -*-
"""现场验证结果采集与知识质量汇总界面。"""

from __future__ import annotations

import streamlit as st

from statistics_standards import format_rate, verification_rates
from time_utils import local_datetime
from usage_store import UsageStore, UsageStoreError

OUTCOME_LABELS = {
    "confirmed": "已确认是首要原因",
    "rejected": "已排除该案例",
    "uncertain": "仍无法确认",
}


def render_case_verification(
    case_id: str,
    principal: str,
    *,
    key_prefix: str = "diagnosis",
) -> None:
    """在当前首要候选下采集现场验证结论，不保存问题和回答正文。"""
    with st.expander("记录现场验证结果", expanded=False):
        try:
            store = UsageStore()
            records = store.verification_records(case_id=case_id, limit=20)
        except UsageStoreError as exc:
            st.error(str(exc))
            return
        if records:
            confirmed = sum(
                item["outcome"] == "confirmed" for item in records
            )
            rejected = sum(
                item["outcome"] == "rejected" for item in records
            )
            uncertain = sum(
                item["outcome"] == "uncertain" for item in records
            )
            st.caption(
                f"案例 {case_id} 累计验证 {len(records)} 次："
                f"确认 {confirmed}、排除 {rejected}、未决 {uncertain}"
            )
        else:
            st.caption(
                f"案例 {case_id} 尚无现场验证记录。"
            )
        st.caption(
            "结果用于知识库复审和调整候选质量；备注请勿填写密码、密钥或客户敏感信息。"
        )
        with st.form(f"{key_prefix}_verification_form_{case_id}"):
            outcome = st.selectbox(
                "现场结论",
                options=list(OUTCOME_LABELS),
                format_func=OUTCOME_LABELS.get,
                key=f"{key_prefix}_verification_outcome_{case_id}",
            )
            note = st.text_input(
                "脱敏备注（可选）",
                max_chars=500,
                key=f"{key_prefix}_verification_note_{case_id}",
            )
            submitted = st.form_submit_button("保存现场验证结果")
        if submitted:
            try:
                store.record_verification(
                    case_id,
                    principal,
                    str(outcome),
                    str(note),
                )
            except (UsageStoreError, ValueError) as exc:
                st.error(f"保存失败：{exc}")
            else:
                st.session_state["verification_notice"] = (
                    f"案例 {case_id} 的现场验证结果已保存。"
                )
                st.rerun()
        if st.session_state.get("verification_notice"):
            st.success(st.session_state.pop("verification_notice"))


def render_verification_dashboard(administrator: bool) -> None:
    """管理员查看各案例的确认、排除和未决次数。"""
    st.markdown("### 现场验证与知识质量")
    if not administrator:
        st.info("现场验证汇总仅对审计或管理人员显示。")
        return
    try:
        summary = UsageStore().verification_summary()
    except UsageStoreError as exc:
        st.error(str(exc))
        return
    if not summary:
        st.caption("还没有现场验证记录。")
        return
    st.caption(
        "统计范围：全部历史现场验证；确认率仅以“确认 + 排除”为分母，"
        "未决单独统计。"
    )
    st.dataframe(
        [
            {
                "案例": item["case_id"],
                "验证次数": item["total"],
                "确认": item["confirmed"],
                "排除": item["rejected"],
                "未决": item["uncertain"],
                "确认率（已决）": format_rate(
                    int(item["confirmed"]),
                    int(verification_rates(item)["decided"]),
                ),
                "未决占比": format_rate(
                    int(item["uncertain"]),
                    int(item["total"]),
                ),
                "最近验证": local_datetime(
                    float(item["last_verified_at"])
                ).isoformat(timespec="seconds"),
            }
            for item in summary
        ],
        hide_index=True,
        width="stretch",
    )
    rejected = [
        str(item["case_id"])
        for item in summary
        if int(item["rejected"]) > int(item["confirmed"])
    ]
    if rejected:
        st.warning(
            "排除次数高于确认次数，建议优先复审："
            + "、".join(rejected[:20])
        )
