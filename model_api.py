# -*- coding: utf-8 -*-
"""大模型调用与知识库上下文组装。

只依赖 Python 标准库，支持 OpenAI Chat Completions、Anthropic Messages 和
Google Gemini 原生协议。配置由服务端环境变量、Streamlit 密钥文件或管理员
在当前会话中提供，密钥不写入页面状态以外的持久化存储。
"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import re
import socket
import time
import uuid
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit

from model_context import (
    ASSISTANT_MODE_LABELS,
    ASSISTANT_MODE_OPTIONS,
    DEFAULT_ASSISTANT_MODE,
    DIAGNOSIS_SYSTEM_PROMPT,
    IMAGE_ANALYSIS_GUIDANCE,
    RETRIEVAL_FOLLOW_UP_MARKERS,
    SYSTEM_PROMPT,
    build_assistant_messages,
    build_diagnosis_messages,
    build_retrieval_query,
    diagnosis_confidence,
    format_case_context,
)
from model_limits import (
    MAX_CASE_CHARS,
    MAX_HISTORY_CHARS,
    MAX_HISTORY_MESSAGES,
    MAX_IMAGE_DATA_URL_CHARS,
    MAX_MULTIMODAL_IMAGES,
    content_chars as _content_chars,
    image_data_url_valid as _image_data_url_valid,
)
from model_network_policy import (
    normalize_allowed_cidrs,
    normalize_allowed_hosts,
    validate_model_egress,
)
from model_providers import provider_preset
from vendor_knowledge import (
    detect_vendor_ids,
    format_vendor_context,
    profile_key_for_category,
)

MAX_RESPONSE_BYTES = 2_000_000
MAX_ERROR_BYTES = 16_384

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class ModelConfigurationError(ValueError):
    """模型调用配置无效。"""


class ModelAPIError(RuntimeError):
    """模型服务不可用或返回了无效响应。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class ModelConfig:
    """一次模型调用所需的服务端配置。"""

    api_url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    timeout_seconds: float = 60.0
    max_tokens: int = 900
    temperature: float = 0.2
    allow_insecure_http: bool = False
    max_requests_per_hour: int = 20
    max_input_chars: int = 12_000
    max_retries: int = 2
    total_timeout_seconds: float = 120.0
    fallback_models: tuple[str, ...] = ()
    vision_model: str = ""
    daily_token_limit: int = 0
    input_cost_per_million: float = 0.0
    output_cost_per_million: float = 0.0
    cost_currency: str = "CNY"
    auth_mode: str = "bearer"
    provider: str = "openai-compatible"
    protocol: str = "openai_chat"
    allowed_hosts: tuple[str, ...] = ()
    allowed_cidrs: tuple[str, ...] = ()
    block_private_addresses: bool = False

    @property
    def missing_fields(self) -> list[str]:
        """返回尚未填写的必填项。本地兼容服务可以不设置密钥。"""
        missing = []
        if not self.api_url:
            missing.append("LLM_API_URL")
        if not self.model:
            missing.append("LLM_MODEL")
        return missing

    @property
    def missing_field_labels(self) -> list[str]:
        """返回面向控制台用户的必填项名称，不暴露环境变量语法。"""
        labels = {
            "LLM_API_URL": "模型接口地址",
            "LLM_MODEL": "模型名称",
        }
        return [
            labels.get(field, field)
            for field in self.missing_fields
        ]

    @property
    def is_ready(self) -> bool:
        return not self.missing_fields

    @property
    def service_host(self) -> str:
        """仅返回服务主机，供界面显示而不暴露可能含参数的完整地址。"""
        try:
            parsed = urlsplit(self.api_url)
            return parsed.hostname or ""
        except ValueError:
            return ""


def model_context_changed(before: ModelConfig, after: ModelConfig) -> bool:
    """接口地址、协议、服务商、文本模型或视觉模型变化后应清空旧对话。"""
    return (
        before.api_url.rstrip("/") != after.api_url.rstrip("/")
        or before.provider != after.provider
        or before.protocol != after.protocol
        or before.model.strip() != after.model.strip()
        or before.vision_model.strip() != after.vision_model.strip()
    )


def model_origin_changed(before: ModelConfig, after: ModelConfig) -> bool:
    """判断协议、主机或有效端口是否变化；密钥不得跨来源自动沿用。"""
    try:
        old = urlsplit(before.api_url)
        new = urlsplit(after.api_url)
        old_port = old.port or (443 if old.scheme.lower() == "https" else 80)
        new_port = new.port or (443 if new.scheme.lower() == "https" else 80)
    except ValueError:
        return True
    return (
        before.provider,
        before.protocol,
        old.scheme.lower(),
        (old.hostname or "").lower(),
        old_port,
    ) != (
        after.provider,
        after.protocol,
        new.scheme.lower(),
        (new.hostname or "").lower(),
        new_port,
    )


