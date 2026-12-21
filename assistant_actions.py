# -*- coding: utf-8 -*-
"""控制台对话动作、本地降级与用户反馈辅助逻辑。"""

from __future__ import annotations

import streamlit as st

from diagnosis import DiagnosisHit
from image_input import PreparedImage, prepare_images
from knowledge_base import KnowledgeBase
from model_api import (
    ASSISTANT_MODE_LABELS,
    DEFAULT_ASSISTANT_MODE,
    diagnosis_confidence,
)
from ui_theme import queue_scroll_to_anchor
from usage_store import UsageStore, UsageStoreError
from vendor_knowledge import format_local_guidance


def _prepare_chat_images(uploaded_files) -> list[PreparedImage]:
    """读取 Streamlit 上传对象并转换为清理元数据后的模型图片。"""
    items: list[tuple[str, bytes]] = []
    for item in uploaded_files or []:
        name = str(getattr(item, "name", "fault-screenshot"))
        content = item.getvalue()
        items.append((name, content))
    return prepare_images(items)


def _render_image_previews(images) -> None:
    """显示小型会话预览，不展示原始 Base64 或完整图片数据。"""
    for image in images:
        if isinstance(image, PreparedImage):
            preview = image.preview
            caption = f"{image.filename} · {image.width}×{image.height}"
        elif isinstance(image, dict) and image.get("preview"):
            preview = image["preview"]
            caption = (
                f"{image.get('filename', '故障截图')} · "
                f"{image.get('width', '?')}×{image.get('height', '?')}"
            )
        else:
            continue
        if isinstance(preview, (bytes, bytearray)):
            st.image(
                bytes(preview),
                caption=caption,
                width=240,
            )


def _queue_assistant_followup(question: str, mode: str) -> None:
    """把快捷追问放入下一条待发送消息。"""
    st.session_state["assistant_pending"] = question
    st.session_state["assistant_pending_images"] = []
    st.session_state["assistant_pending_mode"] = (
        mode if mode in ASSISTANT_MODE_LABELS else DEFAULT_ASSISTANT_MODE
    )
    st.session_state["assistant_error"] = ""


def _open_full_diagnosis(query: str) -> None:
    """从融合对话跳转到完整诊断页并自动执行同一问题。"""
    clean = str(query or "").strip()
    if not clean:
        return
    st.session_state["query_input"] = clean
    st.session_state["run_requested"] = True
    st.session_state["console_sync_done"] = True
    st.session_state["active_view"] = "故障诊断"
    queue_scroll_to_anchor("diagnosis-results")


def _match_records(hits) -> list[dict[str, object]]:
    """保存可安全放入会话的本地诊断摘要，不复制完整案例正文。"""
    return [
        {
            "id": str(hit.case.get("id", "")),
            "title": str(hit.case.get("title", "")),
            "score": round(float(hit.score), 6),
            "category": str(hit.case.get("category", "")),
            "severity": str(hit.case.get("severity", "")),
            "matched_terms": [
                str(term)
                for term in list(getattr(hit, "matched_terms", []) or [])[:8]
            ],
        }
        for hit in list(hits)[:3]
    ]


def _hits_from_saved_matches(
    kb: KnowledgeBase, matches
) -> list[DiagnosisHit]:
    """在追问中恢复当前诊断主题的本地证据，避免候选无故漂移。"""
    restored: list[DiagnosisHit] = []
    for item in list(matches or [])[:3]:
        case = kb.get_case(str(item.get("id", "")))
        if case is None:
            continue
        score = float(item.get("score", 0.0) or 0.0)
        restored.append(
            DiagnosisHit(
                case=case,
                score=score,
                tfidf_score=0.0,
                fuzzy_score=0.0,
                keyword_score=0.0,
                matched_terms=[
                    str(term)
                    for term in list(item.get("matched_terms", []))[:8]
                ],
            )
        )
    return restored


def _local_diagnosis_reply(
    hits,
    kb: KnowledgeBase,
    *,
    query: str = "",
    image_skipped: bool = False,
    notice: str = "",
) -> str:
    """在模型不可用时生成完整的本地诊断降级结果。"""
    if not hits:
        base = "本地知识库暂未匹配到足够相似的案例。"
        if image_skipped:
            base = "当前未调用视觉模型，图片内容尚未分析；" + base
        if notice:
            base = notice + base
        return (
            base
            + "请补充设备类型、报错信息、影响范围，或配置可用的大模型后继续。"
        )
    lines = []
    if notice:
        lines.append(notice)
    elif image_skipped:
        lines.append("当前未调用视觉模型，图片内容尚未分析；以下是依据文字描述得到的本地匹配结果。")
    else:
        lines.append("当前未调用大模型，以下是基于本地知识库得到的诊断结果。")
    confidence = diagnosis_confidence(hits)
    lines.append(
        f"本地候选置信度：{confidence['label']}（最高相似度 "
        f"{float(confidence['top_score']):.1%}）。{confidence['guidance']}"
    )
    lines.append("")
    for rank, hit in enumerate(list(hits)[:3], start=1):
        case = hit.case
        cause = case["causes"][0] if case.get("causes") else "暂无"
        solution = case["solutions"][0] if case.get("solutions") else "暂无"
        lines.extend(
            [
                f"### {rank}. [{case['id']}] {case['title']}",
                f"- 综合相似度：{hit.score:.1%}",
                f"- 分类：{kb.category_name(case['category'])}；严重程度：{case['severity']}",
                f"- 首要原因：{cause}",
                f"- 首要处置：{solution}",
                "",
            ]
        )
    if query:
        lines.extend(
            format_local_guidance(
                query,
                str(list(hits)[0].case.get("category", "")),
            )
        )
    lines.append("可在下方展开本地证据并进入完整诊断页，查看动态排障向导和执行参数。")
    return "\n".join(lines).strip()


def _record_assistant_feedback(
    message_id: str,
    principal: str,
    helpful: bool,
    references: list[str],
    model: str,
) -> None:
    try:
        UsageStore().save_feedback(
            message_id,
            principal,
            helpful,
            references,
            model,
        )
    except UsageStoreError as exc:
        st.session_state["assistant_feedback_error"] = str(exc)
    else:
        feedback = dict(st.session_state.get("assistant_feedback", {}))
        feedback[message_id] = helpful
        st.session_state["assistant_feedback"] = feedback
        st.session_state["assistant_feedback_error"] = ""


def _record_evaluation_sample(
    message_id: str,
    principal: str,
    query: str,
    answer: str,
    references: list[str],
    model: str,
) -> None:
    try:
        UsageStore().save_evaluation_sample(
            message_id, principal, query, answer, references, model
        )
    except UsageStoreError as exc:
        st.session_state["assistant_feedback_error"] = str(exc)
    else:
        saved = set(st.session_state.get("assistant_sample_ids", []))
        saved.add(message_id)
        st.session_state["assistant_sample_ids"] = saved
