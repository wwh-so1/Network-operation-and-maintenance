# -*- coding: utf-8 -*-
"""对话模型下拉框的状态同步与上下文隔离。"""

from __future__ import annotations

import streamlit as st

from model_api import ModelConfig
from model_providers import provider_preset
from session_state import clear_assistant_conversation

DIALOG_MODEL_EMPTY_LABEL = "请先配置文字模型"


def dialog_model_options(config: ModelConfig) -> list[str]:
    """组合当前模型与供应商常用模型，供每轮对话自由切换。"""
    if not config.model:
        return []
    preset = provider_preset(config.provider)
    return list(dict.fromkeys((config.model, *preset.models)))


def apply_dialog_model_change() -> None:
    """对话模型变化时丢弃旧上下文，防止不同模型交叉解释历史回答。"""
    selected = str(st.session_state.get("assistant_dialog_model", ""))
    previous = str(st.session_state.get("assistant_active_model", ""))
    if previous and selected and previous != selected:
        clear_assistant_conversation(st.session_state)
    if selected:
        st.session_state["assistant_active_model"] = selected


def synchronize_dialog_model(config: ModelConfig) -> None:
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
    options = dialog_model_options(config)
    selected = str(st.session_state.get("assistant_dialog_model", ""))
    if not options:
        st.session_state["assistant_dialog_model"] = (
            DIALOG_MODEL_EMPTY_LABEL
        )
        st.session_state["assistant_active_model"] = ""
    elif previous_signature != signature or selected not in options:
        st.session_state["assistant_dialog_model"] = options[0]
        st.session_state["assistant_active_model"] = options[0]
