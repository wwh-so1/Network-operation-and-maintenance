# -*- coding: utf-8 -*-
"""可选语义混合检索测试。"""

from __future__ import annotations

import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from diagnosis import DiagnosisEngine  # noqa: E402
from embedding_api import (  # noqa: E402
    EmbeddingClient,
    EmbeddingConfig,
    EmbeddingError,
    cosine_similarity,
    load_embedding_config,
)
from hybrid_retrieval import EmbeddingVectorCache, HybridRetriever  # noqa: E402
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
        hits, error = retriever.search_with_status(query, top_k=3)
        baseline = self.engine.diagnose(query, top_k=3)
        self.assertIn("模拟不可用", error)
        self.assertEqual([hit.case["id"] for hit in hits], [hit.case["id"] for hit in baseline])

    def test_shared_vector_cache_reuses_index_across_retrievers(self):
        config = EmbeddingConfig(
            "https://embed.example/v1/embeddings",
            "embed",
            "key",
            0.3,
        )
        cache = EmbeddingVectorCache()
        first = HybridRetriever(
            self.engine,
            self.kb,
            config,
            vector_cache=cache,
        )
        second = HybridRetriever(
            self.engine,
            self.kb,
            config,
            vector_cache=cache,
        )
        first.client = FakeClient()
        second.client = FakeClient()
        first.search("内网正常但外网访问失败", top_k=3, min_score=0.0)
        first_calls = first.client.calls
        second.search("内网正常但外网访问失败", top_k=3, min_score=0.0)
        self.assertGreater(first_calls, 1)
        self.assertEqual(second.client.calls, 1)

    def test_case_index_lookup_does_not_scan_case_list(self):
        class NoIndexList(list):
            def index(self, *args, **kwargs):
                raise AssertionError("混合检索不应扫描案例列表查找索引")

        retriever = self.make()
        original_cases = self.engine.cases
        self.engine.cases = NoIndexList(original_cases)
        try:
            hits = retriever.search("内网正常但外网访问失败", top_k=3)
        finally:
            self.engine.cases = original_cases
        self.assertTrue(hits)
        self.assertEqual(len(retriever._case_index), len(original_cases))

    def test_hybrid_search_runs_local_scoring_once(self):
        retriever = self.make()
        original_diagnose = retriever.engine.diagnose
        calls = 0

        def tracked_diagnose(*args, **kwargs):
            nonlocal calls
            calls += 1
            return original_diagnose(*args, **kwargs)

        retriever.engine.diagnose = tracked_diagnose
        try:
            hits = retriever.search("内网正常但外网访问失败", top_k=3)
        finally:
            del retriever.engine.diagnose
        self.assertTrue(hits)
        self.assertEqual(calls, 1)

    def test_config_validation(self):
        config = load_embedding_config({"LLM_EMBEDDING_URL": "http://127.0.0.1:11434/v1/embeddings", "LLM_EMBEDDING_MODEL": "embed"})
        self.assertTrue(config.is_ready)
        policy_config = load_embedding_config(
            {
                "LLM_EMBEDDING_URL": "https://embed.example/v1/embeddings",
                "LLM_EMBEDDING_MODEL": "embed",
                "LLM_ALLOWED_HOSTS": "embed.example,*.gateway.example",
                "LLM_ALLOWED_CIDRS": "203.0.113.0/24",
                "LLM_BLOCK_PRIVATE_ADDRESSES": "true",
            }
        )
        self.assertEqual(
            policy_config.allowed_hosts,
            ("embed.example", "*.gateway.example"),
        )
        self.assertEqual(policy_config.allowed_cidrs, ("203.0.113.0/24",))
        self.assertTrue(policy_config.block_private_addresses)
        with self.assertRaises(ValueError):
            load_embedding_config({"LLM_EMBEDDING_URL": "http://remote.example/v1/embeddings", "LLM_EMBEDDING_MODEL": "embed"})
        with self.assertRaises(ValueError):
            load_embedding_config({"LLM_EMBEDDING_WEIGHT": "0.99"})
        with self.assertRaises(ValueError):
            load_embedding_config(
                {
                    "LLM_EMBEDDING_URL": "https://user:password@embed.example/v1",
                    "LLM_EMBEDDING_MODEL": "embed",
                }
            )

    def test_embedding_client_rejects_host_outside_policy_before_network(self):
        client = EmbeddingClient(
            EmbeddingConfig(
                "https://outside.example/v1/embeddings",
                "embed",
                allowed_hosts=("embed.example",),
            )
        )
        with self.assertRaises(EmbeddingError) as caught:
            client.embed(["不会发起网络请求"])
        self.assertIn("LLM_ALLOWED_HOSTS", str(caught.exception))

    def test_key_is_hidden_and_redirects_do_not_forward_authorization(self):
        config = EmbeddingConfig(
            "https://embed.example/v1/embeddings",
            "embed",
            "embedding-secret",
        )
        self.assertNotIn("embedding-secret", repr(config))
        received: list[str] = []

        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append(self.headers.get("Authorization", ""))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(302)
                self.send_header(
                    "Location",
                    f"http://127.0.0.1:{target.server_port}/redirected",
                )
                self.end_headers()

            def log_message(self, *args):
                pass

        target = HTTPServer(("127.0.0.1", 0), Target)
        redirect = HTTPServer(("127.0.0.1", 0), Redirect)
        threads = [
            threading.Thread(target=server.serve_forever, daemon=True)
            for server in (target, redirect)
        ]
        for thread in threads:
            thread.start()
        try:
            client = EmbeddingClient(
                EmbeddingConfig(
                    f"http://127.0.0.1:{redirect.server_port}/embeddings",
                    "embed",
                    "embedding-secret",
                )
            )
            with self.assertRaises(EmbeddingError):
                client.embed(["敏感输入"])
        finally:
            for server in (redirect, target):
                server.shutdown()
                server.server_close()
        self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
