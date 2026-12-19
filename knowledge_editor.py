# -*- coding: utf-8 -*-
"""管理员网页内案例编辑与停用。"""

from __future__ import annotations

import json

import streamlit as st

from knowledge_base import KnowledgeBase, load_knowledge_base_bytes
from knowledge_diff import deactivate_case, parse_document, serialize_document, update_case
from state_helpers import record_audit_safely
from usage_store import UsageStore, UsageStoreError

FIELD_LABELS = {
    "id": "案例编号", "category": "故障分类", "title": "标题",
    "phenomenon": "故障现象", "symptoms": "常见描述（每行一条）",
    "causes": "可能原因（每行一条）", "troubleshooting": "排查思路（每行一条）",
    "solutions": "解决方案（每行一条）", "commands": "相关命令（每行一条）",
    "severity": "严重程度", "frequency": "发生频率", "tags": "标签（每行一条）",
}


def _lines(value: str) -> list[str]:
    return [line.strip() for line in value.splitlines() if line.strip()]


def _save_draft(payload: dict, note: str, principal: str) -> str:
    content = serialize_document(payload)
    validated = load_knowledge_base_bytes(content)
    result = UsageStore().save_knowledge_version(
        content,
        "web-edited-knowledge-base.json",
        principal,
        validated.case_count,
        validated.category_count,
        note,
    )
    return str(result["digest"])


def render_case_editor(
    administrator: bool, principal: str, kb: KnowledgeBase, current_bytes: bytes
) -> None:
    with st.expander("案例编辑与停用", expanded=False):
        if not administrator:
            st.info("案例编辑仅对管理员开放。")
            return
        if st.session_state.get("case_editor_notice"):
            st.success(st.session_state["case_editor_notice"])
        payload = parse_document(current_bytes)
        case_ids = [case["id"] for case in kb.iter_cases()]
        choice = st.selectbox(
            "选择案例", ["__new__", *case_ids],
            format_func=lambda value: "新增案例" if value == "__new__" else value,
            key="case_editor_choice",
        )
        existing = kb.get_case(choice) if choice != "__new__" else None
        default = existing or {
            "id": "", "category": kb.categories[0]["id"], "title": "", "phenomenon": "",
            "symptoms": [], "causes": [], "troubleshooting": [], "solutions": [],
            "commands": [], "severity": "中", "frequency": "中", "tags": [],
        }
        with st.form(key=f"case_editor_form_{choice}", clear_on_submit=False):
            col1, col2, col3 = st.columns([1.2, 1.4, 1])
            case_id = col1.text_input("案例编号", value=str(default["id"]))
            category = col2.selectbox(
                "故障分类", [item["id"] for item in kb.categories],
                index=[item["id"] for item in kb.categories].index(default["category"]),
                format_func=kb.category_name,
            )
            title = col3.text_input("标题", value=str(default["title"]))
            phenomenon = st.text_area("故障现象", value=str(default["phenomenon"]), height=90)
            symptoms = st.text_area("常见描述（每行一条）", value="\n".join(default["symptoms"]))
            causes = st.text_area("可能原因（每行一条）", value="\n".join(default["causes"]))
            troubleshooting = st.text_area("排查思路（每行一条）", value="\n".join(default["troubleshooting"]))
            solutions = st.text_area("解决方案（每行一条）", value="\n".join(default["solutions"]))
            commands = st.text_area("相关命令（每行一条）", value="\n".join(default["commands"]))
            tags = st.text_area("标签（每行一条）", value="\n".join(default["tags"]))
            level1, level2 = st.columns(2)
            severity = level1.selectbox("严重程度", ["高", "中", "低"], index=["高", "中", "低"].index(default["severity"]))
            frequency = level2.selectbox("发生频率", ["高", "中", "低"], index=["高", "中", "低"].index(default["frequency"]))
            note = st.text_input("版本说明", value="网页编辑案例")
            submitted = st.form_submit_button("保存为草稿版本", type="primary", width="stretch")
        if submitted:
            case = {
                "id": case_id.strip(), "category": category, "title": title.strip(),
                "phenomenon": phenomenon.strip(), "symptoms": _lines(symptoms),
                "causes": _lines(causes), "troubleshooting": _lines(troubleshooting),
                "solutions": _lines(solutions), "commands": _lines(commands),
                "severity": severity, "frequency": frequency, "tags": _lines(tags),
            }
            try:
                updated = update_case(payload, case, None if existing is None else choice)
                digest = _save_draft(updated, note, principal)
            except (ValueError, UsageStoreError) as exc:
                st.error(f"保存失败：{exc}")
            else:
                record_audit_safely(
                    UsageStore(),
                    principal,
                    "case_edited_as_draft",
                    {"digest": digest[:12], "case_id": case["id"]},
                )
                st.session_state["loaded_kb_version"] = digest
                st.session_state["case_editor_notice"] = "案例已保存为草稿并在当前会话预览，仍需提交审核后发布。"
                st.rerun()
        if existing is not None:
            st.markdown("---")
            confirmed = st.checkbox("确认从新草稿中停用该案例（原发布版本仍可回滚）", key=f"deactivate_confirm_{choice}")
            if st.button("停用所选案例", key=f"deactivate_{choice}", disabled=not confirmed):
                try:
                    updated = deactivate_case(payload, choice)
                    digest = _save_draft(updated, f"停用案例 {choice}", principal)
                except (ValueError, UsageStoreError) as exc:
                    st.error(f"停用失败：{exc}")
                else:
                    record_audit_safely(
                        UsageStore(),
                        principal,
                        "case_deactivated_as_draft",
                        {"digest": digest[:12], "case_id": choice},
                    )
                    st.session_state["loaded_kb_version"] = digest
                    st.session_state["case_editor_notice"] = f"案例 {choice} 已在新草稿中停用，仍需审核发布。"
                    st.rerun()
