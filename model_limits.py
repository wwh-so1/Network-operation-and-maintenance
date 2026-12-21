# -*- coding: utf-8 -*-
"""模型上下文、消息内容和多模态数据的共享限制。"""

from __future__ import annotations

from collections.abc import Mapping

MAX_HISTORY_MESSAGES = 8
MAX_HISTORY_CHARS = 6_000
MAX_CASE_CHARS = 2_400
MAX_MULTIMODAL_IMAGES = 3
MAX_IMAGE_DATA_URL_CHARS = 6_000_000
IMAGE_DATA_URL_PREFIXES = (
    "data:image/png;base64,",
    "data:image/jpeg;base64,",
    "data:image/webp;base64,",
)


def image_data_url_valid(value: object) -> bool:
    """仅接受受支持图片类型的有界 Base64 Data URL。"""
    url = str(value)
    if len(url) > MAX_IMAGE_DATA_URL_CHARS:
        return False
    prefix = next(
        (item for item in IMAGE_DATA_URL_PREFIXES if url.startswith(item)),
        "",
    )
    if not prefix:
        return False
    payload = url[len(prefix) :]
    return bool(payload) and all(
        char.isalnum() or char in "+/=" for char in payload
    )


def content_chars(content: object) -> int:
    """统计文本或多模态消息中的可见文本字符数。"""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(
            len(str(part.get("text", "")))
            for part in content
            if isinstance(part, Mapping) and part.get("type") == "text"
        )
    return 0
