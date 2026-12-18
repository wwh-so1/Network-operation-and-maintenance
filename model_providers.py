# -*- coding: utf-8 -*-
"""常用模型服务商预设与协议定义。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    protocol: str
    api_url: str
    models: tuple[str, ...]
    vision_models: tuple[str, ...] = ()
    auth_mode: str = "bearer"
    description: str = ""


PROVIDERS: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        "openai-compatible",
        "自定义 OpenAI 兼容接口",
        "openai_chat",
        "",
        (),
        description="适用于任何兼容 /chat/completions 的网关或私有模型服务。",
    ),
    ProviderPreset(
        "openai",
        "OpenAI",
        "openai_chat",
        "https://api.openai.com/v1/chat/completions",
        ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini"),
        ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini"),
        description="OpenAI 官方 Chat Completions 接口。",
    ),
    ProviderPreset(
        "deepseek",
        "DeepSeek",
        "openai_chat",
        "https://api.deepseek.com/chat/completions",
        ("deepseek-chat", "deepseek-reasoner"),
        description="DeepSeek 官方接口。",
    ),
    ProviderPreset(
        "qwen",
        "阿里云通义千问",
        "openai_chat",
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        ("qwen-plus", "qwen-max", "qwen-turbo"),
        ("qwen-vl-max", "qwen-vl-plus"),
        description="DashScope 兼容模式接口。",
    ),
    ProviderPreset(
        "zhipu",
        "智谱 GLM",
        "openai_chat",
        "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        ("glm-4-plus", "glm-4-air", "glm-4-flash"),
        ("glm-4v-plus",),
        description="智谱开放平台兼容接口。",
    ),
    ProviderPreset(
        "moonshot",
        "Moonshot Kimi",
        "openai_chat",
        "https://api.moonshot.cn/v1/chat/completions",
        ("moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"),
        description="Moonshot 开放平台接口。",
    ),
    ProviderPreset(
        "siliconflow",
        "硅基流动 SiliconFlow",
        "openai_chat",
        "https://api.siliconflow.cn/v1/chat/completions",
        (
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen2.5-72B-Instruct",
        ),
        ("Qwen/Qwen2.5-VL-72B-Instruct",),
        description="硅基流动模型市场接口。",
    ),
    ProviderPreset(
        "anthropic",
        "Anthropic Claude",
        "anthropic_messages",
        "https://api.anthropic.com/v1/messages",
        ("claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"),
        ("claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"),
        "api-key",
        "Anthropic 原生 Messages 接口。",
    ),
    ProviderPreset(
        "google",
        "Google Gemini",
        "gemini_generate_content",
        (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "{model}:streamGenerateContent?alt=sse"
        ),
        ("gemini-2.5-flash", "gemini-2.5-pro"),
        ("gemini-2.5-flash", "gemini-2.5-pro"),
        "api-key",
        "Gemini 原生流式生成接口。",
    ),
    ProviderPreset(
        "ollama",
        "Ollama 本机模型",
        "openai_chat",
        "http://127.0.0.1:11434/v1/chat/completions",
        ("qwen2.5:7b", "llama3.2:3b"),
        ("llava:7b",),
        description="本机 Ollama 的 OpenAI 兼容接口，无需 API 密钥。",
    ),
)
PROVIDER_MAP = {item.id: item for item in PROVIDERS}


def provider_preset(provider_id: str) -> ProviderPreset:
    """返回已知服务商；未知值回退到自定义兼容接口。"""
    return PROVIDER_MAP.get(
        str(provider_id).strip().lower(),
        PROVIDER_MAP["openai-compatible"],
    )
