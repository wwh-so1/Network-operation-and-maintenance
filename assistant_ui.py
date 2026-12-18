# -*- coding: utf-8 -*-
"""运维控制台的大模型配置状态与流式对话界面。"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from pathlib import Path

import streamlit as st

from diagnosis import DiagnosisEngine
from knowledge_base import KnowledgeBase
from model_api import (
    ModelAPIError,
    ModelClient,
    ModelConfig,
    ModelConfigurationError,
    ModelRouter,
    build_assistant_messages,
    build_retrieval_query,
    load_model_config,
    model_context_changed,
    model_origin_changed,
    validate_case_citations,
)
from session_state import clear_assistant_conversation
from usage_store import UsageReservation, UsageStore, UsageStoreError

MAX_ASSISTANT_QUESTION_CHARS = 2_000
MAX_STORED_ASSISTANT_MESSAGES = 16
MODEL_TEST_COOLDOWN_SECONDS = 60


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
        st.success(f"模型：{config.model}")
        st.caption(f"服务主机：{config.service_host}；密钥仅由服务端读取。")
    else:
        missing = "、".join(config.missing_fields)
        st.info(f"尚未配置：{missing}。请在下方“模型接口设置”中填写。")


def _validated_web_config(
    current: ModelConfig,
    api_url: str,
    model: str,
    api_key: str,
    clear_api_key: bool,
) -> ModelConfig:
    """用环境配置解析器校验网页输入，保留当前会话的高级参数。"""
    supplied_key = api_key.strip()
    proposed = ModelConfig(api_url=api_url.strip(), model=model.strip())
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
            "LLM_MODEL": model.strip(),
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


def _capture_and_clear_web_key() -> None:
    """表单提交时暂存密钥并立即清空密码控件，避免密钥继续驻留页面状态。"""
    st.session_state["model_settings_submitted_key"] = st.session_state.get(
        "model_settings_key", ""
    )
    st.session_state["model_settings_key"] = ""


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
            now=now,
        )
        test_blocked = bool(
            snapshot["test_retry_after"] > 0
            or (
                current.max_requests_per_hour > 0
                and snapshot["remaining"] == 0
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
        with st.form("model_settings_form", clear_on_submit=True):
            api_url = st.text_input(
                "模型接口地址",
                value=current.api_url,
                key="model_settings_url",
                placeholder="https://模型服务域名/v1/chat/completions",
                help="填写完整的 Chat Completions 接口地址。",
            )
            model = st.text_input(
                "模型名称",
                value=current.model,
                key="model_settings_model",
                placeholder="例如：deepseek-chat",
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
            save_clicked = st.form_submit_button(
                "保存配置",
                type="primary",
                width="stretch",
                on_click=_capture_and_clear_web_key,
            )
            test_clicked = st.form_submit_button(
                "保存并测试",
                width="stretch",
                disabled=test_blocked,
                on_click=_capture_and_clear_web_key,
            )
        if test_blocked:
            st.caption("本会话已用完调用额度，或距离上次连接测试不足 60 秒。")

        if save_clicked or test_clicked:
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
                                "tested": bool(test_clicked),
                                "context_cleared": context_changed,
                                "new_key_supplied": bool(submitted_key),
                            },
                        )
                    except UsageStoreError:
                        pass
                if test_clicked:
                    try:
                        reservation = usage_store.reserve_model_call(
                            principal,
                            current.max_requests_per_hour,
                            "test",
                            cooldown_seconds=MODEL_TEST_COOLDOWN_SECONDS,
                            now=now,
                        )
                    except UsageStoreError as exc:
                        reservation = UsageReservation(
                            False, str(exc), 0, 0, 1
                        )
                    if not reservation.allowed:
                        reason = (
                            f"连接测试需要等待 {reservation.retry_after} 秒。"
                            if reservation.reason == "test_cooldown"
                            else (
                                f"本会话调用额度已用完，请等待 "
                                f"{reservation.retry_after} 秒。"
                                if reservation.reason == "quota_exhausted"
                                else reservation.reason
                            )
                        )
                        st.session_state["model_settings_notice"] = (
                            "error",
                            f"配置已保存，但未执行连接测试：{reason}",
                        )
                        st.rerun()
                    probe_config = replace(
                        candidate,
                        max_tokens=min(16, candidate.max_tokens),
                        temperature=0,
                        max_requests_per_hour=0,
                    )
                    probe_client = ModelClient(probe_config)
                    try:
                        with st.spinner("正在测试模型接口…"):
                            reply = probe_client.complete(
                                [
                                    {
                                        "role": "user",
                                        "content": "这是接口连通性测试，请只回复：连接成功",
                                    }
                                ]
                            )
                        st.session_state["model_settings_notice"] = (
                            "success",
                            f"接口测试成功，模型返回：{reply[:80]}"
                            + ("；已清空旧模型对话。" if context_changed else ""),
                        )
                        usage_store.finish_model_call(
                            reservation.event_id,
                            model=candidate.model,
                            duration_ms=probe_client.last_duration_ms,
                            attempts=probe_client.last_attempts,
                            success=True,
                            usage=probe_client.last_usage,
                        )
                    except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
                        st.session_state["model_settings_notice"] = (
                            "error",
                            f"配置已保存，但接口测试失败：{exc}",
                        )
                        usage_store.finish_model_call(
                            reservation.event_id,
                            model=candidate.model,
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
        if st.button("恢复服务端模型设置", key="model_settings_reset"):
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


def render_assistant(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    config: ModelConfig,
    config_error: str,
    principal: str = "local",
    retriever=None,
) -> None:
    """在控制台展示带知识库检索的大模型对话。"""
    st.caption("智能问答")
    st.markdown("### 大模型运维助手")
    st.caption(
        "结合内置或当前会话上传的知识库回答追问。问题、最近 8 条对话和最多 3 条相关案例"
        "会发送到所配置的模型服务，请勿输入密码、密钥等敏感信息。"
    )

    header_col, clear_col = st.columns([5, 1])
    header_col.markdown("**对话记录**")
    clear_clicked = clear_col.button(
        "清空对话",
        key="assistant_clear",
        disabled=not (
            st.session_state["assistant_messages"]
            or st.session_state["assistant_pending"]
        ),
        width="stretch",
    )
    if clear_clicked:
        st.session_state["assistant_messages"] = []
        st.session_state["assistant_pending"] = ""
        st.session_state["assistant_error"] = ""

    messages = list(st.session_state["assistant_messages"])
    if not messages and not st.session_state["assistant_pending"]:
        st.info("还没有对话。配置模型后，可提问“请根据案例说明应如何逐步定位这个问题”。")
    for message_index, message in enumerate(messages):
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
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

    if config_error:
        st.error(f"模型配置无效，助手暂不可用：{config_error}")
    elif not config.is_ready:
        missing = "、".join(config.missing_fields)
        st.warning(f"请先配置 {missing}，再重启控制台。")
    now = time.time()
    usage_error = ""
    try:
        usage_store = UsageStore()
        snapshot = usage_store.usage_snapshot(
            principal,
            config.max_requests_per_hour,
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
        )
    )
    if config.is_ready and config.max_requests_per_hour > 0:
        remaining = max(0, snapshot["remaining"])
        st.caption(
            f"当前账号最近一小时还可提问 {remaining} 次；额度由服务端持久化。"
        )
    if usage_error:
        st.error(usage_error)
    if quota_blocked:
        if not usage_error:
            retry_minutes = max(1, (snapshot["quota_retry_after"] + 59) // 60)
            st.warning(
                f"当前账号最近一小时的模型调用额度已用完，约 {retry_minutes} 分钟后恢复。"
            )

    with st.form("assistant_form", clear_on_submit=True, border=False):
        question = st.text_area(
            "向大模型提问",
            key="assistant_question",
            height=90,
            max_chars=MAX_ASSISTANT_QUESTION_CHARS,
            placeholder="例如：这个故障还需要核对哪些信息？按什么顺序排查更安全？",
            label_visibility="collapsed",
            disabled=not config.is_ready or bool(config_error) or quota_blocked,
        )
        submitted = st.form_submit_button(
            "发送问题",
            type="primary",
            disabled=not config.is_ready or bool(config_error) or quota_blocked,
            width="stretch",
        )

    if submitted:
        cleaned_question = (question or "").strip()
        if cleaned_question:
            st.session_state["assistant_pending"] = cleaned_question
            st.session_state["assistant_error"] = ""
        else:
            st.warning("请输入要询问的问题。")

    pending = st.session_state["assistant_pending"]
    if not pending:
        return

    with st.chat_message("user"):
        st.markdown(pending)

    if (
        config.is_ready
        and not config_error
        and not st.session_state["assistant_error"]
        and not quota_blocked
    ):
        try:
            reservation = usage_store.reserve_model_call(
                principal,
                config.max_requests_per_hour,
                "chat",
                now=now,
            )
        except UsageStoreError as exc:
            reservation = UsageReservation(False, str(exc), 0, 0, 1)
        if not reservation.allowed:
            st.session_state["assistant_error"] = (
                f"模型调用额度已用完，约 {max(1, (reservation.retry_after + 59) // 60)} 分钟后恢复。"
                if reservation.reason == "quota_exhausted"
                else reservation.reason
            )
            st.rerun()
        retrieval_query = build_retrieval_query(
            pending, st.session_state["assistant_messages"]
        )
        with st.spinner("正在检索相关案例并生成回答…"):
            hits = retriever.search(retrieval_query, top_k=3) if retriever else engine.diagnose(retrieval_query, top_k=3)
        with st.chat_message("assistant"):
            reply_placeholder = st.empty()
            reply_parts: list[str] = []
            client = ModelRouter(config)
            try:
                request_messages = build_assistant_messages(
                    pending,
                    hits,
                    st.session_state["assistant_messages"],
                    max_input_chars=config.max_input_chars,
                )
                for delta in client.stream(request_messages):
                    reply_parts.append(delta)
                    reply_placeholder.markdown("".join(reply_parts) + "▌")
                reply = "".join(reply_parts).strip()
            except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
                st.session_state["assistant_error"] = str(exc)
                usage_store.finish_model_call(
                    reservation.event_id,
                    model=client.model_used,
                    duration_ms=client.duration_ms,
                    attempts=client.total_attempts,
                    success=False,
                    usage=client.usage,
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
                references = [hit.case["id"] for hit in hits]
                new_messages = [
                    *st.session_state["assistant_messages"],
                    {"role": "user", "content": pending},
                    {
                        "role": "assistant",
                        "content": reply,
                        "references": references,
                        "citation_check": validate_case_citations(
                            reply, references
                        ),
                        "message_id": uuid.uuid4().hex,
                        "model": client.model_used,
                        "retrieval_query": retrieval_query,
                        "duration_ms": round(client.duration_ms),
                        "attempts": client.total_attempts,
                        "fallback_used": client.fallback_used,
                    },
                ]
                st.session_state["assistant_messages"] = new_messages[
                    -MAX_STORED_ASSISTANT_MESSAGES:
                ]
                st.session_state["assistant_pending"] = ""
                st.session_state["assistant_error"] = ""
                st.rerun()

    if st.session_state["assistant_error"]:
        with st.chat_message("assistant"):
            st.error(f"本次调用失败：{st.session_state['assistant_error']}")
        if not quota_blocked and st.button("重试上一条", key="assistant_retry"):
            st.session_state["assistant_error"] = ""
            st.rerun()
