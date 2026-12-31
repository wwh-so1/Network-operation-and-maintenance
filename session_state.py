# -*- coding: utf-8 -*-
"""跨页面会话状态的集中清理规则。"""

from __future__ import annotations

import copy
import time
import uuid
from collections.abc import MutableMapping
from typing import Any

MAX_ASSISTANT_HISTORY = 20


def clear_assistant_composer_state(state: MutableMapping[str, Any]) -> None:
    """清除当前输入、待处理消息和失败重试状态。"""
    state["assistant_messages"] = []
    state["assistant_pending"] = ""
    state["assistant_pending_images"] = []
    state["assistant_pending_mode"] = "standard"
    state["assistant_error"] = ""


def assistant_conversation_title(
    messages: list[dict[str, Any]],
    *,
    limit: int = 28,
) -> str:
    """从首条用户消息生成稳定的中文历史标题。"""
    for message in messages:
        if str(message.get("role", "")) != "user":
            continue
        text = " ".join(str(message.get("content", "")).split())
        if text:
            return text if len(text) <= limit else text[: limit - 1] + "…"
        if message.get("attachments"):
            return "图片故障诊断"
    return "未命名诊断"


def archive_assistant_conversation(
    state: MutableMapping[str, Any],
    *,
    now: float | None = None,
    preserve_history: bool = True,
) -> bool:
    """将当前对话快照加入会话内历史，最多保留最近 20 个会话。"""
    messages = list(state.get("assistant_messages", []) or [])
    if not messages:
        return False
    history = (
        list(state.get("assistant_history", []) or [])
        if preserve_history
        else []
    )
    entry = {
        "id": uuid.uuid4().hex,
        "title": assistant_conversation_title(messages),
        "messages": copy.deepcopy(messages),
        "saved_at": time.time() if now is None else float(now),
    }
    state["assistant_history"] = [entry, *history][
        :MAX_ASSISTANT_HISTORY
    ]
    return True


def restore_assistant_conversation(
    state: MutableMapping[str, Any],
    history_id: str,
    *,
    now: float | None = None,
) -> bool:
    """恢复指定历史会话；若非空当前对话存在，则先归档再交换。"""
    history = list(state.get("assistant_history", []) or [])
    selected = next(
        (
            item
            for item in history
            if str(item.get("id", "")) == str(history_id)
        ),
        None,
    )
    if selected is None:
        return False
    if state.get("assistant_messages"):
        archive_assistant_conversation(state, now=now)
        history = list(state.get("assistant_history", []) or [])
    remaining = [
        item
        for item in history
        if str(item.get("id", "")) != str(history_id)
    ]
    clear_assistant_composer_state(state)
    state["assistant_messages"] = copy.deepcopy(
        list(selected.get("messages", []))
    )
    state["assistant_history"] = remaining
    return True


def delete_assistant_history_entry(
    state: MutableMapping[str, Any],
    history_id: str,
) -> bool:
    """删除指定会话历史记录；记录不存在时返回 False。"""
    history = list(state.get("assistant_history", []) or [])
    remaining = [
        item
        for item in history
        if str(item.get("id", "")) != str(history_id)
    ]
    if len(remaining) == len(history):
        return False
    state["assistant_history"] = remaining
    return True


def clear_assistant_history(state: MutableMapping[str, Any]) -> int:
    """清空全部会话历史并返回删除数量。"""
    removed = len(list(state.get("assistant_history", []) or []))
    state["assistant_history"] = []
    return removed


def clear_assistant_conversation(
    state: MutableMapping[str, Any],
    *,
    preserve_history: bool = False,
) -> None:
    """清除只属于当前模型服务的对话与失败重试状态。"""
    clear_assistant_composer_state(state)
    if not preserve_history:
        state["assistant_history"] = []


def clear_knowledge_dependent_state(state: MutableMapping[str, Any]) -> None:
    """知识库切换后清除可能引用旧案例的诊断结果与模型上下文。"""
    defaults = {
        "diagnosis_results": None,
        "diagnosis_query": "",
        "diagnosis_ai_signature": "",
        "diagnosis_ai_result": None,
        "diagnosis_ai_error": "",
        "run_requested": False,
        "console_sync_done": False,
        "browse_page": 1,
        "browse_filter_signature": None,
        "wizard_key": "",
        "wizard_path": [],
        "wizard_log": [],
    }
    state.update(defaults)
    clear_assistant_conversation(state)
