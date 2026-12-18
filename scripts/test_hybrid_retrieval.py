# -*- coding: utf-8 -*-
"""可选语义混合检索测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from embedding_api import EmbeddingConfig, EmbeddingError, cosine_similarity, load_embedding_config  # noqa: E402
from hybrid_retrieval import HybridRetriever  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402


class FakeClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        if self.fail:
            raise EmbeddingError("模拟不可用")
        return [[1.0, 0.0] if "NAT" in text or "内网" in text else [0.0, 1.0] for text in texts]


class HybridRetrievalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kb = load_knowledge_base()
        cls.engine = DiagnosisEngine(cls.kb)

    def make(self, fail=False):
        config = EmbeddingConfig("https://embed.example/v1/embeddings", "embed", "key", 0.3)
        retriever = HybridRetriever(self.engine, self.kb, config)
        retriever.client = FakeClient(fail)
        return retriever

    def test_semantic_scores_boost_relevant_case(self):
        retriever = self.make()
        hits = retriever.search("内网正常但外网访问失败", top_k=3, min_score=0.0)
        self.assertTrue(hits)
        self.assertEqual(retriever.last_error, "")
        self.assertGreater(retriever.client.calls, 0)
        self.assertGreater(cosine_similarity([1, 0], [1, 0]), 0.9)

    def test_embedding_failure_falls_back_to_local(self):
        retriever = self.make(fail=True)
        query = "能上内网不能上网，NAT可能有问题"
        hits = retriever.search(query, top_k=3)
        baseline = self.engine.diagnose(query, top_k=3)
        self.assertIn("模拟不可用", retriever.last_error)
        self.assertEqual([hit.case["id"] for hit in hits], [hit.case["id"] for hit in baseline])

    def test_config_validation(self):
        config = load_embedding_config({"LLM_EMBEDDING_URL": "http://127.0.0.1:11434/v1/embeddings", "LLM_EMBEDDING_MODEL": "embed"})
        self.assertTrue(config.is_ready)
        with self.assertRaises(ValueError):
            load_embedding_config({"LLM_EMBEDDING_URL": "http://remote.example/v1/embeddings", "LLM_EMBEDDING_MODEL": "embed"})
        with self.assertRaises(ValueError):
            load_embedding_config({"LLM_EMBEDDING_WEIGHT": "0.99"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
