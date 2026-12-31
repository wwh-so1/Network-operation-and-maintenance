# -*- coding: utf-8 -*-
"""控制台对话动作、本地降级与用户反馈辅助逻辑。"""

from __future__ import annotations

from collections.abc import Mapping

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


def _assistant_answer_markdown(
    question: str,
    message: Mapping[str, object],
) -> str:
    """生成可下载的单轮诊断回答 Markdown，保留来源与引用核验。"""
    references = [str(item) for item in message.get("references", [])]
    citation = message.get("citation_check", {})
    valid = (
        [str(item) for item in citation.get("valid", [])]
        if isinstance(citation, Mapping)
        else []
    )
    invalid = (
        [str(item) for item in citation.get("invalid", [])]
        if isinstance(citation, Mapping)
        else []
    )
    model = str(message.get("model", "未知"))
    answer_mode = str(message.get("answer_mode", "") or "")
    mode_label = ASSISTANT_MODE_LABELS.get(answer_mode, answer_mode)
    metadata = [
        f"- 原始问题：{str(question or '图片故障诊断').strip()}",
        f"- 回答模型：{model}",
    ]
    if mode_label:
        metadata.append(f"- 回答方式：{mode_label}")
    if references:
        metadata.append("- 参考案例：" + "、".join(references))
    if valid:
        metadata.append("- 引用核验通过：" + "、".join(valid))
    if invalid:
        metadata.append("- 引用核验异常：" + "、".join(invalid))
    if message.get("duration_ms") is not None:
        metadata.append(
            f"- 生成耗时：{float(message['duration_ms']) / 1000:.1f} 秒"
        )
    return "\n".join(
        [
            "# 智能故障诊断回答",
            "",
            *metadata,
            "",
            "## 回答正文",
            "",
            str(message.get("content", "")).strip(),
            "",
            "---",
            "",
            "> 本回答仅用于辅助排障，请结合实际设备状态、日志、变更审批和厂商文档验证。",
            "",
        ]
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
    lines.append("")
    ranked_hits = list(hits)[:3]
    top = ranked_hits[0]
    top_case = top.case
    other_hits = ranked_hits[1:]
    alternative_labels = "、".join(
        f"[{hit.case['id']}] {hit.case['title']}" for hit in other_hits
    )
    if confidence["level"] == "high":
        judgment = (
            f"较可能为“{top_case['title']}”，建议优先验证该方向。"
        )
    elif confidence["level"] == "medium":
        judgment = (
            f"优先按“{top_case['title']}”方向排查，"
            + (
                f"并同步排除 {alternative_labels}；"
                if alternative_labels
                else ""
            )
            + "但仅凭当前描述不能确认根因。"
        )
    else:
        judgment = (
            f"暂不能确定根因，“{top_case['title']}”仅作为弱候选。"
        )
    causes = list(top_case.get("causes", []))[:3]
    actions = list(top_case.get("troubleshooting", []))[:2]
    if not actions:
        actions = list(top_case.get("solutions", []))[:2]
    solutions = list(top_case.get("solutions", []))[:1]
    lines.extend(
        [
            f"### 判断结果：[{top_case['id']}]",
            f"**{judgment}**",
            f"- **置信程度**：{confidence['label']}（最高相似度 "
            f"{float(confidence['top_score']):.1%}）。{confidence['guidance']}",
            f"- **结果来源**：本地知识库案例 [{top_case['id']}]；"
            "原因字段是待现场验证的可能原因。",
            f"- **匹配信息**：综合相似度 {top.score:.1%}"
            f" ｜ 严重程度：{top_case['severity']}"
            f" ｜ 分类：{kb.category_name(top_case['category'])}",
            "",
        ]
    )
    if causes:
        lines.append(
            f"#### 具体可能原因（来源：本地知识库案例 [{top_case['id']}]）"
        )
        for index, cause in enumerate(causes, start=1):
            lines.append(f"{index}. {cause}")
        lines.append("")
    if actions:
        lines.append(
            f"#### 建议先做（来源：本地知识库案例 [{top_case['id']}]）"
        )
        for index, action in enumerate(actions, start=1):
            lines.append(f"{index}. {action}")
        lines.append("")
    if solutions:
        lines.append(
            f"#### 处置方向（来源：本地知识库案例 [{top_case['id']}]）"
        )
        lines.append(f"1. {solutions[0]}")
        lines.append("")
    if other_hits:
        lines.append("#### 鉴别诊断与排除（来源：本地知识库候选）")
        for rank, hit in enumerate(other_hits, start=2):
            case = hit.case
            cause = case["causes"][0] if case.get("causes") else "暂无"
            solution = (
                case["solutions"][0] if case.get("solutions") else "暂无"
            )
            verification = (
                case["troubleshooting"][0]
                if case.get("troubleshooting")
                else solution
            )
            lines.append(
                f"- **{rank}. [{case['id']}] {case['title']}**："
                f"来源：本地知识库案例 [{case['id']}]；"
                f"相似度 {hit.score:.1%}，严重程度 {case['severity']}。"
                f"候选原因：{cause}；鉴别动作：{verification}"
            )
        lines.append("")
    lines.extend(
        [
            "#### 还需补充的信息（来源：系统诊断规则）",
            "1. 故障影响范围：单终端、单 VLAN、单交换机还是整个出口。",
            "2. 设备厂商、型号、软件版本，以及最近一次配置变更。",
            "3. 网关、公网 IP、DNS 的测试结果和原始报错信息。",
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
    lines.append(
        "可在下方打开完整故障诊断，查看全部候选、动态排障向导和执行参数。"
    )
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
