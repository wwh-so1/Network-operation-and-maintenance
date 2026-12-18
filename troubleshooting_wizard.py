# -*- coding: utf-8 -*-
"""诊断结果下方的动态分支排障向导。"""

from __future__ import annotations

import streamlit as st

from knowledge_base import KnowledgeBase
from wizard_core import (
    build_tree,
    finish_early,
    go_back,
    path_is_valid,
    render_report,
    transition,
)


def _save_state(
    path: list[str],
    log: list[dict[str, object]],
) -> None:
    st.session_state["wizard_path"] = path
    st.session_state["wizard_log"] = log


def render_wizard(kb: KnowledgeBase, hit, query: str) -> None:
    """按当前结果渲染检查、异常聚焦或补充验证节点。"""
    case = hit.case
    tree = build_tree(case)
    if tree is None:
        return
    case_key = f"{query}|{case['id']}"
    path = list(st.session_state.get("wizard_path", []))
    log = list(st.session_state.get("wizard_log", []))
    if (
        st.session_state.get("wizard_key") != case_key
        or not path_is_valid(tree, path, log)
    ):
        st.session_state["wizard_key"] = case_key
        path = [tree.start_id]
        log = []
        _save_state(path, log)
    node = tree.nodes[path[-1]]
    checked = sum(1 for item in log if item.get("kind") == "check")
    progress = (
        1.0
        if node.kind == "complete"
        else min(1.0, checked / max(1, tree.total_checks))
    )

    with st.expander("动态排障向导", expanded=False):
        st.caption(
            f"基于案例 {case['id']} {case['title']}。检查结果会决定进入"
            "后续检查、异常处置或补充验证分支，并可随时回退。"
        )
        st.progress(progress)
        st.caption(
            f"已检查 {checked} 项 · 当前路径："
            + " → ".join(tree.nodes[node_id].heading for node_id in path)
        )

        if node.kind == "check":
            st.markdown(f"**{node.heading}**")
            st.info(node.instruction, icon=":material/fact_check:")
            st.caption("请以设备状态、日志和实际业务表现为依据选择结果。")
        elif node.kind == "finding":
            st.markdown(f"**{node.heading}**")
            st.warning(node.instruction, icon=":material/warning:")
            if node.causes:
                st.markdown("**优先核实的原因**")
                st.markdown("\n".join(f"- {item}" for item in node.causes))
            if node.solutions:
                st.markdown("**对应处置建议**")
                st.markdown("\n".join(f"- {item}" for item in node.solutions))
            if node.commands:
                st.markdown("**用于确认结果的命令**")
                st.code("\n".join(node.commands), language="text")
            st.caption("配置修改前请确认适用设备、影响范围、备份与回退方案。")
        elif node.kind == "verification":
            st.markdown(f"**{node.heading}**")
            st.warning(node.instruction, icon=":material/troubleshoot:")
            if node.commands:
                st.markdown("**可补充证据的命令**")
                st.code("\n".join(node.commands), language="text")
            st.caption(
                "补充验证时优先保留原始输出，并记录采集时间、设备和影响范围。"
            )
        else:
            st.success(
                "本次动态排障路径已结束，可下载报告并结合现场验证。",
                icon=":material/check_circle:",
            )

        if node.options:
            option_columns = st.columns(len(node.options))
            selected_action = None
            for column, option in zip(option_columns, node.options):
                if column.button(
                    option.label,
                    key=f"wizard_{option.action}",
                    width="stretch",
                ):
                    selected_action = option.action
            if selected_action is not None:
                next_id, entry = transition(tree, node.id, selected_action)
                path.append(next_id)
                log.append(entry)
                _save_state(path, log)
                st.rerun()

        if node.kind != "complete":
            back_column, finish_column = st.columns(2)
            if back_column.button(
                "返回上一步",
                key="wizard_back",
                width="stretch",
                disabled=len(path) <= 1,
            ):
                path, log = go_back(path, log)
                _save_state(path, log)
                st.rerun()
            if finish_column.button(
                "结束并生成当前报告",
                key="wizard_finish",
                width="stretch",
            ):
                next_id, entry = finish_early(tree, node.id)
                path.append(next_id)
                log.append(entry)
                _save_state(path, log)
                st.rerun()

        report = render_report(query, case, tree, path, log)
        st.download_button(
            "下载排障报告（Markdown）",
            data=report.encode("utf-8"),
            file_name=f"troubleshooting-{case['id']}.md",
            mime="text/markdown",
            width="stretch",
            key="wizard_report",
        )
        if log:
            st.markdown("**决策记录**")
            for index, item in enumerate(log, start=1):
                st.markdown(
                    f"{index}. {item['instruction']}："
                    f"**{item['result_label']}**"
                )
