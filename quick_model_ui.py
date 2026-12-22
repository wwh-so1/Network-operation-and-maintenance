# -*- coding: utf-8 -*-
"""对话输入区内的模型服务商快速配置界面。"""

from __future__ import annotations

import time
from dataclasses import replace

import streamlit as st

from model_api import (
    ModelAPIError,
    ModelClient,
    ModelConfig,
    ModelConfigurationError,
    model_context_changed,
)
from model_config_helpers import _validated_web_config
from model_providers import PROVIDERS, provider_preset
from session_state import clear_assistant_conversation
from state_helpers import finish_model_call_safely
from usage_store import UsageStore, UsageStoreError

MODEL_TEST_COOLDOWN_SECONDS = 60


def _reset_quick_model_form() -> None:
    """切换服务商时清除快速表单中的地址、模型和临时密钥。"""
    for key in list(st.session_state):
        if key in {
            "quick_model_name",
            "quick_model_api_url",
            "quick_model_api_key",
            "quick_model_submitted_key",
        } or key.startswith("quick_model_choice_"):
            st.session_state.pop(key, None)


def _capture_and_clear_quick_model_key() -> None:
    """快速配置提交时转存密钥并立即清空会话中的输入控件。"""
    st.session_state["quick_model_submitted_key"] = st.session_state.get(
        "quick_model_api_key", ""
    )
    st.session_state["quick_model_api_key"] = ""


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
        finish_model_call_safely(
            store,
            reservation.event_id,
            model=probe_config.model,
            duration_ms=client.last_duration_ms,
            attempts=client.last_attempts,
            success=success,
            usage=client.last_usage,
        )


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
        initial_provider = (
            current.provider
            if current.provider in provider_ids
            else "openai-compatible"
        )
        st.session_state["quick_model_provider"] = initial_provider
        st.session_state["quick_model_form_provider"] = initial_provider
        st.session_state["quick_model_config_signature"] = config_signature
    provider_id = st.selectbox(
        "模型服务商",
        options=provider_ids,
        format_func=lambda value: provider_preset(value).label,
        key="quick_model_provider",
        on_change=_reset_quick_model_form,
        help="选择常用服务商后，模型和接口地址都可留空并使用推荐默认值。",
    )
    normalized_provider_id = str(provider_id)
    # 浏览器会回传被移除控件的旧值；在创建常用模型控件前再次核对服务商归属。
    if (
        st.session_state.get("quick_model_form_provider")
        != normalized_provider_id
    ):
        _reset_quick_model_form()
        st.session_state["quick_model_form_provider"] = normalized_provider_id
    preset = provider_preset(str(provider_id))
    model_options = list(preset.models)
    custom_endpoint = preset.id == "openai-compatible"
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
            key=f"quick_model_choice_{preset.id}",
            help="优先选择服务商常用模型；需要其他版本时可在下方填写自定义名称。",
        )
    validation_notice = st.empty()
    with st.form(
        "quick_model_settings_form",
        clear_on_submit=True,
        border=True,
    ):
        if custom_endpoint:
            guidance = (
                "自定义接口需要先填写模型名称和完整接口地址；"
                "无认证的私有网关可以留空密钥。"
            )
        elif preset.id == "ollama":
            guidance = "本机 Ollama 已提供默认地址和模型，通常无需 API 密钥。"
        else:
            guidance = (
                f"{preset.label} 已提供推荐地址和模型，填写 API 密钥后即可启用。"
            )
        st.caption(
            guidance
            + "预算、视觉模型等高级项仍在侧边栏设置。"
        )
        with st.expander(
            (
                "模型名称与接口地址（必填）"
                if custom_endpoint
                else "自定义模型与接口地址（高级，可选）"
            ),
            expanded=(
                custom_endpoint
                or not model_options
            ),
        ):
            model = st.text_input(
                "模型名称" if custom_endpoint else "自定义模型（可选）",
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
                    else "填写服务商控制台中的模型 ID"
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
                help=(
                    "填写完整的聊天补全地址，或可自动补全的 /v1 基地址。"
                    if custom_endpoint
                    else "只有私有网关或非默认地址才需要填写。"
                ),
            )
        api_key = st.text_input(
            "API 密钥（可选）" if custom_endpoint or preset.id == "ollama" else "API 密钥",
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
                    else (
                        "无认证网关可留空"
                        if custom_endpoint
                        else "粘贴服务商 API 密钥"
                    )
                )
            ),
            autocomplete="off",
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
        if not candidate.is_ready:
            missing = "、".join(candidate.missing_field_labels)
            raise ModelConfigurationError(f"请先填写{missing}。")
    except ModelConfigurationError as exc:
        validation_notice.error(str(exc))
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
