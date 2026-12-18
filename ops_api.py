# -*- coding: utf-8 -*-
"""与 Streamlit 界面解耦的只读诊断 HTTP 服务。"""

from __future__ import annotations

import hmac
import hashlib
import os
import time
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from diagnosis import DiagnosisEngine
from hybrid_retrieval import HybridRetriever
from knowledge_base import KnowledgeBase
from model_api import ModelAPIError, ModelConfig, ModelRouter, build_assistant_messages, load_model_config, validate_case_citations
from usage_store import UsageStore, UsageStoreError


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


def authorised(request: Request, api_key: str) -> bool:
    header = request.headers.get("authorization", "")
    if not api_key or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].strip().encode(), api_key.encode())


def create_app(
    kb: KnowledgeBase,
    engine: DiagnosisEngine,
    *,
    api_key: str,
    retriever: HybridRetriever | None = None,
    model_config: ModelConfig | None = None,
    usage_store: UsageStore | None = None,
    router_factory=ModelRouter,
) -> Starlette:
    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "network-ops-diagnosis"})

    async def stats(request: Request) -> JSONResponse:
        if not authorised(request, api_key):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse({
            "cases": kb.case_count,
            "categories": kb.category_count,
            "engine": engine.engine_info(),
            "semantic_retrieval": retriever is not None,
        })

    async def diagnose(request: Request) -> JSONResponse:
        if not authorised(request, api_key):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            length = 0
        if length > 16_384:
            return JSONResponse({"error": "request_too_large"}, status_code=413)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid_json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "body_must_be_object"}, status_code=400)
        query = str(body.get("query", "")).strip()
        if not query or len(query) > 2_000:
            return JSONResponse({"error": "query_length_invalid"}, status_code=422)
        try:
            top_k = max(1, min(int(body.get("top_k", 5)), 10))
            min_score = max(0.0, min(float(body.get("min_score", 0.12)), 1.0))
            use_fuzzy = bool(body.get("use_fuzzy", True))
        except (TypeError, ValueError):
            return JSONResponse({"error": "parameter_invalid"}, status_code=422)
        started = time.perf_counter()
        hits = retriever.search(query, top_k=top_k, min_score=min_score, use_fuzzy=use_fuzzy) if retriever else engine.diagnose(query, top_k=top_k, min_score=min_score, use_fuzzy=use_fuzzy)
        return JSONResponse({
            "query": query,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            "retrieval": {"semantic_enabled": retriever is not None, "fallback": bool(retriever and retriever.last_error)},
            "results": [serialise_hit(hit, kb.category_name(hit.case["category"])) for hit in hits],
        })

    async def assistant(request: Request) -> JSONResponse:
        if not authorised(request, api_key):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        if model_config is None or not model_config.is_ready:
            return JSONResponse({"error": "model_unavailable"}, status_code=503)
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            length = 0
        if length > 40_000:
            return JSONResponse({"error": "request_too_large"}, status_code=413)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "invalid_json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "body_must_be_object"}, status_code=400)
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
        hits = retriever.search(query, top_k=3) if retriever else engine.diagnose(query, top_k=3)
        principal = "api:" + hashlib.sha256(api_key.encode()).hexdigest()[:12]
        store = usage_store or UsageStore()
        try:
            reservation = store.reserve_model_call(principal, model_config.max_requests_per_hour, "chat")
        except UsageStoreError:
            return JSONResponse({"error": "usage_store_unavailable"}, status_code=503)
        if not reservation.allowed:
            return JSONResponse({"error": "rate_limited", "retry_after": reservation.retry_after}, status_code=429, headers={"Retry-After": str(reservation.retry_after)})
        router = router_factory(model_config)
        messages = build_assistant_messages(query, hits, clean_history, max_input_chars=model_config.max_input_chars)
        try:
            answer = router.complete(messages)
        except (ModelAPIError, ValueError) as exc:
            store.finish_model_call(reservation.event_id, model=router.model_used, duration_ms=router.duration_ms, attempts=router.total_attempts, success=False, usage=router.usage)
            return JSONResponse({"error": "model_call_failed"}, status_code=502)
        store.finish_model_call(reservation.event_id, model=router.model_used, duration_ms=router.duration_ms, attempts=router.total_attempts, success=True, usage=router.usage)
        references = [hit.case["id"] for hit in hits]
        return JSONResponse({
            "answer": answer,
            "model": router.model_used,
            "fallback_used": router.fallback_used,
            "references": references,
            "citation_check": validate_case_citations(answer, references),
            "duration_ms": round(router.duration_ms, 1),
            "attempts": router.total_attempts,
        })

    return Starlette(routes=[
        Route("/healthz", health, methods=["GET"]),
        Route("/v1/knowledge/stats", stats, methods=["GET"]),
        Route("/v1/diagnose", diagnose, methods=["POST"]),
        Route("/v1/assistant/query", assistant, methods=["POST"]),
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
    except Exception:
        model_config = None
    key = os.environ.get("OPS_API_KEY", "").strip()
    return create_app(kb, engine, api_key=key, retriever=retriever, model_config=model_config)


app = app_from_environment()
