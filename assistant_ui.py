# -*- coding: utf-8 -*-
"""运维控制台的大模型配置状态与流式对话界面。"""

from __future__ import annotations

import time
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
)

MAX_ASSISTANT_QUESTION_CHARS = 2_000
MAX_STORED_ASSISTANT_MESSAGES = 16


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
        st.info(f"尚未配置：{missing}。填写后重启控制台即可使用。")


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
