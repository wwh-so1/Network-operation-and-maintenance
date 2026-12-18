# -*- coding: utf-8 -*-
"""跨页面会话状态的集中清理规则。"""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any


def clear_assistant_conversation(state: MutableMapping[str, Any]) -> None:
    """清除只属于当前模型服务的对话与失败重试状态。"""
    state["assistant_messages"] = []
    state["assistant_pending"] = ""
    state["assistant_pending_images"] = []
    state["assistant_pending_mode"] = "standard"
    state["assistant_error"] = ""


def clear_knowledge_dependent_state(state: MutableMapping[str, Any]) -> None:
    """知识库切换后清除可能引用旧案例的诊断结果与模型上下文。"""
    defaults = {
        "diagnosis_results": None,
        "diagnosis_query": "",
        "diagnosis_ai_signature": "",
        "diagnosis_ai_result": None,
        "diagnosis_ai_error": "",
        "run_requested": False,
        "console_results": None,
        "console_query_text": "",
        "console_run_requested": False,
        "console_sync_done": False,
        "browse_page": 1,
        "browse_filter_signature": None,
        "wizard_key": "",
        "wizard_path": [],
        "wizard_log": [],
    }
    state.update(defaults)
    clear_assistant_conversation(state)
