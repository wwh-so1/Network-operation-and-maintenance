# -*- coding: utf-8 -*-
"""可选 OpenAI 兼容 Embeddings 客户端与配置。"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from model_network_policy import (
    normalize_allowed_cidrs,
    normalize_allowed_hosts,
    validate_model_egress,
)


class EmbeddingError(RuntimeError):
    pass


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拒绝重定向，避免 Bearer 密钥被转发到其他来源。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class EmbeddingConfig:
    api_url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    weight: float = 0.3
    timeout_seconds: float = 30.0
    allowed_hosts: tuple[str, ...] = ()
    allowed_cidrs: tuple[str, ...] = ()
    block_private_addresses: bool = False

    @property
    def is_ready(self) -> bool:
        return bool(self.api_url and self.model)


def load_embedding_config(environ: Mapping[str, str] | None = None) -> EmbeddingConfig:
    env = os.environ if environ is None else environ
    url = str(env.get("LLM_EMBEDDING_URL", "")).strip()
    model = str(env.get("LLM_EMBEDDING_MODEL", "")).strip()
    key = str(env.get("LLM_EMBEDDING_API_KEY", "") or env.get("LLM_API_KEY", "")).strip()
    try:
        allowed_hosts = normalize_allowed_hosts(
            env.get("LLM_ALLOWED_HOSTS", "")
        )
        allowed_cidrs = normalize_allowed_cidrs(
            env.get("LLM_ALLOWED_CIDRS", "")
        )
    except ValueError as exc:
        raise ValueError(f"模型出口策略配置无效：{exc}") from None
    block_private_raw = str(
        env.get("LLM_BLOCK_PRIVATE_ADDRESSES", "")
    ).strip().lower()
    if block_private_raw in {"", "0", "false", "no", "off"}:
        block_private = False
    elif block_private_raw in {"1", "true", "yes", "on"}:
        block_private = True
    else:
        raise ValueError("LLM_BLOCK_PRIVATE_ADDRESSES 必须是布尔值")
    try:
        weight = float(env.get("LLM_EMBEDDING_WEIGHT", "0.3"))
        timeout = float(env.get("LLM_EMBEDDING_TIMEOUT_SECONDS", "30"))
    except ValueError as exc:
        raise ValueError("Embeddings 权重和超时必须是数字") from exc
    if not 0.05 <= weight <= 0.8:
        raise ValueError("LLM_EMBEDDING_WEIGHT 必须在 0.05 到 0.8 之间")
    if not 3 <= timeout <= 120:
        raise ValueError("LLM_EMBEDDING_TIMEOUT_SECONDS 必须在 3 到 120 之间")
    if url:
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise ValueError("LLM_EMBEDDING_URL 不是有效地址") from exc
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("LLM_EMBEDDING_URL 必须是 HTTP 或 HTTPS 地址")
        allow_insecure = str(
            env.get("LLM_ALLOW_INSECURE_HTTP", "")
        ).strip().lower() in {"1", "true", "yes", "on"}
        if parsed.scheme == "http" and not loopback and not allow_insecure:
            raise ValueError("远程 Embeddings 地址必须使用 HTTPS")
    return EmbeddingConfig(
        url,
        model,
        key,
        weight,
        timeout,
        allowed_hosts,
        allowed_cidrs,
        block_private,
    )


class EmbeddingClient:
    def __init__(self, config: EmbeddingConfig) -> None:
        if not config.is_ready:
            raise EmbeddingError("Embeddings 配置不完整")
        self.config = config
        self._opener = urllib.request.build_opener(_NoRedirectHandler())

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            validate_model_egress(
                self.config.api_url,
                allowed_hosts=self.config.allowed_hosts,
                allowed_cidrs=self.config.allowed_cidrs,
                block_private_addresses=self.config.block_private_addresses,
            )
        except ValueError as exc:
            raise EmbeddingError(str(exc)) from None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        request = urllib.request.Request(
            self.config.api_url,
            data=json.dumps({"model": self.config.model, "input": list(texts)}, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.config.timeout_seconds) as response:
                body = response.read(5_000_000)
            data = json.loads(body.decode("utf-8"))
            rows = sorted(data["data"], key=lambda item: item["index"])
            vectors = [[float(value) for value in item["embedding"]] for item in rows]
        except urllib.error.HTTPError as exc:
            status_code = exc.code
            exc.close()
            raise EmbeddingError(
                f"Embeddings 服务返回 HTTP {status_code}"
            ) from None
        except (OSError, urllib.error.URLError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise EmbeddingError(f"Embeddings 服务调用失败：{exc}") from None
        if len(vectors) != len(texts) or any(not vector for vector in vectors):
            raise EmbeddingError("Embeddings 服务返回的向量数量或内容无效")
        return vectors


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0
