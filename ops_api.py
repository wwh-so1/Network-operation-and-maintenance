# -*- coding: utf-8 -*-
"""与 Streamlit 界面解耦的只读诊断 HTTP 服务。"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.responses import StreamingResponse
from starlette.routing import Route

from diagnosis import DiagnosisEngine
from device_evidence import DeviceEvidenceError, sanitize_api_evidence
from hybrid_retrieval import HybridRetriever
from knowledge_base import KnowledgeBase
from model_api import ModelAPIError, ModelConfig, ModelRouter, build_assistant_messages, load_model_config, validate_case_citations
from statistics_standards import OPERATIONS_METRICS_WINDOW_DAYS
from usage_store import ApiReservation, UsageStore, UsageStoreError

logger = logging.getLogger("ops_api")
logger.setLevel(logging.INFO)


def _request_log_id(request: Request) -> str:
    """为独立 API 请求生成安全的关联编号，不记录请求正文或认证信息。"""
    existing = getattr(request.state, "ops_request_id", "")
    if existing:
        return str(existing)
    supplied = (
        request.headers.get("x-request-id", "")
        or request.headers.get("x-client-request-id", "")
    )
    safe = "".join(
        char for char in supplied if char.isalnum() or char in "-_."
    )[:64]
    request_id = safe or uuid.uuid4().hex[:16]
    request.state.ops_request_id = request_id
    return request_id


def serialise_hit(hit, category_name: str) -> dict[str, Any]:
    return {
        "case": {
            "id": hit.case["id"],
            "title": hit.case["title"],
            "category": category_name,
            "severity": hit.case["severity"],
            "phenomenon": hit.case["phenomenon"],
            "causes": hit.case["causes"],
            "troubleshooting": hit.case["troubleshooting"],
            "solutions": hit.case["solutions"],
            "commands": hit.case["commands"],
        },
        "score": round(hit.score, 6),
        "tfidf_score": round(hit.tfidf_score, 6),
        "fuzzy_score": round(hit.fuzzy_score, 6),
        "keyword_score": round(hit.keyword_score, 6),
        "matched_terms": hit.matched_terms,
    }


def authenticate(request: Request, store: UsageStore) -> dict[str, object] | None:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        return None
    supplied = header[7:].strip()
    if not supplied:
        return None
    return store.authenticate_api_client(supplied)


def create_app(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    *,
    api_key: str,
    api_keys: dict[str, str] | None = None,
    retriever: HybridRetriever | None = None,
    model_config: ModelConfig | None = None,
    usage_store: UsageStore | None = None,
    router_factory=ModelRouter,
    default_requests_per_minute: int = 60,
    default_requests_per_hour: int = 1_000,
    default_max_concurrency: int = 2,
) -> Starlette:
    store = usage_store or UsageStore()
    configured_secrets = {
        str(secret).strip() for secret in (api_keys or {}).values() if str(secret).strip()
    }
    for client_name, secret in (api_keys or {}).items():
        if str(secret).strip():
            store.register_api_client(
                str(client_name),
                str(secret),
                requests_per_minute=default_requests_per_minute,
                requests_per_hour=default_requests_per_hour,
                max_concurrency=default_max_concurrency,
            )
    if api_key and api_key not in configured_secrets:
        store.register_api_client(
            "legacy-api-key",
            api_key,
            display_name="兼容单密钥调用方",
            requests_per_minute=default_requests_per_minute,
            requests_per_hour=default_requests_per_hour,
            max_concurrency=default_max_concurrency,
        )

    def rate_headers(
        reservation: ApiReservation,
        request_id: str = "",
    ) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit-Minute": str(reservation.minute_limit),
            "X-RateLimit-Remaining-Minute": str(reservation.minute_remaining),
            "X-RateLimit-Limit-Hour": str(reservation.hour_limit),
            "X-RateLimit-Remaining-Hour": str(reservation.hour_remaining),
            "X-RateLimit-Limit-Concurrency": str(reservation.concurrency_limit),
            "X-RateLimit-Remaining-Concurrency": str(
                reservation.concurrency_remaining
            ),
        }
        if request_id:
            headers["X-Request-Id"] = request_id
        return headers

    def limited_response(reservation: ApiReservation) -> JSONResponse:
        headers = rate_headers(reservation)
        if reservation.retry_after > 0:
            headers["Retry-After"] = str(reservation.retry_after)
        status_code = 403 if reservation.reason == "client_disabled" else 429
        return JSONResponse(
            {
                "error": "client_disabled"
                if status_code == 403
                else "rate_limited",
                "reason": reservation.reason,
                "retry_after": reservation.retry_after,
            },
            status_code=status_code,
            headers=headers,
        )

    def begin_request(
        request: Request, endpoint: str, *, lease_seconds: int = 180
    ) -> tuple[dict[str, object] | None, ApiReservation | None, JSONResponse | None]:
        try:
            client = authenticate(request, store)
        except UsageStoreError:
            return None, None, JSONResponse(
                {"error": "access_store_unavailable"}, status_code=503
            )
        if client is None:
            return None, None, JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            reservation = store.reserve_api_request(
                str(client["client_id"]),
                endpoint,
                lease_seconds=lease_seconds,
            )
        except UsageStoreError:
            return None, None, JSONResponse(
                {"error": "access_store_unavailable"}, status_code=503
            )
        if not reservation.allowed:
            return client, reservation, limited_response(reservation)
        return client, reservation, None

    def finish_request(event_id: int | None, *, success: bool) -> None:
        try:
            store.finish_api_request(event_id, success=success)
        except UsageStoreError:
            # 进程崩溃或状态库短暂不可用时，并发租约会在固定时限后自动释放。
            pass

    def record_performance(
        request_id: str,
        component: str,
        operation: str,
        duration_ms: float,
        *,
        success: bool,
        client_id: str = "",
    ) -> None:
        try:
            store.record_performance(
                request_id,
                component,
                operation,
                duration_ms,
                success=success,
                client_id=client_id,
            )
        except UsageStoreError:
            pass

    async def retrieve(
        query: str,
        **kwargs,
    ) -> tuple[list, str]:
        """执行一次检索并返回该请求专属的语义降级状态。"""
        if retriever is None:
            return (
                await run_in_threadpool(
                    engine.diagnose,
                    query,
                    **kwargs,
                ),
                "",
            )
        return await run_in_threadpool(
            retriever.search_with_status,
            query,
            **kwargs,
        )

    async def read_json_object(
        request: Request, max_bytes: int
    ) -> tuple[dict[str, Any] | None, JSONResponse | None]:
        """按实际读取字节限长，兼容未提供 Content-Length 的分块请求。"""
        try:
            declared = int(request.headers.get("content-length", "0"))
        except ValueError:
            declared = 0
        if declared > max_bytes:
            return None, JSONResponse({"error": "request_too_large"}, status_code=413)
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_bytes:
                return None, JSONResponse(
                    {"error": "request_too_large"}, status_code=413
                )
            if chunk:
                chunks.append(chunk)
        try:
            body = json.loads(b"".join(chunks).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, JSONResponse({"error": "invalid_json"}, status_code=400)
        if not isinstance(body, dict):
            return None, JSONResponse(
                {"error": "body_must_be_object"}, status_code=400
            )
        return body, None

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "network-ops-diagnosis"})

    async def stats(request: Request) -> JSONResponse:
        client, reservation, error = begin_request(
            request, "knowledge.stats", lease_seconds=30
        )
        if error is not None:
            return error
        assert client is not None and reservation is not None
        try:
            return JSONResponse(
                {
                    "cases": kb.case_count,
                    "categories": kb.category_count,
                    "engine": engine.engine_info(),
                    "semantic_retrieval": retriever is not None,
                    "client": {
                        "id": client["client_id"],
                        "requests_per_minute": reservation.minute_limit,
                        "requests_per_hour": reservation.hour_limit,
                        "max_concurrency": reservation.concurrency_limit,
                    },
                },
                headers=rate_headers(reservation),
            )
        finally:
            finish_request(reservation.event_id, success=True)

    async def diagnose(request: Request) -> JSONResponse:
        request_id = _request_log_id(request)
        body, error = await read_json_object(request, 16_384)
        if error is not None:
            return error
        assert body is not None
        query = str(body.get("query", "")).strip()
        if not query or len(query) > 2_000:
            return JSONResponse({"error": "query_length_invalid"}, status_code=422)
        try:
            top_k = max(1, min(int(body.get("top_k", 5)), 10))
            min_score = max(0.0, min(float(body.get("min_score", 0.12)), 1.0))
            use_fuzzy = bool(body.get("use_fuzzy", True))
        except (TypeError, ValueError):
            return JSONResponse({"error": "parameter_invalid"}, status_code=422)
        client, reservation, error = begin_request(
            request, "diagnose", lease_seconds=60
        )
        if error is not None:
            return error
        assert reservation is not None
        success = False
        started = time.perf_counter()
        try:
            retrieval_started = time.perf_counter()
            hits, retrieval_error = await retrieve(
                query,
                top_k=top_k,
                min_score=min_score,
                use_fuzzy=use_fuzzy,
            )
            record_performance(
                request_id,
                "api",
                "diagnose.retrieve",
                (time.perf_counter() - retrieval_started) * 1000,
                success=True,
                client_id=str(client["client_id"]),
            )
            success = True
            return JSONResponse(
                {
                    "query": query,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                    "retrieval": {
                        "semantic_enabled": retriever is not None,
                        "fallback": bool(retrieval_error),
                    },
                    "results": [
                        serialise_hit(hit, kb.category_name(hit.case["category"]))
                        for hit in hits
                    ],
                },
                headers=rate_headers(reservation, request_id),
            )
        finally:
            finish_request(reservation.event_id, success=success)

    async def operations_metrics(request: Request) -> JSONResponse:
        _, reservation, error = begin_request(
            request,
            "operations.metrics",
            lease_seconds=30,
        )
        if error is not None:
            return error
        assert reservation is not None
        success = False
        try:
            try:
                payload = {
                    "window_days": OPERATIONS_METRICS_WINDOW_DAYS,
                    "model_metrics": store.model_call_metrics(
                        OPERATIONS_METRICS_WINDOW_DAYS
                    ),
                    "performance": store.performance_summary(
                        OPERATIONS_METRICS_WINDOW_DAYS
                    ),
                    "state": store.state_stats(),
                    "verification": store.verification_summary(
                        days=OPERATIONS_METRICS_WINDOW_DAYS
                    ),
                }
            except UsageStoreError:
                return JSONResponse(
                    {"error": "usage_store_unavailable"},
                    status_code=503,
                    headers=rate_headers(reservation),
                )
            success = True
            return JSONResponse(
                payload,
                headers=rate_headers(reservation),
            )
        finally:
            finish_request(reservation.event_id, success=success)

    async def operations_trace(request: Request) -> JSONResponse:
        client, reservation, error = begin_request(
            request,
            "operations.trace",
            lease_seconds=30,
        )
        if error is not None:
            return error
        assert reservation is not None
        success = False
        try:
            request_id = str(
                request.path_params.get("request_id", "")
            )
            try:
                events = store.performance_trace(
                    request_id,
                    client_id=str(client["client_id"]),
                )
            except UsageStoreError:
                return JSONResponse(
                    {"error": "usage_store_unavailable"},
                    status_code=503,
                    headers=rate_headers(reservation),
                )
            if not events:
                return JSONResponse(
                    {"error": "trace_not_found"},
                    status_code=404,
                    headers=rate_headers(reservation),
                )
            success = True
            return JSONResponse(
                {
                    "request_id": request_id,
                    "events": events,
                },
                headers=rate_headers(reservation),
            )
        finally:
            finish_request(reservation.event_id, success=success)

    async def assistant(request: Request) -> JSONResponse:
        if model_config is None or not model_config.is_ready:
            return JSONResponse({"error": "model_unavailable"}, status_code=503)
        request_id = _request_log_id(request)
        body, error = await read_json_object(request, 40_000)
        if error is not None:
            return error
        assert body is not None
        query = str(body.get("query", "")).strip()
        if not query or len(query) > 2_000:
            return JSONResponse({"error": "query_length_invalid"}, status_code=422)
        history = body.get("history", [])
        if not isinstance(history, list) or len(history) > 8:
            return JSONResponse({"error": "history_invalid"}, status_code=422)
        clean_history = []
        for item in history:
            if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                return JSONResponse({"error": "history_invalid"}, status_code=422)
            content = str(item.get("content", "")).strip()
            if not content or len(content) > 4_000:
                return JSONResponse({"error": "history_invalid"}, status_code=422)
            clean_history.append({"role": item["role"], "content": content})
        try:
            evidence_context = sanitize_api_evidence(
                str(body.get("evidence", "") or "")
            )
        except DeviceEvidenceError as exc:
            return JSONResponse(
                {"error": "evidence_invalid", "detail": str(exc)},
                status_code=422,
            )
        client, api_reservation, error = begin_request(
            request,
            "assistant.query",
            lease_seconds=int(model_config.total_timeout_seconds) + 15,
        )
        if error is not None:
            return error
        assert client is not None and api_reservation is not None
        success = False
        principal = "api:" + str(client["client_id"])
        try:
            retrieval_started = time.perf_counter()
            hits, _ = await retrieve(query, top_k=3)
            record_performance(
                request_id,
                "api",
                "assistant.retrieve",
                (time.perf_counter() - retrieval_started) * 1000,
                success=True,
                client_id=str(client["client_id"]),
            )
            try:
                model_reservation = store.reserve_model_call(
                    principal,
                    model_config.max_requests_per_hour,
                    "chat",
                    daily_token_limit=model_config.daily_token_limit,
                )
            except UsageStoreError:
                return JSONResponse(
                    {"error": "usage_store_unavailable"}, status_code=503
                )
            if not model_reservation.allowed:
                headers = rate_headers(api_reservation, request_id)
                headers["Retry-After"] = str(model_reservation.retry_after)
                return JSONResponse(
                    {
                        "error": "rate_limited",
                        "reason": model_reservation.reason,
                        "retry_after": model_reservation.retry_after,
                    },
                    status_code=429,
                    headers=headers,
                )
            router = None
            try:
                router = router_factory(model_config)
                messages = build_assistant_messages(
                    query,
                    hits,
                    clean_history,
                    max_input_chars=model_config.max_input_chars,
                    evidence_context=evidence_context,
                )
                answer = await run_in_threadpool(router.complete, messages)
                record_performance(
                    request_id,
                    "model",
                    "assistant.complete",
                    router.duration_ms,
                    success=True,
                    client_id=str(client["client_id"]),
                )
            except (ModelAPIError, ValueError):
                if router is not None:
                    record_performance(
                        request_id,
                        "model",
                        "assistant.complete",
                        router.duration_ms,
                        success=False,
                        client_id=str(client["client_id"]),
                    )
                try:
                    store.finish_model_call(
                        model_reservation.event_id,
                        model=router.model_used if router else "",
                        duration_ms=router.duration_ms if router else 0,
                        attempts=max(1, router.total_attempts) if router else 1,
                        success=False,
                        usage=router.usage if router else None,
                    )
                except UsageStoreError:
                    pass
                return JSONResponse(
                    {"error": "model_call_failed"},
                    status_code=502,
                    headers=rate_headers(api_reservation, request_id),
                )
            except Exception as exc:
                if router is not None:
                    record_performance(
                        request_id,
                        "model",
                        "assistant.complete",
                        router.duration_ms,
                        success=False,
                        client_id=str(client["client_id"]),
                    )
                logger.error(
                    "ops_api_model_call_failed request_id=%s stage=complete "
                    "error_type=%s",
                    request_id,
                    type(exc).__name__,
                )
                try:
                    store.finish_model_call(
                        model_reservation.event_id,
                        model=router.model_used if router else "",
                        duration_ms=router.duration_ms if router else 0,
                        attempts=max(1, router.total_attempts) if router else 1,
                        success=False,
                        usage=router.usage if router else None,
                    )
                except UsageStoreError:
                    pass
                return JSONResponse(
                    {"error": "assistant_request_failed"},
                    status_code=500,
                    headers=rate_headers(api_reservation, request_id),
                )
            try:
                store.finish_model_call(
                    model_reservation.event_id,
                    model=router.model_used,
                    duration_ms=router.duration_ms,
                    attempts=router.total_attempts,
                    success=True,
                    usage=router.usage,
                )
            except UsageStoreError:
                return JSONResponse(
                    {"error": "usage_store_unavailable"},
                    status_code=503,
                    headers=rate_headers(api_reservation, request_id),
                )
            success = True
            references = [hit.case["id"] for hit in hits]
            return JSONResponse(
                {
                    "answer": answer,
                    "model": router.model_used,
                    "fallback_used": router.fallback_used,
                    "references": references,
                    "citation_check": validate_case_citations(answer, references),
                    "duration_ms": round(router.duration_ms, 1),
                    "attempts": router.total_attempts,
                },
                headers=rate_headers(api_reservation, request_id),
            )
        finally:
            finish_request(api_reservation.event_id, success=success)

    async def assistant_stream(request: Request):
        if model_config is None or not model_config.is_ready:
            return JSONResponse({"error": "model_unavailable"}, status_code=503)
        request_id = _request_log_id(request)
        body, error = await read_json_object(request, 40_000)
        if error is not None:
            return error
        assert body is not None
        query = str(body.get("query", "")).strip()
        if not query or len(query) > 2_000:
            return JSONResponse({"error": "query_length_invalid"}, status_code=422)
        history = body.get("history", [])
        if not isinstance(history, list) or len(history) > 8:
            return JSONResponse({"error": "history_invalid"}, status_code=422)
        clean_history = []
        for item in history:
            if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                return JSONResponse({"error": "history_invalid"}, status_code=422)
            content = str(item.get("content", "")).strip()
            if not content or len(content) > 4_000:
                return JSONResponse({"error": "history_invalid"}, status_code=422)
            clean_history.append({"role": item["role"], "content": content})
        try:
            evidence_context = sanitize_api_evidence(
                str(body.get("evidence", "") or "")
            )
        except DeviceEvidenceError as exc:
            return JSONResponse(
                {"error": "evidence_invalid", "detail": str(exc)},
                status_code=422,
            )
        client, api_reservation, error = begin_request(
            request,
            "assistant.stream",
            lease_seconds=int(model_config.total_timeout_seconds) + 15,
        )
        if error is not None:
            return error
        assert client is not None and api_reservation is not None
        principal = "api:" + str(client["client_id"])
        try:
            model_reservation = store.reserve_model_call(
                principal,
                model_config.max_requests_per_hour,
                "chat",
                daily_token_limit=model_config.daily_token_limit,
            )
        except UsageStoreError:
            finish_request(api_reservation.event_id, success=False)
            return JSONResponse({"error": "usage_store_unavailable"}, status_code=503)
        if not model_reservation.allowed:
            finish_request(api_reservation.event_id, success=False)
            headers = rate_headers(api_reservation, request_id)
            headers["Retry-After"] = str(model_reservation.retry_after)
            return JSONResponse(
                {
                    "error": "rate_limited",
                    "reason": model_reservation.reason,
                    "retry_after": model_reservation.retry_after,
                },
                status_code=429,
                headers=headers,
            )
        router = None
        try:
            retrieval_started = time.perf_counter()
            hits, _ = await retrieve(query, top_k=3)
            record_performance(
                request_id,
                "api",
                "assistant.stream.retrieve",
                (time.perf_counter() - retrieval_started) * 1000,
                success=True,
                client_id=str(client["client_id"]),
            )
            router = router_factory(model_config)
            messages = build_assistant_messages(
                query,
                hits,
                clean_history,
                max_input_chars=model_config.max_input_chars,
                evidence_context=evidence_context,
            )
            references = [hit.case["id"] for hit in hits]
        except Exception as exc:
            logger.error(
                "ops_api_stream_prepare_failed request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            try:
                store.finish_model_call(
                    model_reservation.event_id,
                    model=router.model_used if router else "",
                    duration_ms=router.duration_ms if router else 0,
                    attempts=max(1, router.total_attempts) if router else 1,
                    success=False,
                    usage=router.usage if router else None,
                )
            except UsageStoreError:
                pass
            finish_request(api_reservation.event_id, success=False)
            return JSONResponse({"error": "assistant_request_failed"}, status_code=500)

        def events():
            success = False
            answer_parts: list[str] = []
            try:
                for delta in router.stream(messages):
                    answer_parts.append(delta)
                    yield "event: delta\ndata: " + json.dumps({"delta": delta}, ensure_ascii=False) + "\n\n"
                success = True
                done = {
                    "model": router.model_used,
                    "fallback_used": router.fallback_used,
                    "references": references,
                    "citation_check": validate_case_citations("".join(answer_parts), references),
                    "duration_ms": round(router.duration_ms, 1),
                    "attempts": router.total_attempts,
                }
                yield "event: done\ndata: " + json.dumps(done, ensure_ascii=False) + "\n\n"
            except Exception as exc:
                logger.error(
                    "ops_api_stream_failed request_id=%s error_type=%s",
                    request_id,
                    type(exc).__name__,
                )
                yield 'event: error\ndata: {"error":"model_call_failed"}\n\n'
            finally:
                record_performance(
                    request_id,
                    "model",
                    "assistant.stream",
                    router.duration_ms,
                    success=success,
                    client_id=str(client["client_id"]),
                )
                try:
                    store.finish_model_call(model_reservation.event_id, model=router.model_used, duration_ms=router.duration_ms, attempts=max(1, router.total_attempts), success=success, usage=router.usage)
                except UsageStoreError:
                    pass
                finish_request(api_reservation.event_id, success=success)

        headers = rate_headers(api_reservation, request_id)
        headers.update({"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers=headers,
        )

    return Starlette(routes=[
        Route("/healthz", health, methods=["GET"]),
        Route("/v1/knowledge/stats", stats, methods=["GET"]),
        Route("/v1/diagnose", diagnose, methods=["POST"]),
        Route("/v1/operations/metrics", operations_metrics, methods=["GET"]),
        Route(
            "/v1/operations/traces/{request_id}",
            operations_trace,
            methods=["GET"],
        ),
        Route("/v1/assistant/query", assistant, methods=["POST"]),
        Route("/v1/assistant/stream", assistant_stream, methods=["POST"]),
    ])


def app_from_environment() -> Starlette:
    from embedding_api import load_embedding_config
    from knowledge_base import load_knowledge_base

    kb = load_knowledge_base()
    engine = DiagnosisEngine(kb)
    config = load_embedding_config()
    retriever = HybridRetriever(engine, kb, config) if config.is_ready else None
    try:
        model_config = load_model_config()
    except Exception as exc:
        logger.warning(
            "ops_api_model_config_invalid error_type=%s",
            type(exc).__name__,
        )
        model_config = None
    key = os.environ.get("OPS_API_KEY", "").strip()
    api_keys = {}
    try:
        raw_keys = os.environ.get("OPS_API_KEYS", "").strip()
        parsed_keys = json.loads(raw_keys or "{}")
        if not isinstance(parsed_keys, dict):
            raise ValueError
        api_keys = {
            str(client): str(secret)
            for client, secret in parsed_keys.items()
            if str(secret).strip()
        }
    except (TypeError, ValueError):
        raise ValueError("OPS_API_KEYS 必须是 JSON 对象，例如 {\"client-a\":\"secret\"}") from None

    def integer_setting(name: str, default: int, maximum: int) -> int:
        raw = os.environ.get(name, str(default)).strip()
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"{name} 必须是 0～{maximum} 的整数") from None
        if value < 0 or value > maximum:
            raise ValueError(f"{name} 必须是 0～{maximum} 的整数")
        return value

    return create_app(
        kb,
        engine,
        api_key=key,
        api_keys=api_keys,
        retriever=retriever,
        model_config=model_config,
        default_requests_per_minute=integer_setting(
            "OPS_API_REQUESTS_PER_MINUTE", 60, 60_000
        ),
        default_requests_per_hour=integer_setting(
            "OPS_API_REQUESTS_PER_HOUR", 1_000, 1_000_000
        ),
        default_max_concurrency=integer_setting(
            "OPS_API_MAX_CONCURRENCY", 2, 1_000
        ),
    )


def create_application() -> Starlette:
    """供 ASGI 工厂模式延迟创建应用，避免导入模块时修改状态库。"""
    return app_from_environment()


_application = None
_application_lock = threading.Lock()


async def app(scope, receive, send) -> None:
    """兼容旧 ASGI 入口，并在首次真实请求到达时才初始化应用。"""
    global _application
    if _application is None:
        with _application_lock:
            if _application is None:
                _application = create_application()
    await _application(scope, receive, send)
