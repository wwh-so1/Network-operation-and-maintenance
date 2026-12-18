# -*- coding: utf-8 -*-
"""可回退到本地算法语义混合检索。"""

from __future__ import annotations

import logging
from dataclasses import replace

from diagnosis import DiagnosisEngine, DiagnosisHit
from embedding_api import EmbeddingClient, EmbeddingConfig, cosine_similarity
from knowledge_base import KnowledgeBase

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class HybridRetriever:
    """融合本地综合相似度与可选 Embeddings 余弦相似度。"""

    def __init__(self, engine: DiagnosisEngine, kb: KnowledgeBase, config: EmbeddingConfig) -> None:
        self.engine = engine
        self.kb = kb
        self.config = config
        self.client = EmbeddingClient(config)
        self._vectors: list[list[float]] | None = None
        self._case_index = {
            str(case.get("id", "")): index
            for index, case in enumerate(self.engine.cases)
        }
        self.last_error = ""

    def _ensure_vectors(self) -> list[list[float]]:
        if self._vectors is None:
            texts = [self.kb.case_search_text(case) for case in self.engine.cases]
            vectors: list[list[float]] = []
            for start in range(0, len(texts), 64):
                vectors.extend(self.client.embed(texts[start:start + 64]))
            self._vectors = vectors
        return self._vectors

    def search(self, query: str, **kwargs) -> list[DiagnosisHit]:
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
            self.last_error = ""
            return []
        try:
            vectors = self._ensure_vectors()
            query_vector = self.client.embed([query])[0]
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("semantic_retrieval status=fallback error_type=%s", type(exc).__name__)
            return base
        self.last_error = ""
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
        return combined[:top_k] or base[:top_k]
