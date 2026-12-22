# -*- coding: utf-8 -*-
"""管理员知识库版本库：显式保存、下载、载入与审计。"""

from __future__ import annotations

import streamlit as st

from knowledge_diff import diff_documents, parse_document
from knowledge_editor import FIELD_LABELS
from time_utils import local_datetime
from usage_store import UsageStore, UsageStoreError


def _audit(store: UsageStore, principal: str, action: str, details: dict) -> None:
    try:
        store.record_audit(principal, action, details)
    except UsageStoreError:
        # 审计失败不应破坏已完成的知识库操作，界面会保留操作结果提示。
        return


def render_knowledge_versions(
    administrator: bool,
    principal: str,
    active_bytes: bytes | None,
    active_filename: str,
    case_count: int,
    category_count: int,
    uploaded_present: bool,
    comparison_bytes: bytes | None = None,
    *,
    reviewer: bool | None = None,
) -> None:
    """版本库默认不自动收集上传内容，只有管理员明确保存时才持久化。"""
    can_edit = bool(administrator)
    can_review = can_edit if reviewer is None else bool(reviewer)
    with st.expander("知识库版本", expanded=False):
        if not (can_edit or can_review):
            st.info("知识库版本仅编辑或审核人员可见，普通用户仍可下载当前会话中的知识库。")
            return
        if st.session_state.get("kb_version_notice"):
            st.info(st.session_state["kb_version_notice"])
        try:
            store = UsageStore()
            versions = store.list_knowledge_versions()
        except UsageStoreError as exc:
            st.error(str(exc))
            return

        if active_bytes is not None and can_edit:
            note = st.text_input(
                "版本说明",
                key="kb_version_note",
                max_chars=500,
                placeholder="例如：补充无线排障案例，待评审",
            )
            if st.button(
                "保存当前知识库为版本",
                key="kb_version_save",
                type="primary",
                width="stretch",
            ):
                try:
                    result = store.save_knowledge_version(
                        active_bytes,
                        active_filename or "knowledge_base.json",
                        principal,
                        case_count,
                        category_count,
                        note or "",
                    )
                except UsageStoreError as exc:
                    st.error(str(exc))
                else:
                    _audit(
                        store,
                        principal,
                        "knowledge_version_saved",
                        {
                            "digest": str(result["digest"])[:12],
                            "cases": case_count,
                            "created": result["created"],
                        },
                    )
                    st.session_state["kb_version_notice"] = (
                        "知识库版本已保存。"
                        if result["created"]
                        else "相同内容已存在，已更新版本名称与说明。"
                    )
                    st.rerun()
        else:
            st.caption("载入或上传自定义知识库后可将其显式保存为版本。")

        if not versions:
            st.caption("版本库为空。系统不会自动保存上传内容。")
            return

        def label(version: dict[str, object]) -> str:
            created = local_datetime(
                float(version["created_at"])
            ).strftime("%m-%d %H:%M")
            note_text = f"｜{version['note']}" if version["note"] else ""
            status = {
                "published": "★ 已发布｜",
                "review": "待审核｜",
                "rejected": "已退回｜",
                "draft": "草稿｜",
            }.get(str(version.get("review_status", "draft")), "草稿｜")
            return (
                f"{status}{created}｜{version['filename']}｜"
                f"{version['case_count']} 条案例{note_text}"
            )

        selected_digest = st.selectbox(
            "已保存版本",
            [str(version["digest"]) for version in versions],
            format_func=lambda digest: next(
                label(version)
                for version in versions
                if version["digest"] == digest
            ),
            key="kb_version_selected",
        )
        try:
            selected = store.load_knowledge_version(selected_digest)
        except UsageStoreError as exc:
            st.error(str(exc))
            return
        if selected is None:
            st.error("所选知识库版本不存在。")
            return
        st.caption(
            f"摘要：{selected_digest[:12]}　｜　"
            f"{selected['category_count']} 个分类　｜　"
            f"{selected['size_bytes']} 字节　｜　保存人：{selected['principal']}"
        )
        if comparison_bytes is not None:
            try:
                difference = diff_documents(
                    parse_document(comparison_bytes),
                    parse_document(selected["content"]),
                )
            except (ValueError, UnicodeDecodeError):
                difference = None
            if difference is not None:
                added_col, removed_col, modified_col = st.columns(3)
                added_col.metric("新增案例", len(difference["added"]))
                removed_col.metric("停用案例", len(difference["removed"]))
                modified_col.metric("修改案例", len(difference["modified"]))
                with st.expander("查看当前知识库 → 所选版本差异"):
                    if difference["added"]:
                        st.markdown("**新增：**" + "、".join(difference["added"]))
                    if difference["removed"]:
                        st.markdown("**停用：**" + "、".join(difference["removed"]))
                    for item in difference["modified"]:
                        labels = [FIELD_LABELS.get(field, field) for field in item["fields"]]
                        st.markdown(f"- `{item['id']}`：" + "、".join(labels))
                    if not any((difference["added"], difference["removed"], difference["modified"])):
                        st.caption("所选版本与当前知识库内容一致。")
        if selected["is_published"]:
            st.success(
                f"当前为服务端默认版本，由 {selected['published_by']} 发布。"
            )
            unpublish_confirmed = can_review and st.checkbox(
                "确认取消默认发布：后续新会话将不再自动使用该版本",
                key="kb_version_unpublish_confirm",
            )
            if can_review and st.button(
                "取消服务端默认发布",
                key="kb_version_unpublish",
                disabled=not unpublish_confirmed,
                width="stretch",
            ):
                try:
                    store.unpublish_knowledge_version()
                except UsageStoreError as exc:
                    st.error(str(exc))
                else:
                    _audit(
                        store,
                        principal,
                        "knowledge_version_unpublished",
                        {"digest": selected_digest[:12]},
                    )
                    st.session_state["kb_version_notice"] = "已取消服务端默认版本。"
                    st.rerun()
        else:
            review_status = str(selected.get("review_status", "draft"))
            st.caption(f"当前审核状态：{review_status}")
            review_note = st.text_input(
                "审核或提交说明", key="kb_review_note", max_chars=500
            )
            if (
                can_edit
                and review_status in {"draft", "rejected"}
                and st.button(
                "提交审核", key="kb_version_submit", width="stretch"
                )
            ):
                try:
                    submitted = store.submit_knowledge_version(
                        selected_digest, principal, review_note
                    )
                except UsageStoreError as exc:
                    st.error(str(exc))
                else:
                    if submitted:
                        _audit(store, principal, "knowledge_version_submitted", {"digest": selected_digest[:12]})
                        st.session_state["kb_version_notice"] = "版本已提交审核。"
                        st.rerun()
                    else:
                        st.error("当前状态不能提交审核。")
            elif review_status == "review":
                if not can_review:
                    st.caption("该版本等待审核员处理；当前账号没有审核发布权限。")
                else:
                    st.caption(
                        "发布后将成为后续新会话的服务端默认版本；"
                        "当前已有会话可在本次浏览中继续使用原版本。"
                    )
                    publish_confirmed = st.checkbox(
                        "我已核对版本内容与差异，确认发布为服务端默认版本",
                        key=f"kb_version_publish_confirm_{selected_digest[:12]}",
                    )
                approve_col, reject_col = st.columns(2)
                if can_review and approve_col.button(
                    "审核通过并发布",
                    key="kb_version_approve",
                    type="primary",
                    disabled=not publish_confirmed,
                    width="stretch",
                ):
                    try:
                        approved = store.review_knowledge_version(
                            selected_digest,
                            principal,
                            True,
                            review_note,
                        )
                    except UsageStoreError as exc:
                        st.error(str(exc))
                    else:
                        if approved:
                            _audit(store, principal, "knowledge_version_published", {"digest": selected_digest[:12]})
                            st.session_state["kb_version_notice"] = "审核通过，已发布为服务端默认版本。"
                            st.rerun()
                if can_review and reject_col.button("退回修改", key="kb_version_reject", width="stretch"):
                    try:
                        rejected = store.review_knowledge_version(
                            selected_digest,
                            principal,
                            False,
                            review_note,
                        )
                    except UsageStoreError as exc:
                        st.error(str(exc))
                    else:
                        if rejected:
                            _audit(store, principal, "knowledge_version_rejected", {"digest": selected_digest[:12]})
                            st.session_state["kb_version_notice"] = "版本已退回修改。"
                            st.rerun()
        st.download_button(
            "下载所选版本（JSON）",
            data=selected["content"],
            file_name=str(selected["filename"]),
            mime="application/json",
            width="stretch",
            key="kb_version_download",
        )
        if uploaded_present:
            st.caption("请先移除当前上传文件，再将已保存版本载入当前会话。")
        elif not can_edit:
            st.caption("载入版本到当前会话需要知识库编辑权限。")
        else:
            if st.button(
                "载入所选版本到当前会话",
                key="kb_version_load",
                width="stretch",
            ):
                st.session_state["loaded_kb_version"] = selected_digest
                st.session_state["kb_version_notice"] = (
                    "已载入所选版本；切换时会清理旧诊断与对话上下文。"
                )
                _audit(
                    store,
                    principal,
                    "knowledge_version_loaded",
                    {"digest": selected_digest[:12]},
                )
                st.rerun()
            loaded_override = str(
                st.session_state.get("loaded_kb_version", "")
            )
            if loaded_override and loaded_override != "__builtin__":
                if st.button(
                    "本会话改用内置知识库",
                    key="kb_version_unload",
                    width="stretch",
                ):
                    st.session_state["loaded_kb_version"] = "__builtin__"
                    st.session_state["kb_version_notice"] = (
                        "当前会话已覆盖为内置知识库；不会改变服务端默认版本。"
                    )
                    st.rerun()
            elif loaded_override == "__builtin__":
                if st.button(
                    "恢复使用服务端默认版本",
                    key="kb_version_restore_default",
                    width="stretch",
                ):
                    st.session_state.pop("loaded_kb_version", None)
                    st.session_state["kb_version_notice"] = (
                        "已恢复自动使用服务端默认版本。"
                    )
                    st.rerun()
            elif any(version["is_published"] for version in versions):
                if st.button(
                    "本会话改用内置知识库",
                    key="kb_version_use_builtin",
                    width="stretch",
                ):
                    st.session_state["loaded_kb_version"] = "__builtin__"
                    st.session_state["kb_version_notice"] = (
                        "当前会话已覆盖为内置知识库；不会取消服务端发布。"
                    )
                    st.rerun()