def normalize_chat_completions_url(api_url: str) -> str:
    """把常见 API 基地址规范为完整聊天补全地址，保留已有查询参数。"""
    raw = str(api_url).strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    path = parsed.path.rstrip("/")
    if path.endswith("/chat/completions"):
        normalized_path = path
    elif not path or re.search(r"/v\d+(?:\.\d+)?$", path):
        normalized_path = f"{path}/chat/completions"
    else:
        normalized_path = path
    return parsed._replace(path=normalized_path).geturl()


def estimate_model_cost(
    config: ModelConfig,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """按当前配置单价估算费用；未配置单价时返回 0。"""
    return (
        max(0, int(prompt_tokens))
        * max(0.0, float(config.input_cost_per_million))
        + max(0, int(completion_tokens))
        * max(0.0, float(config.output_cost_per_million))
    ) / 1_000_000


def token_usage_summary(
    config: ModelConfig, snapshot: Mapping[str, Any]
) -> str:
    """生成最近 24 小时令牌、预算和费用说明。"""
    prompt = max(0, int(snapshot.get("daily_prompt_tokens", 0)))
    completion = max(0, int(snapshot.get("daily_completion_tokens", 0)))
    budget = max(0, int(config.daily_token_limit))
    parts = [f"最近 24 小时输入 {prompt:,}、输出 {completion:,} 令牌"]
    if budget > 0:
        remaining = max(0, int(snapshot.get("daily_token_remaining", 0)))
        parts.append(f"预算余量 {remaining:,} / {budget:,}")
    estimated = estimate_model_cost(config, prompt, completion)
    if config.input_cost_per_million or config.output_cost_per_million:
        parts.append(
            f"按当前单价估算 {config.cost_currency} {estimated:.4f}"
        )
    return "；".join(parts)


_CASE_CITATION_PATTERN = re.compile(
    r"[\[【［]\s*([A-Z][A-Z0-9]*-\d{1,4})\s*[\]】］]"
)


def validate_case_citations(
    answer: str,
    allowed_case_ids: Sequence[str],
) -> dict[str, list[str]]:
    """核对模型显式引用的案例编号是否来自本轮检索。"""
    allowed = {case_id.upper() for case_id in allowed_case_ids}
    cited = sorted(
        {
            match.upper()
            for match in _CASE_CITATION_PATTERN.findall(answer)
        }
    )
    return {
        "cited": cited,
        "valid": [case_id for case_id in cited if case_id in allowed],
        "invalid": [case_id for case_id in cited if case_id not in allowed],
    }


def load_model_config(
    environ: Mapping[str, str] | None = None,
    secrets: Mapping[str, Any] | None = None,
) -> ModelConfig:
    """从环境变量或 ``[llm]`` 密钥段加载配置并校验取值范围。"""
    import os

    env = os.environ if environ is None else environ
    secret_section: Mapping[str, Any] = {}
    if secrets is not None:
        candidate = secrets.get("llm", {})
        if isinstance(candidate, Mapping):
            secret_section = candidate

    def text_setting(env_name: str, secret_name: str) -> str:
        # 环境变量优先；密钥文件中的 [llm] 段使用简短字段名。
        value: Any = env.get(env_name)
        if value is None or not str(value).strip():
            value = secret_section.get(secret_name)
        return str(value).strip() if value is not None else ""

    def number_setting(
        env_name: str,
        secret_name: str,
        default: int | float,
        minimum: int | float,
        maximum: int | float,
        *,
        integer: bool = False,
    ) -> int | float:
        raw: Any = env.get(env_name)
        if raw is None or not str(raw).strip():
            raw = secret_section.get(secret_name, default)
        try:
            value = int(raw) if integer else float(raw)
        except (TypeError, ValueError) as exc:
            raise ModelConfigurationError(
                f"模型配置项 {env_name} 必须是数字。"
            ) from exc
        if value < minimum or value > maximum:
            raise ModelConfigurationError(
                f"模型配置项 {env_name} 必须在 {minimum} 到 {maximum} 之间。"
            )
        return value

    def boolean_setting(env_name: str, secret_name: str) -> bool:
        raw: Any = env.get(env_name)
        if raw is None or not str(raw).strip():
            raw = secret_section.get(secret_name, False)
        if isinstance(raw, bool):
            return raw
        normalized = str(raw).strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        raise ModelConfigurationError(f"模型配置项 {env_name} 必须是布尔值。")

    provider = provider_preset(
        text_setting("LLM_PROVIDER", "provider") or "openai-compatible"
    )
    raw_api_url = text_setting("LLM_API_URL", "api_url")
    api_url = raw_api_url or provider.api_url
    if provider.protocol == "openai_chat":
        api_url = normalize_chat_completions_url(api_url)
    model = text_setting("LLM_MODEL", "model")
    vision_model = text_setting("LLM_VISION_MODEL", "vision_model")
    cost_currency = (
        text_setting("LLM_COST_CURRENCY", "cost_currency") or "CNY"
    ).upper()
    auth_mode = (
        text_setting("LLM_AUTH_MODE", "auth_mode") or provider.auth_mode
    ).lower()
    if auth_mode not in {"bearer", "api-key"}:
        raise ModelConfigurationError(
            "LLM_AUTH_MODE 只能是 bearer 或 api-key。"
        )
    api_key = text_setting("LLM_API_KEY", "api_key")
    allow_insecure_http = boolean_setting(
        "LLM_ALLOW_INSECURE_HTTP", "allow_insecure_http"
    )
    timeout = float(
        number_setting("LLM_TIMEOUT_SECONDS", "timeout_seconds", 60, 5, 300)
    )
    max_tokens = int(
        number_setting("LLM_MAX_TOKENS", "max_tokens", 900, 64, 4_096, integer=True)
    )
    temperature = float(
        number_setting("LLM_TEMPERATURE", "temperature", 0.2, 0, 2)
    )
    max_requests_per_hour = int(
        number_setting(
            "LLM_MAX_REQUESTS_PER_HOUR",
            "max_requests_per_hour",
            20,
            0,
            10_000,
            integer=True,
        )
    )
    max_input_chars = int(
        number_setting(
            "LLM_MAX_INPUT_CHARS",
            "max_input_chars",
            12_000,
            3_000,
            200_000,
            integer=True,
        )
    )
    max_retries = int(
        number_setting(
            "LLM_MAX_RETRIES",
            "max_retries",
            2,
            0,
            5,
            integer=True,
        )
    )
    total_timeout_seconds = float(
        number_setting(
            "LLM_TOTAL_TIMEOUT_SECONDS",
            "total_timeout_seconds",
            120,
            10,
            900,
        )
    )
    daily_token_limit = int(
        number_setting(
            "LLM_DAILY_TOKEN_LIMIT",
            "daily_token_limit",
            0,
            0,
            50_000_000,
            integer=True,
        )
    )
    input_cost_per_million = float(
        number_setting(
            "LLM_INPUT_COST_PER_MILLION",
            "input_cost_per_million",
            0,
            0,
            100_000,
        )
    )
    output_cost_per_million = float(
        number_setting(
            "LLM_OUTPUT_COST_PER_MILLION",
            "output_cost_per_million",
            0,
            0,
            100_000,
        )
    )
    if not re.fullmatch(r"[A-Z0-9]{2,8}", cost_currency):
        raise ModelConfigurationError(
            "LLM_COST_CURRENCY 必须是 2～8 位字母或数字代码，例如 CNY。"
        )
    fallback_models = tuple(
        dict.fromkeys(
            item.strip()
            for item in str(
                env.get("LLM_FALLBACK_MODELS")
                or secret_section.get("fallback_models", "")
            ).split(",")
            if item.strip()
        )
    )
    raw_allowed_hosts = (
        env.get("LLM_ALLOWED_HOSTS")
        or secret_section.get("allowed_hosts", "")
    )
    try:
        allowed_hosts = normalize_allowed_hosts(raw_allowed_hosts)
    except ValueError as exc:
        raise ModelConfigurationError(
            f"LLM_ALLOWED_HOSTS 配置无效：{exc}"
        ) from None
    raw_allowed_cidrs = (
        env.get("LLM_ALLOWED_CIDRS")
        or secret_section.get("allowed_cidrs", "")
    )
    try:
        allowed_cidrs = normalize_allowed_cidrs(raw_allowed_cidrs)
    except ValueError as exc:
        raise ModelConfigurationError(
            f"LLM_ALLOWED_CIDRS 配置无效：{exc}"
        ) from None
    block_private_addresses = boolean_setting(
        "LLM_BLOCK_PRIVATE_ADDRESSES",
        "block_private_addresses",
    )

    if api_url:
        try:
            parsed_url = urlsplit(api_url)
            valid_url = (
                parsed_url.scheme in {"http", "https"}
                and bool(parsed_url.netloc)
                and parsed_url.username is None
                and parsed_url.password is None
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ModelConfigurationError(
                "LLM_API_URL 必须是有效的 HTTP 或 HTTPS 地址，且不能包含账号密码。"
            )
        host = parsed_url.hostname or ""
        try:
            loopback_host = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback_host = host == "localhost"
        if (
            parsed_url.scheme == "http"
            and not loopback_host
            and not allow_insecure_http
        ):
            raise ModelConfigurationError(
                "远程模型地址必须使用 HTTPS；仅在可信内网确需 HTTP 时设置 "
                "LLM_ALLOW_INSECURE_HTTP=true。"
            )

    return ModelConfig(
        api_url=api_url,
        model=model,
        api_key=api_key,
        timeout_seconds=timeout,
        max_tokens=max_tokens,
        temperature=temperature,
        allow_insecure_http=allow_insecure_http,
        max_requests_per_hour=max_requests_per_hour,
        max_input_chars=max_input_chars,
        max_retries=max_retries,
        total_timeout_seconds=total_timeout_seconds,
        fallback_models=fallback_models,
        vision_model=vision_model,
        daily_token_limit=daily_token_limit,
        input_cost_per_million=input_cost_per_million,
        output_cost_per_million=output_cost_per_million,
        cost_currency=cost_currency,
        auth_mode=auth_mode,
        provider=provider.id,
        protocol=provider.protocol,
        allowed_hosts=allowed_hosts,
        allowed_cidrs=allowed_cidrs,
        block_private_addresses=block_private_addresses,
    )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拒绝重定向，避免认证请求被转发到其他地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _estimate_text_tokens(text: str) -> int:
    """估算文本令牌：中文按字、英文和数字按约四字符一令牌。"""
    ascii_chars = sum(1 for char in text if ord(char) < 128)
    other_chars = len(text) - ascii_chars
    return max(
        1 if text else 0,
        math.ceil(ascii_chars / 4 + other_chars),
    )


def _estimate_message_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    total = 4
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += _estimate_text_tokens(content) + 4
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, Mapping):
                    continue
                if part.get("type") == "text":
                    total += _estimate_text_tokens(
                        str(part.get("text", ""))
                    ) + 2
                elif part.get("type") == "image_url":
                    total += 768
    return max(1, total)


def _normalize_message_content(
    content: object, role: str
) -> str | list[dict[str, Any]]:
    if isinstance(content, str):
        clean = content.strip()
        if not clean:
            raise ValueError("模型消息必须包含非空内容。")
        return clean
    if role != "user" or not isinstance(content, list):
        raise ValueError("只有用户消息可以包含多模态内容。")
    normalized: list[dict[str, Any]] = []
    image_count = 0
    for part in content:
        if not isinstance(part, Mapping):
            raise ValueError("多模态消息片段格式无效。")
        part_type = str(part.get("type", "")).strip()
        if part_type == "text":
            text = str(part.get("text", "")).strip()
            if not text:
                raise ValueError("多模态文本片段不能为空。")
            normalized.append({"type": "text", "text": text})
        elif part_type == "image_url":
            image = part.get("image_url")
            url = (
                image.get("url", "")
                if isinstance(image, Mapping)
                else ""
            )
            if not _image_data_url_valid(url):
                raise ValueError("图片消息必须是受支持的 Base64 Data URL。")
            image_count += 1
            if image_count > MAX_MULTIMODAL_IMAGES:
                raise ValueError(
                    f"单条消息最多包含 {MAX_MULTIMODAL_IMAGES} 张图片。"
                )
            normalized.append(
                {"type": "image_url", "image_url": {"url": str(url)}}
            )
        else:
            raise ValueError("不支持的多模态消息片段类型。")
    if not normalized:
        raise ValueError("多模态消息不能为空。")
    return normalized


class ModelClient:
    """按服务商原生协议调用大模型服务。"""

    def __init__(self, config: ModelConfig) -> None:
        if not config.is_ready:
            missing = "、".join(config.missing_fields)
            raise ModelConfigurationError(f"缺少模型配置：{missing}")
        if config.protocol not in {
            "openai_chat",
            "anthropic_messages",
            "gemini_generate_content",
        }:
            raise ModelConfigurationError(
                f"不支持的模型协议：{config.protocol}"
            )
        self.config = config
        self._opener = urllib.request.build_opener(_NoRedirectHandler())
        self.last_duration_ms = 0.0
        self.last_request_id = ""
        self.last_usage: dict[str, int] = {}
        self.last_usage_estimated = False
        self.last_attempts = 0
        self._deadline = 0.0

    def _open(self, request: urllib.request.Request):
        try:
            validate_model_egress(
                self.config.api_url,
                allowed_hosts=self.config.allowed_hosts,
                allowed_cidrs=self.config.allowed_cidrs,
                block_private_addresses=self.config.block_private_addresses,
            )
        except ValueError as exc:
            raise ModelAPIError(str(exc), retryable=False) from None
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise ModelAPIError("模型调用超过总截止时间。", retryable=False)
        return self._opener.open(
            request,
            timeout=max(0.1, min(self.config.timeout_seconds, remaining)),
        )

    def _build_request(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        stream: bool,
        idempotency_key: str | None = None,
    ) -> urllib.request.Request:
        if not messages:
            raise ValueError("模型消息不能为空。")
        normalized_messages: list[dict[str, Any]] = []
        for message in messages:
            role = str(message.get("role", "")).strip()
            if role not in {"system", "user", "assistant"}:
                raise ValueError("模型消息必须包含有效的 role 与 content。")
            content = _normalize_message_content(
                message.get("content"), role
            )
            normalized_messages.append({"role": role, "content": content})

        headers = {
            "Accept": (
                "text/event-stream"
                if stream
                else "application/json"
            ),
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "network-ops-manual/1.0",
        }
        request_url = self.config.api_url
        if self.config.protocol == "anthropic_messages":
            system_text = "\n\n".join(
                self._content_text(message["content"])
                for message in normalized_messages
                if message["role"] == "system"
            ).strip()
            anthropic_messages = [
                {
                    "role": message["role"],
                    "content": self._anthropic_content(
                        message["content"]
                    ),
                }
                for message in normalized_messages
                if message["role"] != "system"
            ]
            payload: dict[str, Any] = {
                "model": self.config.model,
                "max_tokens": self.config.max_tokens,
                "temperature": self.config.temperature,
                "stream": stream,
                "messages": anthropic_messages,
            }
            if system_text:
                payload["system"] = system_text
            headers["anthropic-version"] = "2023-06-01"
            if self.config.api_key:
                if self.config.auth_mode == "api-key":
                    headers["x-api-key"] = self.config.api_key
                else:
                    headers["Authorization"] = (
                        f"Bearer {self.config.api_key}"
                    )
        elif self.config.protocol == "gemini_generate_content":
            system_text = "\n\n".join(
                self._content_text(message["content"])
                for message in normalized_messages
                if message["role"] == "system"
            ).strip()
            contents = [
                {
                    "role": (
                        "model"
                        if message["role"] == "assistant"
                        else "user"
                    ),
                    "parts": self._gemini_parts(message["content"]),
                }
                for message in normalized_messages
                if message["role"] != "system"
            ]
            payload = {
                "contents": contents,
                "generationConfig": {
                    "temperature": self.config.temperature,
                    "maxOutputTokens": self.config.max_tokens,
                },
            }
            if system_text:
                payload["systemInstruction"] = {
                    "parts": [{"text": system_text}]
                }
            request_url = request_url.replace(
                "{model}", quote(self.config.model, safe="")
            )
            if self.config.api_key:
                if self.config.auth_mode == "api-key":
                    headers["x-goog-api-key"] = self.config.api_key
                else:
                    headers["Authorization"] = (
                        f"Bearer {self.config.api_key}"
                    )
        else:
            payload = {
                "model": self.config.model,
                "messages": normalized_messages,
                "temperature": self.config.temperature,
                "max_tokens": self.config.max_tokens,
                "stream": stream,
            }
            if self.config.api_key:
                if self.config.auth_mode == "api-key":
                    headers["api-key"] = self.config.api_key
                else:
                    headers["Authorization"] = (
                        f"Bearer {self.config.api_key}"
                    )
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
            headers["X-Client-Request-Id"] = idempotency_key
        request = urllib.request.Request(
            request_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        return request

    @classmethod
    def _anthropic_content(cls, content: Any) -> str | list[dict[str, Any]]:
        """把内部 OpenAI 多模态结构转换为 Anthropic 内容块。"""
        if isinstance(content, str):
            return content
        blocks: list[dict[str, Any]] = []
        for part in content:
            if not isinstance(part, Mapping):
                continue
            if part.get("type") == "text":
                blocks.append(
                    {"type": "text", "text": str(part.get("text", ""))}
                )
            elif part.get("type") == "image_url":
                image = part.get("image_url")
                url = (
                    str(image.get("url", ""))
                    if isinstance(image, Mapping)
                    else ""
                )
                prefix, separator, payload = url.partition(",")
                media_type = prefix.removeprefix("data:").removesuffix(
                    ";base64"
                )
                if separator and payload:
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": payload,
                            },
                        }
                    )
        return blocks

    @classmethod
    def _gemini_parts(cls, content: Any) -> list[dict[str, Any]]:
        """把内部消息结构转换为 Gemini parts。"""
        if isinstance(content, str):
            return [{"text": content}]
        parts: list[dict[str, Any]] = []
        for part in content:
            if not isinstance(part, Mapping):
                continue
            if part.get("type") == "text":
                parts.append({"text": str(part.get("text", ""))})
            elif part.get("type") == "image_url":
                image = part.get("image_url")
                url = (
                    str(image.get("url", ""))
                    if isinstance(image, Mapping)
                    else ""
                )
                prefix, separator, payload = url.partition(",")
                mime_type = prefix.removeprefix("data:").removesuffix(
                    ";base64"
                )
                if separator and payload:
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": mime_type,
                                "data": payload,
                            }
                        }
                    )
        return parts

    def complete(self, messages: Sequence[Mapping[str, Any]]) -> str:
        """发送对话并用流式传输组装完整助手文本。"""
        return "".join(self.stream(messages)).strip()

    def _iter_sse_data(self, response) -> Iterator[str]:
        """按 SSE 事件帧合并多行 data 字段，并限制读取总量与截止时间。"""
        data_lines: list[str] = []
        total_bytes = 0
        for raw_line in response:
            if time.monotonic() > self._deadline:
                raise ModelAPIError(
                    "模型流式响应超过总截止时间，已停止处理。"
                )
            total_bytes += len(raw_line)
            if total_bytes > MAX_RESPONSE_BYTES:
                raise ModelAPIError("模型流式响应过大，已停止处理。")
            try:
                line = raw_line.decode("utf-8").rstrip("\r\n")
            except UnicodeDecodeError:
                raise ModelAPIError(
                    "模型流式响应不是有效的 UTF-8。"
                ) from None
            if not line:
                if data_lines:
                    payload = "\n".join(data_lines)
                    data_lines = []
                    if payload:
                        yield payload
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                value = line[5:]
                if value.startswith(" "):
                    value = value[1:]
                data_lines.append(value)
        if data_lines:
            payload = "\n".join(data_lines)
            if payload:
                yield payload

    def stream(self, messages: Sequence[Mapping[str, Any]]) -> Iterator[str]:
        """在首个片段到达前，对限流、临时服务故障和连接错误做有限重试。"""
        emitted_any = False
        idempotency_key = uuid.uuid4().hex
        self._deadline = time.monotonic() + self.config.total_timeout_seconds
        self.last_attempts = 0
        for attempt in range(self.config.max_retries + 1):
            if time.monotonic() >= self._deadline:
                raise ModelAPIError("模型调用超过总截止时间。", retryable=False)
            self.last_attempts = attempt + 1
            emitted_this_attempt = False
            try:
                for delta in self._stream_once(messages, idempotency_key):
                    emitted_this_attempt = True
                    emitted_any = True
                    yield delta
                return
            except ModelAPIError as exc:
                can_retry = (
                    exc.retryable
                    and not emitted_this_attempt
                    and not emitted_any
                    and attempt < self.config.max_retries
                )
                if not can_retry:
                    raise
                delay = exc.retry_after
                if delay is None:
                    delay = 0.5 * (2**attempt)
                delay = max(0.0, float(delay))
                remaining = self._deadline - time.monotonic()
                if delay > 10.0 or remaining <= 0 or delay >= remaining:
                    raise ModelAPIError(
                        f"模型服务暂时不可用，需要等待 {max(1, int(delay))} 秒；"
                        "本次调用已停止自动重试。",
                        status_code=exc.status_code,
                        retryable=False,
                    ) from None
                logger.warning(
                    "model_call status=retry next_attempt=%d delay_seconds=%.1f model=%s",
                    attempt + 2,
                    delay,
                    self._log_token(self.config.model),
                )
                time.sleep(delay)

    def _stream_once(
        self,
        messages: Sequence[Mapping[str, Any]],
        idempotency_key: str,
    ) -> Iterator[str]:
        """逐段返回助手文本；兼容服务器忽略流式参数而直接返回 JSON。"""
        request = self._build_request(
            messages,
            stream=True,
            idempotency_key=idempotency_key,
        )
        started = time.perf_counter()
        self.last_duration_ms = 0.0
        self.last_request_id = ""
        self.last_usage = {}
        self.last_usage_estimated = False
        status = "error"
        error_type = ""
        output_chars = 0
        estimated_completion_tokens = 0
        estimated_prompt_tokens = _estimate_message_tokens(messages)
        input_chars = sum(
            _content_chars(item.get("content")) for item in messages
        )

        try:
            with self._open(request) as response:
                headers = getattr(response, "headers", {})
                self.last_request_id = self._request_id(headers)
                content_type = (
                    headers.get_content_type()
                    if hasattr(headers, "get_content_type")
                    else "application/json"
                )
                if content_type == "text/event-stream":
                    for data_text in self._iter_sse_data(response):
                        data_text = data_text.strip()
                        if data_text == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_text)
                        except json.JSONDecodeError:
                            raise ModelAPIError("模型流式响应包含无效 JSON。") from None
                        if not isinstance(chunk, Mapping):
                            raise ModelAPIError("模型流式响应格式无效。")
                        self._capture_usage(chunk)
                        self._raise_payload_error(chunk)
                        text = self._stream_text(chunk)
                        if text:
                            output_chars += len(text)
                            estimated_completion_tokens += _estimate_text_tokens(
                                text
                            )
                            yield text
                else:
                    raw_body = response.read(MAX_RESPONSE_BYTES + 1)
                    if len(raw_body) > MAX_RESPONSE_BYTES:
                        raise ModelAPIError("模型响应过大，已停止处理。")
                    try:
                        data = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise ModelAPIError("模型服务返回的不是有效 JSON。") from None
                    if not isinstance(data, Mapping):
                        raise ModelAPIError("模型响应格式无效。")
                    self._capture_usage(data)
                    self._raise_payload_error(data)
                    text = self._response_text(data)
                    if text:
                        output_chars += len(text)
                        estimated_completion_tokens += _estimate_text_tokens(
                            text
                        )
                        yield text
            if output_chars == 0:
                raise ModelAPIError("模型服务返回了空回复。")
            status = "ok"
        except urllib.error.HTTPError as exc:
            detail = self._read_error_detail(exc)
            message = f"模型服务返回 HTTP {exc.code}"
            if detail:
                message += f"：{detail}"
            retryable = exc.code in {408, 425, 429} or exc.code >= 500
            retry_after = self._retry_after(getattr(exc, "headers", {}))
            error_type = "HTTPError"
            logger.warning(
                "model_call status=error error_type=%s model=%s",
                error_type,
                self._log_token(self.config.model),
            )
            raise ModelAPIError(
                message,
                status_code=exc.code,
                retryable=retryable,
                retry_after=retry_after,
            ) from None
        except ModelAPIError as exc:
            error_type = type(exc).__name__
            logger.warning(
                "model_call status=error error_type=%s model=%s",
                error_type,
                self._log_token(self.config.model),
            )
            raise
        except (TimeoutError, socket.timeout):
            error_type = "TimeoutError"
            logger.warning(
                "model_call status=timeout model=%s",
                self._log_token(self.config.model),
            )
            raise ModelAPIError(
                "模型服务响应超时，请稍后重试。", retryable=True
            ) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                logger.warning(
                    "model_call status=timeout model=%s",
                    self._log_token(self.config.model),
                )
                raise ModelAPIError(
                    "模型服务响应超时，请稍后重试。", retryable=True
                ) from None
            logger.warning(
                "model_call status=error error_type=URLError model=%s",
                self._log_token(self.config.model),
            )
            raise ModelAPIError(
                "无法连接模型服务，请检查网络地址与服务状态。",
                retryable=True,
            ) from None
        except OSError:
            logger.warning(
                "model_call status=error error_type=OSError model=%s",
                self._log_token(self.config.model),
            )
            raise ModelAPIError(
                "模型连接中断，请稍后重试。", retryable=True
            ) from None
        finally:
            self.last_duration_ms = (time.perf_counter() - started) * 1000
            if output_chars > 0:
                if "prompt_tokens" not in self.last_usage:
                    self.last_usage["prompt_tokens"] = estimated_prompt_tokens
                    self.last_usage_estimated = True
                if "completion_tokens" not in self.last_usage:
                    self.last_usage["completion_tokens"] = max(
                        1, estimated_completion_tokens
                    )
                    self.last_usage_estimated = True
                if "total_tokens" not in self.last_usage:
                    self.last_usage["total_tokens"] = (
                        self.last_usage.get("prompt_tokens", 0)
                        + self.last_usage.get("completion_tokens", 0)
                    )
            if status == "ok":
                logger.info(
                    "model_call status=ok model=%s attempt=%d duration_ms=%.1f "
                    "input_chars=%d output_chars=%d prompt_tokens=%s "
                    "completion_tokens=%s request_id=%s",
                    self._log_token(self.config.model),
                    self.last_attempts,
                    self.last_duration_ms,
                    input_chars,
                    output_chars,
                    self.last_usage.get("prompt_tokens", "unknown"),
                    self.last_usage.get("completion_tokens", "unknown"),
                    self.last_request_id or "unknown",
                )

    @staticmethod
    def _content_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, Mapping)
                and part.get("type") in {"text", "output_text"}
            )
        return ""

    def _capture_usage(self, data: Mapping[str, Any]) -> None:
        if self.config.protocol == "anthropic_messages":
            usage = data.get("usage")
            if not isinstance(usage, Mapping):
                message = data.get("message")
                if isinstance(message, Mapping):
                    usage = message.get("usage")
            if not isinstance(usage, Mapping):
                return
            input_tokens = usage.get("input_tokens")
            output_tokens = usage.get("output_tokens")
            if isinstance(input_tokens, int) and not isinstance(
                input_tokens, bool
            ) and input_tokens >= 0:
                self.last_usage["prompt_tokens"] = input_tokens
            if isinstance(output_tokens, int) and not isinstance(
                output_tokens, bool
            ) and output_tokens >= 0:
                self.last_usage["completion_tokens"] = output_tokens
            if self.last_usage:
                self.last_usage["total_tokens"] = (
                    self.last_usage.get("prompt_tokens", 0)
                    + self.last_usage.get("completion_tokens", 0)
                )
            return
        if self.config.protocol == "gemini_generate_content":
            usage = data.get("usageMetadata")
            if not isinstance(usage, Mapping):
                return
            mapping = {
                "promptTokenCount": "prompt_tokens",
                "candidatesTokenCount": "completion_tokens",
                "totalTokenCount": "total_tokens",
            }
            for source, target in mapping.items():
                value = usage.get(source)
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and value >= 0
                ):
                    self.last_usage[target] = value
            return
        usage = data.get("usage")
        if not isinstance(usage, Mapping):
            return
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                self.last_usage[key] = value

    def _stream_text(self, data: Mapping[str, Any]) -> str:
        """提取不同供应商流式事件中的增量文本。"""
        if self.config.protocol == "anthropic_messages":
            if data.get("type") != "content_block_delta":
                return ""
            delta = data.get("delta")
            if not isinstance(delta, Mapping):
                return ""
            if delta.get("type") != "text_delta":
                return ""
            return str(delta.get("text", ""))
        if self.config.protocol == "gemini_generate_content":
            return self._gemini_candidate_text(data)
        try:
            delta = data["choices"][0]["delta"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError):
            return ""
        return self._content_text(delta)

    def _response_text(self, data: Mapping[str, Any]) -> str:
        """提取非流式完整 JSON 响应中的助手文本。"""
        if self.config.protocol == "anthropic_messages":
            content = data.get("content")
            if not isinstance(content, list):
                raise ModelAPIError(
                    "模型响应缺少 Anthropic content 文本内容。"
                )
            return "".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, Mapping)
                and part.get("type") == "text"
            )
        if self.config.protocol == "gemini_generate_content":
            return self._gemini_candidate_text(data)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelAPIError(
                "模型响应缺少 choices[0].message.content。"
            ) from None
        return self._content_text(content)

    @classmethod
    def _gemini_candidate_text(cls, data: Mapping[str, Any]) -> str:
        try:
            parts = data["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            return ""
        if not isinstance(parts, list):
            return ""
        return "".join(
            str(part.get("text", ""))
            for part in parts
            if isinstance(part, Mapping)
        )

    @staticmethod
    def _raise_payload_error(data: Mapping[str, Any]) -> None:
        error = data.get("error")
        if not error:
            return
        detail = (
            str(error.get("message") or "")
            if isinstance(error, Mapping)
            else str(error)
        )
        raise ModelAPIError(
            "模型服务返回错误："
            + (" ".join(detail.split())[:300] or "未知错误")
        )

    @staticmethod
    def _request_id(headers: Any) -> str:
        for key in ("x-request-id", "request-id", "x-ms-request-id"):
            value = headers.get(key, "") if headers else ""
            if value:
                safe = "".join(
                    char for char in str(value) if char.isalnum() or char in "-_."
                )
                return safe[:100]
        return ""

    @staticmethod
    def _retry_after(headers: Any) -> float | None:
        value = headers.get("retry-after", "") if headers else ""
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            pass
        try:
            target = parsedate_to_datetime(str(value))
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _read_error_detail(exc: urllib.error.HTTPError) -> str:
        """提取简短的供应商错误说明，限制长度并折叠换行。"""
        try:
            body = exc.read(MAX_ERROR_BYTES).decode("utf-8", errors="replace")
        except OSError:
            return ""
        finally:
            exc.close()
        detail = ""
        try:
            parsed = json.loads(body)
            error = parsed.get("error", {}) if isinstance(parsed, Mapping) else {}
            if isinstance(error, Mapping):
                detail = str(error.get("message") or "")
            elif isinstance(error, str):
                detail = error
        except json.JSONDecodeError:
            detail = body
        return " ".join(detail.split())[:300]

    @staticmethod
    def _log_token(value: str) -> str:
        safe = "".join(
            char for char in str(value) if char.isalnum() or char in "-_.:/"
        )
        return safe[:100] or "unknown"


class ModelRouter:
    """按主模型和备用模型顺序执行，仅在尚未输出正文时降级。"""

    def __init__(
        self, config: ModelConfig, *, require_vision: bool = False
    ) -> None:
        self.config = config
        self.require_vision = require_vision
        self.primary_model = (
            config.vision_model or config.model
            if require_vision
            else config.model
        )
        self.model_used = self.primary_model
        self.fallback_used = False
        self.total_attempts = 0
        self.duration_ms = 0.0
        self.usage: dict[str, int] = {}

    def stream(self, messages: Sequence[Mapping[str, Any]]) -> Iterator[str]:
        started = time.perf_counter()
        models = (self.primary_model, *self.config.fallback_models)
        last_error: ModelAPIError | None = None
        for index, model_name in enumerate(dict.fromkeys(models)):
            client = ModelClient(replace(self.config, model=model_name))
            emitted = False
            try:
                for delta in client.stream(messages):
                    emitted = True
                    yield delta
            except ModelAPIError as exc:
                self.total_attempts += client.last_attempts
                self.usage = dict(client.last_usage)
                last_error = exc
                if emitted or index == len(models) - 1:
                    self.duration_ms = (time.perf_counter() - started) * 1000
                    raise
                logger.warning(
                    "model_route status=fallback from=%s to=%s",
                    self._token(model_name),
                    self._token(models[index + 1]),
                )
                continue
            else:
                self.total_attempts += client.last_attempts
                self.usage = dict(client.last_usage)
                self.model_used = model_name
                self.fallback_used = index > 0
                self.duration_ms = (time.perf_counter() - started) * 1000
                return
        if last_error is not None:
            raise last_error

    def complete(self, messages: Sequence[Mapping[str, Any]]) -> str:
        return "".join(self.stream(messages)).strip()

    @staticmethod
    def _token(value: str) -> str:
        safe = "".join(
            char for char in str(value) if char.isalnum() or char in "-_.:/"
        )
        return safe[:100] or "unknown"
