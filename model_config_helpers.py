# -*- coding: utf-8 -*-
"""Streamlit 模型配置表单与环境配置解析器之间的共享校验。"""

from __future__ import annotations

from model_api import (
    ModelConfig,
    ModelConfigurationError,
    load_model_config,
    model_origin_changed,
)
from model_providers import provider_preset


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
    origin_changed = (
        model_origin_changed(current, proposed)
        if current.api_url
        else False
    )
    if (
        current.api_key
        and origin_changed
        and not supplied_key
        and not clear_api_key
    ):
        raise ModelConfigurationError(
            "模型服务来源已变化，必须重新输入新服务的 API 密钥；"
            "如果新服务无需密钥，请勾选清除当前会话密钥。"
        )
    effective_key = (
        ""
        if clear_api_key
        else (
            supplied_key
            or ("" if origin_changed else current.api_key)
        )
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
            "LLM_MAX_REQUESTS_PER_HOUR": str(
                current.max_requests_per_hour
            ),
            "LLM_MAX_INPUT_CHARS": str(current.max_input_chars),
            "LLM_MAX_RETRIES": str(current.max_retries),
            "LLM_TOTAL_TIMEOUT_SECONDS": str(
                current.total_timeout_seconds
            ),
            "LLM_FALLBACK_MODELS": ",".join(current.fallback_models),
            "LLM_ALLOW_INSECURE_HTTP": (
                "true" if current.allow_insecure_http else "false"
            ),
        }
    )
