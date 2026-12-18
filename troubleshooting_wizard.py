# -*- coding: utf-8 -*-
"""诊断结果下方的交互式排障向导。"""

from __future__ import annotations

import streamlit as st

from knowledge_base import KnowledgeBase
from wizard_core import build_plan, next_state, render_report, resume_after_anomaly


def render_wizard(kb: KnowledgeBase, hit, query: str) -> None:
    case = hit.case
    steps = build_plan(case)
    if not steps:
        return
    case_key = f"{query}|{case['id']}"
    if st.session_state.get("wizard_key") != case_key:
        st.session_state["wizard_key"] = case_key
        st.session_state["wizard_step"] = 0
        st.session_state["wizard_log"] = []
        st.session_state["wizard_status"] = "active"
    step = int(st.session_state["wizard_step"])
    log = list(st.session_state["wizard_log"])
    status = st.session_state["wizard_status"]
    with st.expander("交互式排障向导", expanded=False):
        st.caption(f"基于案例 {case['id']} {case['title']}，每次完成一项检查后再决定下一步。")
        if status == "active" and step < len(steps):
            st.progress((step) / len(steps))
            st.markdown(f"**第 {step + 1} / {len(steps)} 步**")
            st.info(steps[step], icon=":material/fact_check:")
            cols = st.columns(3)
            choice = None
            if cols[0].button("结果正常，继续", key="wizard_normal", width="stretch"):
                choice = "normal"
            if cols[1].button("发现异常", key="wizard_abnormal", width="stretch"):
                choice = "abnormal"
            if cols[2].button("无法验证", key="wizard_unknown", width="stretch"):
                choice = "unknown"
            if choice:
                step, log, status = next_state(case_key, steps, step, log, choice)
                st.session_state["wizard_step"] = step
                st.session_state["wizard_log"] = log
                st.session_state["wizard_status"] = status
                st.rerun()
        elif status == "anomaly":
            st.warning(f"第 {step + 1} 步发现异常，建议先核实以下可能原因：", icon=":material/warning:")
            st.markdown("\n".join(f"- {item}" for item in case.get("causes", [])))
            st.markdown("**建议处置**")
            st.markdown("\n".join(f"- {item}" for item in case.get("solutions", [])))
            if case.get("commands"):
                st.code("\n".join(case["commands"]), language="text")
            st.caption("配置修改前请确认适用设备、影响范围、备份与回退方案。")
            resume_col, finish_col = st.columns(2)
            if resume_col.button("记录异常后继续排查", key="wizard_resume", width="stretch"):
                step, status = resume_after_anomaly(step, len(steps))
                st.session_state["wizard_step"] = step
                st.session_state["wizard_status"] = status
                st.rerun()
            if finish_col.button("结束并生成报告", key="wizard_finish", width="stretch"):
                st.session_state["wizard_status"] = "complete"
                st.rerun()
        else:
            st.success("本次向导检查已完成，可下载报告并结合现场验证。", icon=":material/check_circle:")
        report = render_report(query, case, steps, log)
        st.download_button(
            "下载排障报告（Markdown）",
            data=report.encode("utf-8"),
            file_name=f"troubleshooting-{case['id']}.md",
            mime="text/markdown",
            width="stretch",
            key="wizard_report",
        )
        if log:
            st.markdown("**已完成的检查记录**")
            labels = {"normal": "正常", "abnormal": "发现异常", "unknown": "无法验证"}
            for item in log:
                st.markdown(f"{item['step']}. {item['instruction']}：**{labels[item['result']]}**")
