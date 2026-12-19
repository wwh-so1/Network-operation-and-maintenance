# -*- coding: utf-8 -*-
"""运维控制台的大模型配置状态与流式对话界面。"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from pathlib import Path

import streamlit as st

from diagnosis import DiagnosisEngine, DiagnosisHit
from image_input import (
    MAX_IMAGE_COUNT,
    ImageInputError,
    PreparedImage,
    prepare_images,
    probe_image_data_url,
)
from knowledge_base import KnowledgeBase
from model_providers import PROVIDERS, ProviderPreset, provider_preset
from model_api import (
    ASSISTANT_MODE_LABELS,
    ASSISTANT_MODE_OPTIONS,
    DEFAULT_ASSISTANT_MODE,
    ModelAPIError,
    ModelClient,
    ModelConfig,
    ModelConfigurationError,
    ModelRouter,
    build_assistant_messages,
    build_retrieval_query,
    diagnosis_confidence,
    load_model_config,
    model_context_changed,
    model_origin_changed,
    token_usage_summary,
    validate_case_citations,
)
from session_state import clear_assistant_conversation
from usage_store import UsageReservation, UsageStore, UsageStoreError
from vendor_knowledge import format_local_guidance
from vendor_ui import render_vendor_guidance

MAX_ASSISTANT_QUESTION_CHARS = 2_000
MAX_STORED_ASSISTANT_MESSAGES = 16
MODEL_TEST_COOLDOWN_SECONDS = 60
DEFAULT_IMAGE_QUESTION = "请识别图片中的故障内容，说明故障现象、可能原因和下一步验证方法。"
DIALOG_MODEL_EMPTY_LABEL = "请先配置文字模型"
MODE_LABEL_TO_KEY = {
    label: key for key, label, _ in ASSISTANT_MODE_OPTIONS
}


def load_model_settings(secrets_path: Path) -> tuple[ModelConfig, str]:
    """读取服务端模型配置；返回空配置与错误说明供界面安全降级。"""
    secret_values = st.secrets if secrets_path.exists() else {}
    try:
        return load_model_config(secrets=secret_values), ""
    except ModelConfigurationError as exc:
        return ModelConfig(), str(exc)


def render_model_status(config: ModelConfig, config_error: str) -> None:
    """在侧边栏显示模型是否已准备好，不显示地址参数或密钥。"""
    st.markdown("**大模型助手**")
    if config_error:
        st.error(config_error)
    elif config.is_ready:
        provider = provider_preset(config.provider)
        st.success(f"模型：{config.model}")
        st.caption(f"模型服务商：{provider.label}")
        st.caption(f"服务主机：{config.service_host}；密钥仅由服务端读取。")
        if config.vision_model:
            st.caption(f"图像识别模型：{config.vision_model}")
    else:
        missing = "、".join(config.missing_fields)
        st.info(f"尚未配置：{missing}。请在下方“模型接口设置”中填写。")


def _validated_web_config(
    current: ModelConfig,
    api_url: str,
    model: str,
    api_key: str,
    clear_api_key: bool,
    vision_model: str | None = None,
    daily_token_limit: int | None = None,
    input_cost_per_million: float | None = None,
    output_cost_per_million: float | None = None,
    cost_currency: str | None = None,
    auth_mode: str | None = None,
    provider_id: str | None = None,
) -> ModelConfig:
    """用环境配置解析器校验网页输入，保留当前会话的高级参数。"""
    supplied_key = api_key.strip()
    effective_vision = (
        current.vision_model
        if vision_model is None
        else vision_model.strip()
    )
    effective_daily_tokens = (
        current.daily_token_limit
        if daily_token_limit is None
        else int(daily_token_limit)
    )
    effective_input_cost = (
        current.input_cost_per_million
        if input_cost_per_million is None
        else float(input_cost_per_million)
    )
    effective_output_cost = (
        current.output_cost_per_million
        if output_cost_per_million is None
        else float(output_cost_per_million)
    )
    effective_currency = (
        current.cost_currency
        if cost_currency is None
        else str(cost_currency).strip().upper()
    )
    effective_provider = (
        current.provider.strip().lower()
        if provider_id is None
        else str(provider_id).strip().lower()
    )
    preset = provider_preset(effective_provider)
    effective_auth_mode = (
        (
            preset.auth_mode
            if provider_id is not None
            and preset.id != current.provider
            else current.auth_mode
        )
        if auth_mode is None
        else str(auth_mode).strip().lower()
    )
    proposed = ModelConfig(
        api_url=api_url.strip(),
        model=model.strip(),
        vision_model=effective_vision,
        provider=preset.id,
        protocol=preset.protocol,
    )
    origin_changed = model_origin_changed(current, proposed) if current.api_url else False
    if current.api_key and origin_changed and not supplied_key and not clear_api_key:
        raise ModelConfigurationError(
            "模型服务来源已变化，必须重新输入新服务的 API 密钥；"
            "如果新服务无需密钥，请勾选清除当前会话密钥。"
        )
    effective_key = (
        ""
        if clear_api_key
        else (supplied_key or ("" if origin_changed else current.api_key))
    )
    return load_model_config(
        environ={
            "LLM_API_URL": api_url.strip(),
            "LLM_PROVIDER": preset.id,
            "LLM_MODEL": model.strip(),
            "LLM_VISION_MODEL": effective_vision,
            "LLM_DAILY_TOKEN_LIMIT": str(effective_daily_tokens),
            "LLM_INPUT_COST_PER_MILLION": str(effective_input_cost),
            "LLM_OUTPUT_COST_PER_MILLION": str(effective_output_cost),
            "LLM_COST_CURRENCY": effective_currency,
            "LLM_AUTH_MODE": effective_auth_mode,
            "LLM_API_KEY": effective_key,
            "LLM_TIMEOUT_SECONDS": str(current.timeout_seconds),
            "LLM_MAX_TOKENS": str(current.max_tokens),
            "LLM_TEMPERATURE": str(current.temperature),
            "LLM_MAX_REQUESTS_PER_HOUR": str(current.max_requests_per_hour),
            "LLM_MAX_INPUT_CHARS": str(current.max_input_chars),
            "LLM_MAX_RETRIES": str(current.max_retries),
            "LLM_TOTAL_TIMEOUT_SECONDS": str(current.total_timeout_seconds),
            "LLM_FALLBACK_MODELS": ",".join(current.fallback_models),
            "LLM_ALLOW_INSECURE_HTTP": (
                "true" if current.allow_insecure_http else "false"
            ),
        }
    )


def _apply_provider_preset() -> None:
    """切换服务商时填充常用地址、认证方式与模型，仍允许随后手工修改。"""
    preset = provider_preset(
        str(st.session_state.get("model_settings_provider", ""))
    )
    st.session_state["model_settings_url"] = preset.api_url
    st.session_state["model_settings_auth_mode"] = (
        "api-key 请求头" if preset.auth_mode == "api-key" else "Bearer Authorization"
    )
    default_model = preset.models[0] if preset.models else ""
    default_vision = (
        preset.vision_models[0] if preset.vision_models else ""
    )
    st.session_state["model_settings_model"] = default_model
    st.session_state["model_settings_model_select"] = default_model
    st.session_state["model_settings_model_custom"] = ""
    st.session_state["model_settings_vision_model"] = default_vision


def _restore_provider_controls(provider_id: str) -> None:
    """在回调阶段同步服务商选择，避免控件实例化后修改会话状态。"""
    st.session_state["model_settings_provider"] = provider_id
    st.session_state.pop("model_settings_url", None)
    st.session_state.pop("model_settings_model", None)
    st.session_state.pop("model_settings_model_select", None)
    st.session_state.pop("model_settings_model_custom", None)
    st.session_state.pop("model_settings_vision_model", None)
    st.session_state.pop("model_settings_auth_mode", None)


def _model_name_controls(
    current: ModelConfig, preset: ProviderPreset
) -> str:
    """已知服务商提供模型列表，同时保留任意自定义模型名入口。"""
    if not preset.models:
        return st.text_input(
            "模型名称",
            value=current.model,
            key="model_settings_model",
            placeholder="例如：deepseek-chat",
        )
    current_model = str(
        st.session_state.get("model_settings_model", current.model)
    ).strip()
    options = list(preset.models)
    selected = st.selectbox(
        "模型名称",
        options=options,
        index=(
            options.index(current_model)
            if current_model in options
            else 0
        ),
        key="model_settings_model_select",
        help="选择该服务商的常用模型。",
    )
    custom_model = st.text_input(
        "自定义模型名称（可选）",
        value=(
            current.model if current.model not in options else ""
        ),
        key="model_settings_model_custom",
        placeholder="留空时使用上方所选模型",
        help="模型列表更新不及时时，可在此填写服务商控制台中的准确模型 ID。",
    )
    return custom_model.strip() or selected


def _dialog_model_options(config: ModelConfig) -> list[str]:
    """组合当前模型与供应商常用模型，供每轮对话自由切换。"""
    if not config.model:
        return []
    preset = provider_preset(config.provider)
    return list(dict.fromkeys((config.model, *preset.models)))


def _apply_dialog_model_change() -> None:
    """对话模型变化时丢弃旧上下文，防止不同模型交叉解释历史回答。"""
    selected = str(st.session_state.get("assistant_dialog_model", ""))
    previous = str(st.session_state.get("assistant_active_model", ""))
    if previous and selected and previous != selected:
        clear_assistant_conversation(st.session_state)
    if selected:
        st.session_state["assistant_active_model"] = selected


def _synchronize_dialog_model(config: ModelConfig) -> None:
    """模型配置变化时恢复默认选择，并避免旧控件值落到新服务商。"""
    signature = (
        config.api_url.rstrip("/"),
        config.provider,
        config.protocol,
        config.model,
        config.vision_model,
    )
    previous_signature = st.session_state.get("assistant_model_signature")
    if previous_signature is not None and previous_signature != signature:
        clear_assistant_conversation(st.session_state)
    st.session_state["assistant_model_signature"] = signature
    options = _dialog_model_options(config)
    selected = str(st.session_state.get("assistant_dialog_model", ""))
    if not options:
        st.session_state["assistant_dialog_model"] = (
            DIALOG_MODEL_EMPTY_LABEL
        )
        st.session_state["assistant_active_model"] = ""
    elif previous_signature != signature or selected not in options:
        st.session_state["assistant_dialog_model"] = options[0]
        st.session_state["assistant_active_model"] = options[0]


def _capture_and_clear_web_key() -> None:
    """表单提交时暂存密钥并立即清空密码控件，避免密钥继续驻留页面状态。"""
    st.session_state["model_settings_submitted_key"] = st.session_state.get(
        "model_settings_key", ""
    )
    st.session_state["model_settings_key"] = ""


def _capture_and_clear_quick_model_key() -> None:
    """快速配置提交时转存密钥并立即清空会话中的输入控件。"""
    st.session_state["quick_model_submitted_key"] = st.session_state.get(
        "quick_model_api_key", ""
    )
    st.session_state["quick_model_api_key"] = ""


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
            caption = (
                f"{image.filename} · {image.width}×{image.height}"
            )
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


def _hits_from_saved_matches(kb: KnowledgeBase, matches) -> list[DiagnosisHit]:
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
    message_id: str, principal: str, query: str, answer: str,
    references: list[str], model: str,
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


def render_model_settings(
    current: ModelConfig,
    has_server_error: bool,
    server_config: ModelConfig | None = None,
    administrator: bool = True,
    principal: str = "local",
) -> ModelConfig:
    """在侧边栏提供仅当前会话有效的模型接口配置。"""
    notice = st.session_state.get("model_settings_notice")
    if isinstance(notice, tuple) and len(notice) == 2:
        level, text = notice
        (st.success if level == "success" else st.error)(text)
    if not administrator:
        with st.expander("模型接口设置", expanded=False):
            st.info("当前为普通访问用户，模型接口由管理员统一配置。")
        return current

    now = time.time()
    usage_store: UsageStore | None = None
    try:
        usage_store = UsageStore()
        snapshot = usage_store.usage_snapshot(
            principal,
            current.max_requests_per_hour,
            cooldown_seconds=MODEL_TEST_COOLDOWN_SECONDS,
            daily_token_limit=current.daily_token_limit,
            now=now,
        )
        test_blocked = bool(
            snapshot["test_retry_after"] > 0
            or (
                current.max_requests_per_hour > 0
                and snapshot["remaining"] == 0
            )
            or (
                current.daily_token_limit > 0
                and snapshot["daily_token_remaining"] == 0
            )
        )
    except UsageStoreError as exc:
        snapshot = {}
        test_blocked = True
        st.error(str(exc))

    expanded = not current.is_ready or has_server_error
    with st.expander("模型接口设置", expanded=expanded):
        st.caption(
            "配置仅保存在当前服务端会话，不写入文件。密钥不会回显；留空表示保留当前密钥。"
        )
        provider_ids = [item.id for item in PROVIDERS]
        if st.session_state.get("model_settings_provider") not in provider_ids:
            st.session_state["model_settings_provider"] = current.provider
        provider_id = st.selectbox(
            "模型服务商",
            options=provider_ids,
            format_func=lambda value: provider_preset(value).label,
            key="model_settings_provider",
            on_change=_apply_provider_preset,
            help=(
                "选择常用服务商会自动填入默认地址、认证方式和模型；"
                "仍可修改为账号实际可用的模型或兼容网关。"
            ),
        )
        preset = provider_preset(str(provider_id))
        st.caption(preset.description)
        with st.form("model_settings_form", clear_on_submit=True):
            api_url = st.text_input(
                "模型接口地址",
                value=current.api_url,
                key="model_settings_url",
                placeholder=(
                    preset.api_url
                    or "https://模型服务域名/v1/chat/completions"
                ),
                help=(
                    "OpenAI 兼容接口可填写基地址或完整聊天补全地址；"
                    "Anthropic 与 Gemini 使用各自的原生接口地址。"
                ),
            )
            model = _model_name_controls(current, preset)
            vision_model = st.text_input(
                "图像识别模型（可选）",
                value=current.vision_model,
                key="model_settings_vision_model",
                placeholder="留空时沿用模型名称",
                help=(
                    "上传图片时优先使用该模型；应填写同一接口下支持图片理解的"
                    "模型名称。普通文字对话可在对话区自由选择模型。"
                ),
            )
            auth_mode_label = st.selectbox(
                "接口认证方式",
                options=["Bearer Authorization", "api-key 请求头"],
                index=1 if current.auth_mode == "api-key" else 0,
                key="model_settings_auth_mode",
                help=(
                    "大多数 OpenAI 兼容服务使用 Bearer；部分云网关要求"
                    "将密钥放入 api-key 请求头。"
                ),
            )
            api_key = st.text_input(
                "API 密钥",
                value="",
                type="password",
                key="model_settings_key",
                placeholder="已配置时留空即可保留",
                autocomplete="off",
            )
            clear_api_key = st.checkbox(
                "清除当前会话中保存的密钥",
                value=False,
                key="model_settings_clear_key",
                help="适用于无需认证的本机模型服务；服务端环境变量中的密钥不会被修改。",
            )
            with st.expander("24 小时令牌预算与费用估算（可选）", expanded=False):
                budget_columns = st.columns(2)
                daily_token_limit = budget_columns[0].number_input(
                    "最近 24 小时令牌预算",
                    min_value=0,
                    max_value=50_000_000,
                    value=int(current.daily_token_limit),
                    step=1_000,
                    key="model_settings_daily_tokens",
                    help="0 表示不限制；输入与输出令牌合计，主模型和控制台视觉模型共用。",
                )
                cost_currency = budget_columns[1].text_input(
                    "费用代码",
                    value=current.cost_currency,
                    max_chars=8,
                    key="model_settings_cost_currency",
                    help="例如 CNY、USD；只用于本地估算，不参与实际扣费。",
                )
                cost_columns = st.columns(2)
                input_cost = cost_columns[0].number_input(
                    "输入每百万令牌单价",
                    min_value=0.0,
                    max_value=100_000.0,
                    value=float(current.input_cost_per_million),
                    step=0.01,
                    format="%.4f",
                    key="model_settings_input_cost",
                )
                output_cost = cost_columns[1].number_input(
                    "输出每百万令牌单价",
                    min_value=0.0,
                    max_value=100_000.0,
                    value=float(current.output_cost_per_million),
                    step=0.01,
                    format="%.4f",
                    key="model_settings_output_cost",
                )
            save_clicked = st.form_submit_button(
                "保存配置",
                type="primary",
                width="stretch",
                on_click=_capture_and_clear_web_key,
            )
            test_clicked = st.form_submit_button(
                "保存并测试文字",
                width="stretch",
                disabled=test_blocked,
                on_click=_capture_and_clear_web_key,
            )
            test_vision_clicked = st.form_submit_button(
                "保存并测试图像",
                width="stretch",
                disabled=test_blocked,
                on_click=_capture_and_clear_web_key,
            )
        if test_blocked:
            st.caption("本会话已用完调用额度，或距离上次连接测试不足 60 秒。")

        if save_clicked or test_clicked or test_vision_clicked:
            submitted_key = str(
                st.session_state.pop("model_settings_submitted_key", "")
            )
            try:
                candidate = _validated_web_config(
                    current,
                    api_url or "",
                    model or "",
                    submitted_key,
                    bool(clear_api_key),
                    vision_model or "",
                    int(daily_token_limit),
                    float(input_cost),
                    float(output_cost),
                    cost_currency or "CNY",
                    (
                        "api-key"
                        if auth_mode_label == "api-key 请求头"
                        else "bearer"
                    ),
                    preset.id,
                )
            except ModelConfigurationError as exc:
                st.error(str(exc))
            else:
                context_changed = model_context_changed(current, candidate)
                if context_changed:
                    clear_assistant_conversation(st.session_state)
                st.session_state["model_session_config"] = candidate
                if usage_store is not None:
                    try:
                        usage_store.record_audit(
                            principal,
                            "model_config_saved",
                            {
                                "host": candidate.service_host,
                                "model": candidate.model,
                                "provider": candidate.provider,
                                "protocol": candidate.protocol,
                                "vision_model": candidate.vision_model,
                                "daily_token_limit": candidate.daily_token_limit,
                                "input_cost_per_million": candidate.input_cost_per_million,
                                "output_cost_per_million": candidate.output_cost_per_million,
                                "cost_currency": candidate.cost_currency,
                                "auth_mode": candidate.auth_mode,
                                "tested": bool(test_clicked),
                                "vision_tested": bool(test_vision_clicked),
                                "context_cleared": context_changed,
                                "new_key_supplied": bool(submitted_key),
                            },
                        )
                    except UsageStoreError:
                        pass
                if test_clicked or test_vision_clicked:
                    try:
                        reservation = usage_store.reserve_model_call(
                            principal,
                            current.max_requests_per_hour,
                            "test",
                            cooldown_seconds=MODEL_TEST_COOLDOWN_SECONDS,
                            daily_token_limit=current.daily_token_limit,
                            now=now,
                        )
                    except UsageStoreError as exc:
                        reservation = UsageReservation(
                            False, str(exc), 0, 0, 1
                        )
                    if not reservation.allowed:
                        if reservation.reason == "test_cooldown":
                            reason = f"连接测试需要等待 {reservation.retry_after} 秒。"
                        elif reservation.reason == "quota_exhausted":
                            reason = (
                                f"本会话调用额度已用完，请等待 "
                                f"{reservation.retry_after} 秒。"
                            )
                        elif reservation.reason == "token_budget_exhausted":
                            reason = (
                                "最近 24 小时令牌预算已用完，请等待 "
                                f"{reservation.retry_after} 秒。"
                            )
                        else:
                            reason = reservation.reason
                        st.session_state["model_settings_notice"] = (
                            "error",
                            f"配置已保存，但未执行连接测试：{reason}",
                        )
                        st.rerun()
                    probe_model = (
                        candidate.vision_model or candidate.model
                        if test_vision_clicked
                        else candidate.model
                    )
                    probe_config = replace(
                        candidate,
                        model=probe_model,
                        max_tokens=min(16, candidate.max_tokens),
                        temperature=0,
                        max_requests_per_hour=0,
                    )
                    probe_client = ModelClient(probe_config)
                    probe_messages = (
                        [
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": (
                                            "这是多模态接口测试。图片仅用于验证"
                                            "图片输入能力，请只回复：视觉连接成功"
                                        ),
                                    },
                                    {
                                        "type": "image_url",
                                        "image_url": {
                                            "url": probe_image_data_url()
                                        },
                                    },
                                ],
                            }
                        ]
                        if test_vision_clicked
                        else [
                            {
                                "role": "user",
                                "content": "这是接口连通性测试，请只回复：连接成功",
                            }
                        ]
                    )
                    try:
                        with st.spinner(
                            "正在测试视觉模型接口…"
                            if test_vision_clicked
                            else "正在测试文字模型接口…"
                        ):
                            reply = probe_client.complete(probe_messages)
                        st.session_state["model_settings_notice"] = (
                            "success",
                            (
                                "视觉模型接口测试成功"
                                if test_vision_clicked
                                else "文字模型接口测试成功"
                            )
                            + f"（{probe_model}），模型返回：{reply[:80]}"
                            + ("；已清空旧模型对话。" if context_changed else ""),
                        )
                        usage_store.finish_model_call(
                            reservation.event_id,
                            model=probe_model,
                            duration_ms=probe_client.last_duration_ms,
                            attempts=probe_client.last_attempts,
                            success=True,
                            usage=probe_client.last_usage,
                        )
                    except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
                        st.session_state["model_settings_notice"] = (
                            "error",
                            "配置已保存，但"
                            + (
                                "视觉模型"
                                if test_vision_clicked
                                else "文字模型"
                            )
                            + f"接口测试失败：{exc}",
                        )
                        usage_store.finish_model_call(
                            reservation.event_id,
                            model=probe_model,
                            duration_ms=probe_client.last_duration_ms,
                            attempts=probe_client.last_attempts,
                            success=False,
                            usage=probe_client.last_usage,
                        )
                else:
                    st.session_state["model_settings_notice"] = (
                        "success",
                            "模型接口配置已保存到当前会话。"
                            + ("已清空旧模型对话。" if context_changed else ""),
                    )
                st.rerun()

    if st.session_state.get("model_session_config") is not None:
        restored = server_config or current
        if st.button(
            "恢复服务端模型设置",
            key="model_settings_reset",
            on_click=_restore_provider_controls,
            args=(restored.provider,),
        ):
            if server_config is None or model_context_changed(current, server_config):
                clear_assistant_conversation(st.session_state)
                st.session_state["model_settings_notice"] = (
                    "success",
                    "已恢复服务端模型设置并清空旧模型对话。",
                )
            else:
                st.session_state["model_settings_notice"] = (
                    "success",
                    "已恢复服务端模型设置。",
                )
            if usage_store is not None:
                try:
                    usage_store.record_audit(
                        principal,
                        "model_config_reset",
                        {"context_cleared": True},
                    )
                except UsageStoreError:
                    pass
            st.session_state.pop("model_session_config", None)
            st.rerun()
    return current


def _reset_quick_model_form() -> None:
    """切换服务商时清除快速表单中的地址、模型和临时密钥。"""
    for key in (
        "quick_model_name",
        "quick_model_choice",
        "quick_model_api_url",
        "quick_model_api_key",
        "quick_model_submitted_key",
    ):
        st.session_state.pop(key, None)


def _test_quick_model_connection(
    candidate: ModelConfig,
    principal: str,
) -> tuple[bool, str]:
    """用一次极小的受额度保护调用验证快速配置的模型接口。"""
    try:
        store = UsageStore()
        reservation = store.reserve_model_call(
            principal,
            candidate.max_requests_per_hour,
            "test",
            cooldown_seconds=MODEL_TEST_COOLDOWN_SECONDS,
            daily_token_limit=candidate.daily_token_limit,
            now=time.time(),
        )
    except UsageStoreError as exc:
        return False, f"模型状态库暂不可用，未执行连接测试：{exc}"
    if not reservation.allowed:
        if reservation.reason == "test_cooldown":
            reason = f"连接测试冷却中，请等待 {reservation.retry_after} 秒。"
        elif reservation.reason == "quota_exhausted":
            reason = (
                "本账号最近一小时模型调用额度已用完，"
                f"约 {max(1, (reservation.retry_after + 59) // 60)} 分钟后恢复。"
            )
        elif reservation.reason == "token_budget_exhausted":
            reason = "最近 24 小时令牌预算已用完，未执行连接测试。"
        else:
            reason = reservation.reason or "当前无法执行连接测试。"
        return False, reason
    probe_config = replace(
        candidate,
        max_tokens=min(16, candidate.max_tokens),
        temperature=0,
        max_requests_per_hour=0,
    )
    client = ModelClient(probe_config)
    success = False
    try:
        reply = client.complete(
            [
                {
                    "role": "user",
                    "content": "这是接口连通性测试，请只回复：连接成功",
                }
            ]
        )
        success = True
        return True, f"连接测试成功（{probe_config.model}）：{reply[:80]}"
    except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
        return False, f"连接测试失败：{exc}"
    finally:
        try:
            store.finish_model_call(
                reservation.event_id,
                model=probe_config.model,
                duration_ms=client.last_duration_ms,
                attempts=client.last_attempts,
                success=success,
                usage=client.last_usage,
            )
        except UsageStoreError:
            pass


def render_quick_model_setup(
    current: ModelConfig,
    principal: str,
) -> None:
    """在对话输入区直接配置常见模型服务商，无需展开侧边栏。"""
    provider_ids = [item.id for item in PROVIDERS]
    config_signature = (
        current.provider,
        current.api_url,
        current.model,
    )
    if st.session_state.get("quick_model_config_signature") != config_signature:
        st.session_state["quick_model_provider"] = (
            current.provider
            if current.provider in provider_ids
            else "openai-compatible"
        )
        st.session_state["quick_model_config_signature"] = config_signature
    provider_id = st.selectbox(
        "模型服务商",
        options=provider_ids,
        format_func=lambda value: provider_preset(value).label,
        key="quick_model_provider",
        on_change=_reset_quick_model_form,
        help="选择常用服务商后，模型和接口地址都可留空并使用推荐默认值。",
    )
    preset = provider_preset(str(provider_id))
    model_options = list(preset.models)
    selected_common_model = ""
    if model_options:
        selected_common_model = st.selectbox(
            "常用模型",
            options=model_options,
            index=(
                model_options.index(current.model)
                if current.provider == preset.id
                and current.model in model_options
                else 0
            ),
            key="quick_model_choice",
            help="优先选择服务商常用模型；需要其他版本时可在下方填写自定义名称。",
        )
    with st.form(
        "quick_model_settings_form",
        clear_on_submit=True,
        border=True,
    ):
        st.caption(
            "选择服务商并填写密钥即可启用。接口地址留空时自动使用推荐值；"
            "预算、视觉模型等高级项仍在侧边栏设置。"
        )
        api_key = st.text_input(
            "API 密钥",
            value="",
            type="password",
            key="quick_model_api_key",
            placeholder=(
                "无需密钥，可留空"
                if preset.id == "ollama"
                else (
                    "已配置时可留空"
                    if current.api_key
                    and current.provider == preset.id
                    else "粘贴服务商 API 密钥"
                )
            ),
            autocomplete="off",
        )
        with st.expander(
            "自定义模型与接口地址（高级，可选）",
            expanded=(
                preset.id == "openai-compatible"
                or not model_options
            ),
        ):
            model = st.text_input(
                "自定义模型（可选）",
                value=(
                    current.model
                    if current.provider == preset.id
                    and current.model not in model_options
                    else ""
                ),
                key="quick_model_name",
                placeholder=(
                    "留空使用上方所选模型"
                    if model_options
                    else "填写模型 ID"
                ),
            )
            api_url = st.text_input(
                "模型接口地址",
                value=(
                    current.api_url
                    if current.provider == preset.id
                    else ""
                ),
                key="quick_model_api_url",
                placeholder=(
                    f"留空使用 {preset.api_url}"
                    if preset.api_url
                    else "https://模型服务域名/v1/chat/completions"
                ),
                help="只有私有网关或非默认地址才需要填写。",
            )
        action_columns = st.columns(2, gap="small")
        with action_columns[0]:
            save_clicked = st.form_submit_button(
                "保存并启用",
                type="primary",
                width="stretch",
                on_click=_capture_and_clear_quick_model_key,
            )
        with action_columns[1]:
            test_clicked = st.form_submit_button(
                "保存并测试",
                width="stretch",
                on_click=_capture_and_clear_quick_model_key,
            )
    if not save_clicked and not test_clicked:
        return
    api_key = str(
        st.session_state.pop("quick_model_submitted_key", "")
    )
    selected_model = (
        (model or "").strip()
        or selected_common_model
        or (model_options[0] if model_options else "")
    )
    try:
        candidate = _validated_web_config(
            current,
            (api_url or "").strip(),
            selected_model,
            api_key or "",
            False,
            auth_mode=preset.auth_mode,
            provider_id=preset.id,
        )
        if (
            preset.id not in {"ollama", "openai-compatible"}
            and not candidate.api_key
        ):
            raise ModelConfigurationError(
                f"{preset.label} 需要 API 密钥；如果使用无密钥私有网关，"
                "请选择“自定义 OpenAI 兼容接口”。"
            )
    except ModelConfigurationError as exc:
        st.error(str(exc))
        return
    context_changed = model_context_changed(current, candidate)
    if context_changed:
        clear_assistant_conversation(st.session_state)
    st.session_state["model_session_config"] = candidate
    notice_level = "success"
    notice_text = (
        f"模型已保存并启用：{preset.label} · {candidate.model}。"
        + ("已清空旧模型对话。" if context_changed else "")
    )
    test_success: bool | None = None
    if test_clicked:
        test_success, test_text = _test_quick_model_connection(
            candidate,
            principal,
        )
        if test_success:
            notice_text = f"模型已保存并启用；{test_text}。"
        else:
            notice_level = "error"
            notice_text = f"模型已保存并启用，但{test_text}。"
    st.session_state["model_settings_notice"] = (
        notice_level,
        notice_text,
    )
    st.session_state["assistant_quick_model_notice"] = (
        notice_level,
        notice_text,
    )
    try:
        UsageStore().record_audit(
            principal,
            "quick_model_config_saved",
            {
                "provider": candidate.provider,
                "protocol": candidate.protocol,
                "host": candidate.service_host,
                "model": candidate.model,
                "context_cleared": context_changed,
                "new_key_supplied": bool((api_key or "").strip()),
                "tested": bool(test_clicked),
                "test_success": test_success,
            },
        )
    except UsageStoreError:
        pass
    st.rerun()


def render_assistant(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    config: ModelConfig,
    config_error: str,
    principal: str = "local",
    retriever=None,
    model_editable: bool = False,
) -> None:
    """在控制台融合本地故障诊断与大模型对话。"""
    messages = list(st.session_state["assistant_messages"])
    has_conversation = bool(
        messages
        or st.session_state["assistant_pending"]
        or st.session_state.get("assistant_pending_images")
    )
    clear_clicked = False
    if has_conversation:
        header_col, clear_col = st.columns([5, 1])
        header_col.markdown("**智能故障诊断**")
        clear_clicked = clear_col.button(
            "新建诊断",
            key="assistant_clear",
            width="stretch",
        )
    if clear_clicked:
        st.session_state["assistant_messages"] = []
        st.session_state["assistant_pending"] = ""
        st.session_state["assistant_pending_images"] = []
        st.session_state["assistant_pending_mode"] = DEFAULT_ASSISTANT_MODE
        st.session_state["assistant_error"] = ""
        messages = []
    if (
        not messages
        and not st.session_state["assistant_pending"]
        and not st.session_state.get("assistant_pending_images")
    ):
        st.markdown(
            """
            <section class="assistant-welcome" aria-label="开始智能故障诊断">
                <div class="assistant-welcome-mark" aria-hidden="true">
                    <span class="material-symbols-rounded">cloud</span>
                    <span class="material-symbols-rounded assistant-welcome-prompt">chevron_right</span>
                    <span class="material-symbols-rounded assistant-welcome-rule">horizontal_rule</span>
                </div>
                <div class="assistant-welcome-title">
                    你想让我们在 <span>运维手册</span><br class="assistant-welcome-break"> 中诊断什么？
                </div>
            </section>
            """,
            unsafe_allow_html=True,
        )
    for message_index, message in enumerate(messages):
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            _render_image_previews(message.get("attachments", []))
            matches = message.get("matches", [])
            if matches:
                with st.expander(
                    f"本地诊断依据（前 {len(matches)} 条）",
                    expanded=False,
                ):
                    confidence = message.get("retrieval_confidence", {})
                    if isinstance(confidence, dict):
                        st.caption(
                            f"候选置信度：{confidence.get('label', '未知')}"
                            f"（最高相似度 {float(confidence.get('top_score', 0)):.1%}）"
                            f"。{confidence.get('guidance', '')}"
                        )
                    for rank, match in enumerate(matches, start=1):
                        st.markdown(
                            f"**{rank}. [{match['id']}] {match['title']}**"
                            f"　综合相似度 {float(match['score']):.1%}"
                        )
                        st.caption(
                            f"分类：{kb.category_name(str(match.get('category', '')))}"
                            f"　｜　严重程度：{match.get('severity', '')}"
                        )
                    render_vendor_guidance(
                        str(
                            message.get("diagnosis_query")
                            or message.get("retrieval_query")
                            or ""
                        ),
                        str(matches[0].get("category", "")),
                        key_prefix=f"assistant_{message_index}",
                    )
                    if message_id := message.get("message_id"):
                        st.button(
                            "进入完整故障诊断",
                            key=f"assistant_open_full_{message_id}",
                            on_click=_open_full_diagnosis,
                            args=(
                                message.get("diagnosis_query")
                                or message.get("retrieval_query", ""),
                            ),
                            width="stretch",
                        )
            references = message.get("references", [])
            metadata: list[str] = []
            if references:
                metadata.append("本次参考资料：" + "、".join(references))
            if message.get("duration_ms") is not None:
                metadata.append(f"生成耗时：{message['duration_ms'] / 1000:.1f} 秒")
            if message.get("attempts", 1) > 1:
                metadata.append(f"底层尝试：{message['attempts']} 次")
            if message.get("fallback_used"):
                metadata.append(f"模型降级：{message.get('model', '未知')}")
            if message.get("answer_mode"):
                metadata.append(
                    "回答方式："
                    + ASSISTANT_MODE_LABELS.get(
                        str(message["answer_mode"]),
                        str(message["answer_mode"]),
                    )
                )
            citation_check = message.get("citation_check")
            if isinstance(citation_check, dict):
                invalid = citation_check.get("invalid", [])
                valid = citation_check.get("valid", [])
                if invalid:
                    metadata.append("引用异常：" + "、".join(invalid))
                elif valid:
                    metadata.append("已核验引用：" + "、".join(valid))
                elif references:
                    metadata.append("引用核验：模型未标注案例编号")
            if metadata:
                st.caption("　｜　".join(metadata))
            message_id = message.get("message_id")
            if message["role"] == "assistant" and message_id:
                followup_cols = st.columns(3)
                followups = (
                    (
                        "继续深入",
                        "请基于上一轮回答继续深入分析，补充关键依据、"
                        "不同假设和下一步验证顺序。",
                        "deep",
                    ),
                    (
                        "验证命令",
                        "请给出上一轮建议对应的验证命令，说明执行位置、"
                        "预期正常结果和异常时的含义。",
                        "standard",
                    ),
                    (
                        "风险检查",
                        "请检查上一轮方案的风险、前置条件、影响范围和回退步骤。",
                        "change",
                    ),
                )
                for column, (label, prompt, mode) in zip(
                    followup_cols, followups
                ):
                    column.button(
                        label,
                        key=f"assistant_followup_{mode}_{message_id}",
                        on_click=_queue_assistant_followup,
                        args=(prompt, mode),
                        disabled=(
                            not config.is_ready
                            or bool(config_error)
                            or bool(st.session_state["assistant_pending"])
                        ),
                        width="stretch",
                    )
                feedback = st.session_state.get("assistant_feedback", {})
                selected = feedback.get(message_id)
                if selected is not None:
                    st.caption(
                        "你的反馈：有帮助" if selected else "你的反馈：未解决"
                    )
                else:
                    helpful_col, unsolved_col, _ = st.columns([1, 1, 4])
                    helpful_col.button(
                        "有帮助",
                        key=f"assistant_helpful_{message_id}",
                        on_click=_record_assistant_feedback,
                        args=(
                            message_id,
                            principal,
                            True,
                            references,
                            message.get("model", "unknown"),
                        ),
                        width="stretch",
                    )
                    unsolved_col.button(
                        "未解决",
                        key=f"assistant_unsolved_{message_id}",
                        on_click=_record_assistant_feedback,
                        args=(
                            message_id,
                            principal,
                            False,
                            references,
                            message.get("model", "unknown"),
                        ),
                        width="stretch",
                    )
                if (
                    message["role"] == "assistant"
                    and message_index > 0
                    and messages[message_index - 1]["role"] == "user"
                ):
                    sample_query = messages[message_index - 1]["content"]
                    is_saved = message_id in st.session_state.get(
                        "assistant_sample_ids", set()
                    )
                    with st.popover(
                        "加入评测集" if not is_saved else "已加入评测集"
                    ):
                        st.caption(
                            "默认不保存问答正文。只有确认脱敏并点击保存后，"
                            "问题、回答、引用和模型名才会写入服务端评测样本库。"
                        )
                        confirmed = st.checkbox(
                            "我已确认内容不含密码、密钥和敏感信息",
                            key=f"sample_confirm_{message_id}",
                            disabled=is_saved,
                        )
                        if st.button(
                            "保存到评测集",
                            key=f"sample_save_{message_id}",
                            disabled=is_saved or not confirmed,
                            on_click=_record_evaluation_sample,
                            args=(
                                message_id,
                                principal,
                                sample_query,
                                message["content"],
                                references,
                                message.get("model", "unknown"),
                            ),
                        ):
                            st.rerun()

    if st.session_state.get("assistant_feedback_error"):
        st.error(st.session_state["assistant_feedback_error"])

    now = time.time()
    usage_error = ""
    try:
        usage_store = UsageStore()
        snapshot = usage_store.usage_snapshot(
            principal,
            config.max_requests_per_hour,
            daily_token_limit=config.daily_token_limit,
            now=now,
        )
    except UsageStoreError as exc:
        snapshot = {"remaining": 0, "quota_retry_after": 0}
        usage_error = str(exc)
    quota_blocked = bool(
        config.is_ready
        and (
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
    )
    model_available = bool(
        config.is_ready
        and not config_error
        and not usage_error
        and not quota_blocked
    )
    _synchronize_dialog_model(config)
    dialog_model_options = _dialog_model_options(config)
    with st.container(key="assistant_composer"):
        with st.container(key="assistant_composer_form"):
            with st.form("assistant_form", clear_on_submit=True, border=False):
                question = st.text_area(
                    "描述故障现象或继续追问",
                    key="assistant_question",
                    height=72,
                    max_chars=MAX_ASSISTANT_QUESTION_CHARS,
                    placeholder="随心意输入",
                    label_visibility="collapsed",
                )
                action_cols = st.columns(
                    [1.45, 4.4, 2.35, 0.58],
                    vertical_alignment="center",
                    gap="small",
                )
                action_cols[0].empty()
                with action_cols[1]:
                    selected_mode_label = st.selectbox(
                        "回答方式",
                        options=list(ASSISTANT_MODE_LABELS.values()),
                        index=list(ASSISTANT_MODE_LABELS).index(
                            DEFAULT_ASSISTANT_MODE
                        ),
                        key="assistant_mode_selector",
                        label_visibility="collapsed",
                        disabled=not model_available,
                        help="快速定位、标准分析、深入排障或变更方案。",
                    )
                action_cols[2].empty()
                with action_cols[3]:
                    submitted = st.form_submit_button(
                        "发送",
                        icon=":material/arrow_upward:",
                        type="primary",
                        key="assistant_submit",
                        width="stretch",
                    )
        with st.popover(
            "添加故障截图",
            icon=":material/add:",
            key="assistant_image_upload_action",
            help=(
                f"最多 {MAX_IMAGE_COUNT} 张；单张不超过 6 MB，最长边会压缩到 2048 像素，"
                "并自动移除 EXIF、GPS 等原始元数据。"
            ),
        ):
            uploaded_images = st.file_uploader(
                "添加故障截图（可选）",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key="assistant_image_upload",
                help="所选模型需要支持图片理解；未配置视觉模型时仍保留文字诊断。",
                disabled=not model_available,
            )
        has_model_config = bool(
            config.is_ready
            and not config_error
            and dialog_model_options
        )
        selected_dialog_model = config.model
        if has_model_config:
            selected_dialog_model = st.selectbox(
                "对话模型",
                options=dialog_model_options,
                key="assistant_dialog_model",
                on_change=_apply_dialog_model_change,
                disabled=not model_available,
                label_visibility="collapsed",
                help=(
                    "当前文字对话模型。上传图片时仍优先使用侧边栏配置的"
                    "图像识别模型；切换模型会开启新对话。"
                ),
            )
            if model_editable:
                with st.popover(
                    "模型接口",
                    icon=":material/tune:",
                    key="assistant_model_edit_action",
                    help="快速更换服务商、模型、接口地址或 API 密钥。",
                ):
                    render_quick_model_setup(config, principal)
        elif model_editable:
            with st.popover(
                "配置模型",
                icon=":material/key:",
                key="assistant_model_setup_action",
                width="stretch",
                help="选择常见服务商并填写密钥即可启用大模型。",
            ):
                render_quick_model_setup(config, principal)
        else:
            selected_dialog_model = st.selectbox(
                "对话模型",
                options=[DIALOG_MODEL_EMPTY_LABEL],
                key="assistant_dialog_model",
                disabled=True,
                label_visibility="collapsed",
                help="请联系管理员在侧边栏配置模型接口。",
            )
        if uploaded_images:
            st.markdown(
                f'<div class="assistant-upload-count">{len(uploaded_images)} 张截图已就绪</div>',
                unsafe_allow_html=True,
            )

    # 状态信息放在输入卡之后，首屏保持与参考图一致；配置或额度异常仍完整提示。
    quick_notice = st.session_state.pop(
        "assistant_quick_model_notice",
        None,
    )
    if isinstance(quick_notice, tuple) and len(quick_notice) == 2:
        notice_level, notice_text = quick_notice
        (st.success if notice_level == "success" else st.error)(notice_text)
    if config_error:
        st.error(f"模型配置无效：{config_error}。当前仍可使用本地故障诊断。")
    elif not config.is_ready:
        missing = "、".join(config.missing_fields)
        st.info(
            f"尚未配置 {missing}；本地知识库诊断仍可使用，配置后会自动增加大模型研判。"
        )
    if config.is_ready and config.max_requests_per_hour > 0:
        remaining = max(0, snapshot["remaining"])
        st.caption(
            f"当前账号最近一小时还可提问 {remaining} 次；额度由服务端持久化。"
        )
    if config.is_ready:
        st.caption(token_usage_summary(config, snapshot))
    if usage_error:
        st.error(usage_error)
    if quota_blocked and not usage_error:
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
                f"最近 24 小时令牌预算已用完，约 {retry_hours} 小时后恢复；"
                "当前仍可进行本地故障诊断。"
            )
        else:
            retry_minutes = max(
                1, (snapshot["quota_retry_after"] + 59) // 60
            )
            st.warning(
                f"当前账号最近一小时的模型调用额度已用完，约 {retry_minutes} 分钟"
                "后恢复；当前仍可进行本地故障诊断。"
            )

    if submitted:
        cleaned_question = (question or "").strip()
        prepared_images: list[PreparedImage] = []
        image_error = ""
        try:
            prepared_images = _prepare_chat_images(uploaded_images)
        except ImageInputError as exc:
            image_error = str(exc)
        if image_error:
            st.error(f"图片无法使用：{image_error}")
        elif cleaned_question or prepared_images:
            st.session_state["assistant_pending"] = (
                cleaned_question
                or (
                    DEFAULT_IMAGE_QUESTION
                    if prepared_images
                    else ""
                )
            )
            st.session_state["assistant_pending_images"] = prepared_images
            st.session_state["assistant_pending_mode"] = MODE_LABEL_TO_KEY.get(
                str(selected_mode_label or ""),
                DEFAULT_ASSISTANT_MODE,
            )
            st.session_state["assistant_error"] = ""
        else:
            st.warning("请输入故障现象、追问内容，或上传一张故障截图。")

    pending = st.session_state["assistant_pending"]
    pending_images = list(
        st.session_state.get("assistant_pending_images", [])
    )
    pending_mode = str(
        st.session_state.get(
            "assistant_pending_mode", DEFAULT_ASSISTANT_MODE
        )
    )
    if pending_mode not in ASSISTANT_MODE_LABELS:
        pending_mode = DEFAULT_ASSISTANT_MODE
    if not pending and not pending_images:
        return

    with st.chat_message("user"):
        st.markdown(pending)
        _render_image_previews(pending_images)

    if not st.session_state["assistant_error"]:
        retrieval_query = build_retrieval_query(
            pending, st.session_state["assistant_messages"]
        )
        previous_assistant = next(
            (
                item
                for item in reversed(st.session_state["assistant_messages"])
                if item.get("role") == "assistant"
            ),
            {},
        )
        is_followup = retrieval_query != pending.strip()
        saved_hits = (
            _hits_from_saved_matches(
                kb, previous_assistant.get("matches", [])
            )
            if is_followup
            else []
        )
        if saved_hits:
            hits = saved_hits
        else:
            with st.spinner("正在匹配本地知识库案例…"):
                hits = (
                    retriever.search(retrieval_query, top_k=3)
                    if retriever
                    else engine.diagnose(retrieval_query, top_k=3)
                )
        matches = _match_records(hits)
        references = [hit.case["id"] for hit in hits]
        confidence = diagnosis_confidence(hits)

        def save_answer(
            reply: str,
            *,
            model: str,
            citation_check: dict[str, list[str]],
            duration_ms: int | None = None,
            attempts: int = 1,
            fallback_used: bool = False,
            local_only: bool = False,
            answer_mode: str | None = None,
        ) -> None:
            new_messages = [
                *st.session_state["assistant_messages"],
                {
                    "role": "user",
                    "content": pending,
                    "attachments": [
                        image.history_record()
                        for image in pending_images
                    ],
                },
                {
                    "role": "assistant",
                    "content": reply,
                    "references": references,
                    "citation_check": citation_check,
                    "message_id": uuid.uuid4().hex,
                    "model": model,
                    "retrieval_query": retrieval_query,
                    "diagnosis_query": retrieval_query,
                    "matches": matches,
                    "retrieval_confidence": confidence,
                    "duration_ms": duration_ms,
                    "attempts": attempts,
                    "fallback_used": fallback_used,
                    "local_only": local_only,
                    "answer_mode": answer_mode,
                },
            ]
            st.session_state["assistant_messages"] = new_messages[
                -MAX_STORED_ASSISTANT_MESSAGES:
            ]
            st.session_state["assistant_pending"] = ""
            st.session_state["assistant_pending_images"] = []
            st.session_state["assistant_pending_mode"] = DEFAULT_ASSISTANT_MODE
            st.session_state["assistant_error"] = ""
            st.rerun()

        if not model_available:
            notice = ""
            if pending_images:
                notice = (
                    "当前未启用可用的视觉模型，图片内容尚未分析；"
                    "以下是基于文字描述得到的本地诊断。"
                )
            elif quota_blocked:
                notice = "当前模型额度暂不可用，本次先返回本地诊断结果。"
            reply = _local_diagnosis_reply(
                hits,
                kb,
                query=retrieval_query,
                image_skipped=bool(pending_images),
                notice=notice,
            )
            save_answer(
                reply,
                model="本地知识库",
                citation_check=validate_case_citations(reply, references),
                local_only=True,
            )

        try:
            reservation = usage_store.reserve_model_call(
                principal,
                config.max_requests_per_hour,
                "chat",
                daily_token_limit=config.daily_token_limit,
                now=now,
            )
        except UsageStoreError:
            reply = _local_diagnosis_reply(
                hits,
                kb,
                query=retrieval_query,
                notice="模型调用状态库暂不可用，本次已返回本地诊断结果。",
            )
            save_answer(
                reply,
                model="本地知识库",
                citation_check=validate_case_citations(reply, references),
                local_only=True,
            )
        if not reservation.allowed:
            reply = _local_diagnosis_reply(
                hits,
                kb,
                query=retrieval_query,
                notice="模型调用额度刚刚耗尽，本次先返回本地诊断结果，稍后可重试模型研判。",
            )
            save_answer(
                reply,
                model="本地知识库",
                citation_check=validate_case_citations(reply, references),
                local_only=True,
            )
        with st.chat_message("assistant"):
            reply_placeholder = st.empty()
            reply_parts: list[str] = []
            request_config = replace(
                config,
                model=(
                    selected_dialog_model
                    if selected_dialog_model in dialog_model_options
                    else config.model
                ),
            )
            client = ModelRouter(
                request_config, require_vision=bool(pending_images)
            )
            try:
                request_messages = build_assistant_messages(
                    pending,
                    hits,
                    st.session_state["assistant_messages"],
                    max_input_chars=config.max_input_chars,
                    image_data_urls=[
                        image.data_url for image in pending_images
                    ],
                    answer_mode=pending_mode,
                )
                for delta in client.stream(request_messages):
                    reply_parts.append(delta)
                    reply_placeholder.markdown("".join(reply_parts) + "▌")
                reply = "".join(reply_parts).strip()
            except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
                try:
                    usage_store.finish_model_call(
                        reservation.event_id,
                        model=client.model_used,
                        duration_ms=client.duration_ms,
                        attempts=client.total_attempts,
                        success=False,
                        usage=client.usage,
                    )
                except UsageStoreError:
                    pass
                reply = _local_diagnosis_reply(
                    hits,
                    kb,
                    query=retrieval_query,
                    notice=(
                        "大模型调用失败，已自动降级为本地诊断结果："
                        f"{exc} "
                    ),
                )
                save_answer(
                    reply,
                    model="本地知识库",
                    citation_check=validate_case_citations(
                        reply, references
                    ),
                    local_only=True,
                )
            else:
                usage_store.finish_model_call(
                    reservation.event_id,
                    model=client.model_used,
                    duration_ms=client.duration_ms,
                    attempts=client.total_attempts,
                    success=True,
                    usage=client.usage,
                )
                reply_placeholder.markdown(reply)
                save_answer(
                    reply,
                    model=client.model_used,
                    citation_check=validate_case_citations(
                        reply, references
                    ),
                    duration_ms=round(client.duration_ms),
                    attempts=client.total_attempts,
                    fallback_used=client.fallback_used,
                    answer_mode=pending_mode,
                )

    if st.session_state["assistant_error"]:
        with st.chat_message("assistant"):
            st.error(f"本次调用失败：{st.session_state['assistant_error']}")
        if not quota_blocked and st.button("重试上一条", key="assistant_retry"):
            st.session_state["assistant_error"] = ""
            st.rerun()
