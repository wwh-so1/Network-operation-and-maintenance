# -*- coding: utf-8 -*-
"""运维控制台的大模型配置状态与流式对话界面。"""

from __future__ import annotations

import time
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
    build_assistant_messages,
    build_retrieval_query,
    load_model_config,
    model_context_changed,
)
from session_state import clear_assistant_conversation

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
    effective_key = "" if clear_api_key else (api_key.strip() or current.api_key)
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


def render_model_settings(
    current: ModelConfig,
    has_server_error: bool,
    server_config: ModelConfig | None = None,
    administrator: bool = True,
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
    request_times = [
        float(stamp)
        for stamp in st.session_state.get("assistant_request_times", [])
        if now - float(stamp) < 3_600
    ]
    st.session_state["assistant_request_times"] = request_times
    test_times = [
        float(stamp)
        for stamp in st.session_state.get("model_settings_test_times", [])
        if now - float(stamp) < MODEL_TEST_COOLDOWN_SECONDS
    ]
    st.session_state["model_settings_test_times"] = test_times
    test_blocked = bool(
        test_times
        or (
            current.max_requests_per_hour > 0
            and len(request_times) >= current.max_requests_per_hour
        )
    )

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
                if test_clicked:
                    st.session_state["assistant_request_times"].append(now)
                    st.session_state["model_settings_test_times"].append(now)
                    probe_config = replace(
                        candidate,
                        max_tokens=min(16, candidate.max_tokens),
                        temperature=0,
                        max_requests_per_hour=0,
                    )
                    try:
                        with st.spinner("正在测试模型接口…"):
                            reply = ModelClient(probe_config).complete(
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
                    except (ModelAPIError, ModelConfigurationError, ValueError) as exc:
                        st.session_state["model_settings_notice"] = (
                            "error",
                            f"配置已保存，但接口测试失败：{exc}",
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
            st.session_state.pop("model_session_config", None)
            st.rerun()
    return current


def render_assistant(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    config: ModelConfig,
    config_error: str,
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
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            references = message.get("references", [])
            metadata: list[str] = []
            if references:
                metadata.append("本次参考资料：" + "、".join(references))
            if message.get("duration_ms") is not None:
                metadata.append(f"生成耗时：{message['duration_ms'] / 1000:.1f} 秒")
            if metadata:
                st.caption("　｜　".join(metadata))

    if config_error:
        st.error(f"模型配置无效，助手暂不可用：{config_error}")
    elif not config.is_ready:
        missing = "、".join(config.missing_fields)
        st.warning(f"请先配置 {missing}，再重启控制台。")
    now = time.time()
    request_times = [
        float(stamp)
        for stamp in st.session_state.get("assistant_request_times", [])
        if now - float(stamp) < 3_600
    ]
    st.session_state["assistant_request_times"] = request_times
    quota_blocked = (
        config.is_ready
        and config.max_requests_per_hour > 0
        and len(request_times) >= config.max_requests_per_hour
    )
    if config.is_ready and config.max_requests_per_hour > 0:
        remaining = max(0, config.max_requests_per_hour - len(request_times))
        st.caption(f"本会话最近一小时还可提问 {remaining} 次。")
    if quota_blocked:
        st.warning("本会话最近一小时的模型调用额度已用完，请稍后再试。")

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
        st.session_state["assistant_request_times"].append(now)
        retrieval_query = build_retrieval_query(
            pending, st.session_state["assistant_messages"]
        )
        with st.spinner("正在检索相关案例并生成回答…"):
            hits = engine.diagnose(retrieval_query, top_k=3)
        with st.chat_message("assistant"):
            reply_placeholder = st.empty()
            reply_parts: list[str] = []
            client = ModelClient(config)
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
            else:
                reply_placeholder.markdown(reply)
                references = [hit.case["id"] for hit in hits]
                new_messages = [
                    *st.session_state["assistant_messages"],
                    {"role": "user", "content": pending},
                    {
                        "role": "assistant",
                        "content": reply,
                        "references": references,
                        "retrieval_query": retrieval_query,
                        "duration_ms": round(client.last_duration_ms),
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
