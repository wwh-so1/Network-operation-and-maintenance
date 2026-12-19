# -*- coding: utf-8 -*-
"""可回退到本地算法语义混合检索。"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from diagnosis import DiagnosisEngine, DiagnosisHit
from embedding_api import EmbeddingClient, EmbeddingConfig, cosine_similarity
from knowledge_base import KnowledgeBase

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class EmbeddingVectorCache:
    """线程安全地保存同一知识库与向量模型生成的案例向量。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._vectors: list[list[float]] | None = None

    def get_or_build(self, builder) -> list[list[float]]:
        """仅在缓存为空时执行索引构建，并发首问只产生一次构建。"""
        if self._vectors is not None:
            return self._vectors
        with self._lock:
            if self._vectors is None:
                self._vectors = builder()
            return self._vectors


class HybridRetriever:
    """融合本地综合相似度与可选 Embeddings 余弦相似度。"""

    def __init__(
        self,
        engine: DiagnosisEngine,
        kb: KnowledgeBase,
        config: EmbeddingConfig,
        *,
        vector_cache: EmbeddingVectorCache | None = None,
    ) -> None:
        self.engine = engine
        self.kb = kb
        self.config = config
        self.client = EmbeddingClient(config)
        self.vector_cache = vector_cache or EmbeddingVectorCache()
        self._case_index = {
            str(case.get("id", "")): index
            for index, case in enumerate(self.engine.cases)
        }
        self.last_error = ""

    def _ensure_vectors(self) -> list[list[float]]:
        def build() -> list[list[float]]:
            texts = [self.kb.case_search_text(case) for case in self.engine.cases]
            vectors: list[list[float]] = []
            for start in range(0, len(texts), 64):
                vectors.extend(self.client.embed(texts[start:start + 64]))
            return vectors

        return self.vector_cache.get_or_build(build)

    def search_with_status(
        self, query: str, **kwargs
    ) -> tuple[list[DiagnosisHit], str]:
        """返回检索结果与本次失败原因，避免并发请求共享状态。"""
        top_k = int(kwargs.get("top_k", 5))
        min_score = float(kwargs.get("min_score", 0.12))
        use_fuzzy = bool(kwargs.get("use_fuzzy", True))
        all_base = self.engine.diagnose(
            query,
            top_k=len(self.engine.cases),
            min_score=0.0,
            use_fuzzy=use_fuzzy,
        )
        base = [
            hit for hit in all_base if hit.score >= min_score
        ][:top_k]
        if not all_base:
            return [], ""
        try:
            vectors = self._ensure_vectors()
            query_vector = self.client.embed([query])[0]
        except Exception as exc:
            logger.warning("semantic_retrieval status=fallback error_type=%s", type(exc).__name__)
            return base, str(exc)
        weight = self.config.weight
        combined = []
        for hit in all_base:
            index = self._case_index.get(str(hit.case.get("id", "")))
            if index is None or index >= len(vectors):
                continue
            semantic = max(0.0, cosine_similarity(query_vector, vectors[index]))
            score = hit.score * (1 - weight) + semantic * weight
            if score >= min_score:
                combined.append(replace(hit, score=score))
        combined.sort(key=lambda hit: hit.score, reverse=True)
        return combined[:top_k] or base[:top_k], ""

    def search(self, query: str, **kwargs) -> list[DiagnosisHit]:
        """兼容旧调用方式，并保留最近一次失败原因。"""
        hits, error = self.search_with_status(query, **kwargs)
        self.last_error = error
        return hits
