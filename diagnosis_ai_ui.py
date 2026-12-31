# -*- coding: utf-8 -*-
"""故障诊断页的大模型综合研判服务与界面。"""

from __future__ import annotations

import hashlib
import json
import logging

import streamlit as st

from model_api import (
    ModelAPIError,
    ModelConfig,
    ModelConfigurationError,
    ModelRouter,
    build_diagnosis_messages,
    token_usage_summary,
    validate_case_citations,
)
from grounding import validate_answer_grounding
from usage_store import UsageStore, UsageStoreError

logger = logging.getLogger("diagnosis_ai_ui")
logger.setLevel(logging.INFO)

DIAGNOSIS_AI_KIND = "diagnosis"
DIAGNOSIS_REQUIRED_SECTIONS = (
    "## 初步研判",
    "## 案例证据与引用",
    "## 鉴别诊断与排除",
    "## 仍需补充的现场信息",
    "## 建议验证顺序",
    "## 变更风险与回退",
)


class DiagnosisAIQuotaError(RuntimeError):
    """综合研判被调用额度或冷却策略阻止。"""

    def __init__(self, reason: str, retry_after: int) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after = max(0, int(retry_after))


def diagnosis_ai_signature(
    query: str,
    hits,
    config: ModelConfig,
    evidence_context: str = "",
) -> str:
    """生成不包含密钥的会话结果标识。"""
    payload = {
        "query": str(query),
        "hits": [
            [
                str(hit.case.get("id", "")),
                round(float(hit.score), 6),
            ]
            for hit in list(hits)[:3]
        ],
        "api_url": config.api_url,
        "model": config.model,
        "evidence_digest": hashlib.sha256(
            str(evidence_context or "").encode("utf-8")
        ).hexdigest()[:24],
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def missing_diagnosis_sections(answer: str) -> list[str]:
    """列出模型回答缺少的固定标题。"""
    return [
        heading
        for heading in DIAGNOSIS_REQUIRED_SECTIONS
        if heading not in answer
    ]


def analyze_diagnosis(
    config: ModelConfig,
    principal: str,
    query: str,
    hits,
    *,
    usage_store: UsageStore | None = None,
    router_factory=ModelRouter,
    on_delta=None,
    evidence_context: str = "",
) -> dict[str, object]:
    """执行一次受额度保护的故障综合研判。"""
    if not config.is_ready:
        raise ModelConfigurationError("模型配置尚未完成。")
    store = usage_store or UsageStore()
    reservation = store.reserve_model_call(
        principal,
        config.max_requests_per_hour,
        DIAGNOSIS_AI_KIND,
        daily_token_limit=config.daily_token_limit,
    )
    if not reservation.allowed:
        raise DiagnosisAIQuotaError(
            reservation.reason, reservation.retry_after
        )
    router = None
    parts: list[str] = []

    def finish_failed() -> None:
        try:
            store.finish_model_call(
                reservation.event_id,
                model=router.model_used if router is not None else "",
                duration_ms=router.duration_ms if router is not None else 0,
                attempts=(
                    max(1, router.total_attempts)
                    if router is not None
                    else 1
                ),
                success=False,
                usage=router.usage if router is not None else None,
            )
        except UsageStoreError:
            pass

    try:
        router = router_factory(config)
        messages = build_diagnosis_messages(
            query,
            hits,
            max_input_chars=config.max_input_chars,
            evidence_context=evidence_context,
        )
        for delta in router.stream(messages):
            if not delta:
                continue
            parts.append(delta)
            if on_delta is not None:
                on_delta("".join(parts))
        answer = "".join(parts).strip()
        if not answer:
            raise ModelAPIError("模型未返回有效研判内容。")
    except (ModelAPIError, ModelConfigurationError, ValueError):
        finish_failed()
        raise
    except Exception as exc:
        logger.error(
            "diagnosis_analysis_failed error_type=%s",
            type(exc).__name__,
        )
        finish_failed()
        raise

    references = [
        str(hit.case["id"]) for hit in list(hits)[:3]
    ]
    citation_check = validate_case_citations(answer, references)
    grounding_check = validate_answer_grounding(
        answer,
        references,
        [hit.case for hit in list(hits)[:3]],
    )
    try:
        store.finish_model_call(
            reservation.event_id,
            model=router.model_used if router is not None else config.model,
            duration_ms=router.duration_ms,
            attempts=max(1, router.total_attempts),
            success=True,
            usage=router.usage,
        )
    except UsageStoreError:
        pass
    return {
        "answer": answer,
        "model": router.model_used,
        "fallback_used": router.fallback_used,
        "references": references,
        "citation_check": citation_check,
        "grounding_check": grounding_check,
        "missing_sections": missing_diagnosis_sections(answer),
        "duration_ms": round(router.duration_ms, 1),
        "attempts": router.total_attempts,
        "evidence_used": bool(str(evidence_context or "").strip()),
    }


def diagnosis_report(
    query: str,
    hits,
    result: dict[str, object],
) -> bytes:
    """生成只包含本次研判与候选依据的 Markdown 报告。"""
    candidates = [
        f"[{hit.case.get('id', '')}] {hit.case.get('title', '')}"
        f"（相似度 {hit.score:.3f}）"
        for hit in list(hits)[:3]
    ]
    citation = result.get("citation_check", {})
    valid_items = [
        str(item) for item in citation.get("valid", [])
    ]
    reference_items = [
        str(item)
        for item in (
            result.get("references")
            or [hit.case.get("id", "") for hit in list(hits)[:3]]
        )
    ]
    valid = "、".join(valid_items) or "无"
    invalid = "、".join(citation.get("invalid", [])) or "无"
    grounding = result.get("grounding_check", {})
    unsupported = "、".join(
        str(item.get("case_id", ""))
        for item in grounding.get("unsupported", [])
        if isinstance(item, dict)
    ) or "无"
    missing_sections = "、".join(
        str(item) for item in result.get("missing_sections", [])
    ) or "无"
    lines = [
        "# 故障诊断大模型综合研判",
        "",
        f"- 原始故障：{query}",
        f"- 最终模型：{result.get('model', '')}",
        f"- 是否使用备用模型：{'是' if result.get('fallback_used') else '否'}",
        f"- 调用耗时：{result.get('duration_ms', 0)} 毫秒",
        f"- 引用核验通过：{valid}",
        f"- 引用核验异常：{invalid}",
        f"- 候选覆盖：{len(set(valid_items))}/{len(reference_items)}",
        f"- 证据一致性状态：{grounding.get('status', '未检查')}",
        f"- 证据一致性强度：{grounding.get('confidence', 'none')}"
        f"（得分 {float(grounding.get('grounding_score', 0)):.3f}）",
        f"- 证据支撑率：{float(grounding.get('support_rate', 0)):.1%}",
        f"- 证据偏弱引用：{unsupported}",
        f"- 缺失章节：{missing_sections}",
        f"- 已使用只读现场证据：{'是' if result.get('evidence_used') else '否'}",
        "",
        "## 本地候选案例",
        "",
        *(f"- {item}" for item in candidates),
        "",
        str(result.get("answer", "")).strip(),
        "",
        "> 模型研判仅用于辅助排查，请结合实际设备状态、日志、变更审批和厂商文档验证。",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_diagnosis_ai(
    config: ModelConfig,
    config_error: str,
    principal: str,
    query: str,
    hits,
    evidence_context: str = "",
) -> None:
    """在故障诊断结果中渲染大模型综合研判入口和结果。"""
    hit_list = list(hits)
    if not hit_list:
        return
    if config_error:
        st.warning(f"模型配置无效，综合研判暂不可用：{config_error}")
        return
    if not config.is_ready:
        missing = "、".join(config.missing_field_labels)
        st.caption(
            f"大模型综合研判未启用；配置{missing}后可生成结构化综合判断，"
            "不影响以上本地诊断与排障向导。"
        )
        return
    with st.container(border=True, key="diagnosis_ai_panel"):
        st.markdown("### 大模型综合研判")
        st.caption(
            "本地案例排序完成后，可调用当前模型生成综合判断。"
            "发送内容包含故障描述和本地前 3 条候选案例，调用计入同一小时额度。"
        )
        if evidence_context:
            st.caption("已接入脱敏后的只读现场证据；其中的命令不会自动执行。")

        signature = diagnosis_ai_signature(
            query,
            hit_list,
            config,
            evidence_context,
        )
        if st.session_state.get("diagnosis_ai_signature") != signature:
            st.session_state["diagnosis_ai_signature"] = signature
            st.session_state.pop("diagnosis_ai_result", None)
            st.session_state.pop("diagnosis_ai_error", None)

        try:
            store = UsageStore()
            snapshot = store.usage_snapshot(
                principal,
                config.max_requests_per_hour,
                daily_token_limit=config.daily_token_limit,
            )
            usage_error = ""
        except UsageStoreError as exc:
            snapshot = {"remaining": 0, "quota_retry_after": 0}
            usage_error = str(exc)
        quota_blocked = bool(
            usage_error
            or (
                config.max_requests_per_hour > 0
                and snapshot["remaining"] == 0
            )
            or (
                config.daily_token_limit > 0
                and snapshot["daily_token_remaining"] == 0
            )
        )
        if config.max_requests_per_hour > 0:
            st.caption(
                f"当前账号最近一小时还可调用 {max(0, snapshot['remaining'])} 次；"
                "综合研判与控制台对话共用额度。"
            )
        st.caption(token_usage_summary(config, snapshot))
        if usage_error:
            st.error(usage_error)
        elif quota_blocked:
            token_exhausted = bool(
                config.daily_token_limit > 0
                and snapshot["daily_token_remaining"] == 0
            )
            if token_exhausted:
                retry_hours = max(
                    1,
                    (int(snapshot["daily_token_retry_after"]) + 3_599)
                    // 3_600,
                )
                st.warning(
                    f"最近 24 小时令牌预算已用完，约 {retry_hours} 小时后恢复。"
                )
            else:
                retry_minutes = max(
                    1, (int(snapshot["quota_retry_after"]) + 59) // 60
                )
                st.warning(
                    f"当前账号最近一小时额度已用完，约 {retry_minutes} 分钟后恢复。"
                )

        result = st.session_state.get("diagnosis_ai_result")
        button_label = (
            "重新生成综合研判" if isinstance(result, dict) else "生成综合研判"
        )
        if st.button(
            button_label,
            key="diagnosis_ai_generate",
            type="primary",
            disabled=quota_blocked,
            width="stretch",
        ):
            streaming_placeholder = st.empty()

            def show_partial(partial: str) -> None:
                streaming_placeholder.markdown(partial + "▌")

            st.session_state.pop("diagnosis_ai_error", None)
            try:
                fresh = analyze_diagnosis(
                    config,
                    principal,
                    query,
                    hit_list,
                    usage_store=store,
                    on_delta=show_partial,
                    evidence_context=evidence_context,
                )
            except DiagnosisAIQuotaError as exc:
                streaming_placeholder.empty()
                if exc.reason == "quota_exhausted":
                    minutes = max(1, (exc.retry_after + 59) // 60)
                    st.session_state["diagnosis_ai_error"] = (
                        f"模型调用额度已用完，约 {minutes} 分钟后恢复。"
                    )
                elif exc.reason == "token_budget_exhausted":
                    hours = max(1, (exc.retry_after + 3_599) // 3_600)
                    st.session_state["diagnosis_ai_error"] = (
                        f"最近 24 小时令牌预算已用完，约 {hours} 小时后恢复。"
                    )
                else:
                    st.session_state["diagnosis_ai_error"] = exc.reason
            except (
                ModelAPIError,
                ModelConfigurationError,
                UsageStoreError,
                ValueError,
            ) as exc:
                streaming_placeholder.empty()
                st.session_state["diagnosis_ai_error"] = str(exc)
            else:
                st.session_state["diagnosis_ai_result"] = fresh
                st.session_state.pop("diagnosis_ai_error", None)
                st.rerun()

        if st.session_state.get("diagnosis_ai_error"):
            st.error(
                "综合研判生成失败："
                + str(st.session_state["diagnosis_ai_error"])
            )
        result = st.session_state.get("diagnosis_ai_result")
        if not isinstance(result, dict):
            return
        st.markdown(str(result.get("answer", "")))
        citation = result.get("citation_check", {})
        invalid = citation.get("invalid", []) if isinstance(citation, dict) else []
        valid = citation.get("valid", []) if isinstance(citation, dict) else []
        missing_sections = [
            str(item) for item in result.get("missing_sections", [])
        ]
        if invalid:
            st.warning(
                "模型引用了候选用例之外的编号："
                + "、".join(str(item) for item in invalid)
            )
        elif valid:
            st.caption(
                "引用核验通过：" + "、".join(str(item) for item in valid)
            )
        else:
            st.caption("模型回答未显式引用案例编号，请重点核对本地候选。")
        references = [
            str(item) for item in result.get("references", [])
        ]
        if valid and len(references) > 1 and len(set(valid)) < len(references):
            st.caption(
                f"回答覆盖：模型明确引用 {len(set(valid))}/{len(references)} "
                "个本地候选；其余候选已在页面排序结果中列出，请同步核对，"
                "不要把单一方向视为排除了其他可能。"
            )
        if missing_sections:
            st.warning(
                "模型回答结构不完整，缺少："
                + "、".join(missing_sections)
            )
        fallback = "，已使用备用模型" if result.get("fallback_used") else ""
        grounding = result.get("grounding_check", {})
        grounding_status = str(grounding.get("status", ""))
        if grounding_status == "weak_evidence":
            st.warning(
                "部分带引用的结论与案例证据重合较弱，请人工核对原始案例："
                + "、".join(
                    str(item.get("case_id", ""))
                    for item in grounding.get("unsupported", [])
                    if isinstance(item, dict)
                )
            )
        elif grounding_status in {"supported", "citations_present"}:
            st.caption(
                "证据一致性："
                + f"支撑率 {float(grounding.get('support_rate', 0)):.1%}，"
                + f"强度 {grounding.get('confidence', 'none')}，"
                + f"得分 {float(grounding.get('grounding_score', 0)):.3f}"
            )
        st.caption(
            f"模型：{result.get('model', '')}{fallback}　｜　"
            f"耗时：{result.get('duration_ms', 0)} ms　｜　"
            f"尝试：{result.get('attempts', 1)} 次"
        )
        st.download_button(
            "下载综合研判报告（Markdown）",
            data=diagnosis_report(query, hit_list, result),
            file_name="diagnosis-ai-report.md",
            mime="text/markdown",
            width="stretch",
            key="diagnosis_ai_download",
        )
