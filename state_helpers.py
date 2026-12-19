# -*- coding: utf-8 -*-
"""状态数据库非关键写入的安全封装。"""

from __future__ import annotations

import logging
from typing import Any

from usage_store import UsageStoreError

logger = logging.getLogger("state_helpers")
logger.setLevel(logging.INFO)

METRICS_WRITE_WARNING = "模型调用已经完成，但本次用量记录写入失败；回答不受影响。"


def finish_model_call_safely(
    store: Any,
    event_id: int | None,
    *,
    model: str,
    duration_ms: float,
    attempts: int,
    success: bool,
    usage: dict[str, int] | None,
) -> str:
    """完成模型调用记账；失败时只记录异常类型，不破坏主流程。"""
    if store is None:
        logger.warning(
            "model_metrics_write_failed error_type=StateStoreUnavailable"
        )
        return METRICS_WRITE_WARNING
    try:
        store.finish_model_call(
            event_id,
            model=model,
            duration_ms=duration_ms,
            attempts=attempts,
            success=success,
            usage=usage,
        )
    except UsageStoreError as exc:
        logger.warning(
            "model_metrics_write_failed error_type=%s",
            type(exc).__name__,
        )
        return METRICS_WRITE_WARNING
    return ""


def record_audit_safely(
    store: Any,
    principal: str,
    action: str,
    details: dict[str, object] | None = None,
) -> bool:
    """记录管理审计；失败时保持已完成的业务操作可用。"""
    try:
        store.record_audit(principal, action, details)
    except UsageStoreError as exc:
        logger.warning(
            "audit_write_failed action=%s error_type=%s",
            str(action)[:100],
            type(exc).__name__,
        )
        return False
    return True
