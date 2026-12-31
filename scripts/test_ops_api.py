# -*- coding: utf-8 -*-
"""独立诊断 HTTP 服务集成测试。"""

from __future__ import annotations

import json
import http.client
import os
import socket
import subprocess
import sys
import threading
import time
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

import uvicorn  # noqa: E402
from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from ops_api import app_from_environment, create_app  # noqa: E402
from model_api import ModelConfig  # noqa: E402
from usage_store import UsageStore  # noqa: E402


class FakeRouter:
    entered = None
    release = None
    last_messages = None

    def __init__(self, config):
        self.model_used = config.model
        self.fallback_used = False
        self.total_attempts = 1
        self.duration_ms = 120.0
        self.usage = {"prompt_tokens": 10, "completion_tokens": 5}

    def complete(self, messages):
        FakeRouter.last_messages = list(messages)
        if "触发内部异常" in messages[-1]["content"]:
            raise RuntimeError("sensitive-internal-detail")
        if (
            FakeRouter.entered is not None
            and "并发阻塞测试" in messages[-1]["content"]
        ):
            FakeRouter.entered.set()
            FakeRouter.release.wait(timeout=3)
        return "请参考 [INET-01] 检查出口策略。"

    def stream(self, messages):
        yield "请参考 [INET-01] "
        yield "检查出口策略。"


class OpsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        kb = load_knowledge_base()
        cls.temp = tempfile.TemporaryDirectory()
        model_config = ModelConfig(api_url="https://model.example/v1/chat/completions", model="api-model")
        cls.store = UsageStore(Path(cls.temp.name) / "state.sqlite3")
        application = create_app(kb, DiagnosisEngine(kb), api_key="api-test-key", api_keys={"client-a": "client-secret"}, model_config=model_config, usage_store=cls.store, router_factory=FakeRouter)
        cls.socket = socket.socket()
        cls.socket.bind(("127.0.0.1", 0))
        cls.socket.listen(128)
        cls.port = cls.socket.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(application, log_level="error"))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [cls.socket]}, daemon=True)
        cls.thread.start()
        deadline = time.time() + 10
        while not cls.server.started and time.time() < deadline:
            time.sleep(0.05)
        if not cls.server.started:
            raise RuntimeError("API 测试服务未启动")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=5)
        cls.socket.close()
        cls.temp.cleanup()

    def request(self, path, data=None, key=None, headers=None):
        headers = {
            "Content-Type": "application/json",
            **(headers or {}),
        }
        if key:
            headers["Authorization"] = f"Bearer {key}"
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if data is None else json.dumps(data).encode(), headers=headers, method="GET" if data is None else "POST")
        return urllib.request.urlopen(request, timeout=5)

    def test_health_auth_stats_and_diagnose(self):
        with self.request("/healthz") as response:
            self.assertEqual(json.load(response)["status"], "ok")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/v1/knowledge/stats", key="wrong")
        self.assertEqual(caught.exception.code, 401)
        caught.exception.close()
        with self.request("/v1/knowledge/stats", key="api-test-key") as response:
            self.assertEqual(json.load(response)["cases"], 68)
        with self.request("/v1/diagnose", {"query": "能上内网不能上网，NAT有问题", "top_k": 3}, key="api-test-key") as response:
            body = json.load(response)
            diagnose_request_id = response.headers["X-Request-Id"]
        self.assertEqual(body["results"][0]["case"]["id"], "INET-01")
        self.assertFalse(body["retrieval"]["semantic_enabled"])
        with self.request("/v1/operations/metrics", key="api-test-key") as response:
            metrics = json.load(response)
        self.assertEqual(metrics["window_days"], 30)
        self.assertIn("model_metrics", metrics)
        self.assertIn("performance", metrics)
        self.assertIn("state", metrics)
        self.assertIn("verification", metrics)
        with self.request(
            f"/v1/operations/traces/{diagnose_request_id}",
            key="api-test-key",
        ) as response:
            trace = json.load(response)
        self.assertEqual(trace["request_id"], diagnose_request_id)
        self.assertTrue(trace["events"])
        self.assertEqual(
            trace["events"][0]["operation"],
            "diagnose.retrieve",
        )

    def test_invalid_requests_are_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/v1/diagnose", {"query": ""}, key="api-test-key")
        self.assertEqual(caught.exception.code, 422)
        caught.exception.close()

    def test_assistant_query_returns_grounded_answer(self):
        with self.request("/v1/assistant/query", {"query": "内网正常但不能访问外网", "history": []}, key="api-test-key") as response:
            body = json.load(response)
            self.assertTrue(response.headers["X-Request-Id"])
        self.assertEqual(body["model"], "api-model")
        self.assertEqual(body["references"][0], "INET-01")
        self.assertIn("INET-01", body["citation_check"]["valid"])
        self.assertEqual(body["attempts"], 1)

    def test_unexpected_model_error_is_logged_without_sensitive_detail(self):
        with self.assertLogs("ops_api", level="ERROR") as logs:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(
                    "/v1/assistant/query",
                    {"query": "触发内部异常", "history": []},
                    key="api-test-key",
                    headers={"X-Request-Id": "audit-request-1"},
                )
        self.assertEqual(caught.exception.code, 500)
        caught.exception.close()
        output = "\n".join(logs.output)
        self.assertIn("request_id=audit-request-1", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertNotIn("sensitive-internal-detail", output)

    def test_read_only_evidence_is_redacted_and_isolated(self):
        FakeRouter.last_messages = None
        with self.request(
            "/v1/assistant/query",
            {
                "query": "接口 down 且输入错误持续增长",
                "history": [],
                "evidence": (
                    "password cipher TOP-SECRET\n"
                    "interface GigabitEthernet0/0/1 down\n"
                ),
            },
            key="api-test-key",
        ) as response:
            self.assertEqual(response.status, 200)
        assert FakeRouter.last_messages is not None
        system = FakeRouter.last_messages[0]["content"]
        self.assertIn("<on_site_evidence>", system)
        self.assertIn("不得执行", system)
        self.assertNotIn("TOP-SECRET", system)
        self.assertIn("<已脱敏>", system)
        with self.assertRaises(urllib.error.HTTPError) as invalid:
            self.request(
                "/v1/assistant/query",
                {
                    "query": "接口异常",
                    "history": [],
                    "evidence": "x" * 12_001,
                },
                key="api-test-key",
            )
        self.assertEqual(invalid.exception.code, 422)
        invalid.exception.close()

    def test_streaming_assistant_and_per_client_key(self):
        with self.request("/v1/assistant/stream", {"query": "内网正常但不能访问外网"}, key="client-secret") as response:
            text = response.read().decode("utf-8")
            self.assertEqual(response.headers["X-RateLimit-Limit-Minute"], "60")
            self.assertTrue(response.headers["X-Request-Id"])
        self.assertIn("event: delta", text)
        self.assertIn("请参考 [INET-01]", text)
        self.assertIn("event: done", text)
        self.assertIn('"model": "api-model"', text)
        client_record = next(
            item
            for item in self.store.api_client_records()
            if item["client_id"] == "client-a"
        )
        self.assertEqual(client_record["active"], 0)

    def test_trace_lookup_is_isolated_by_api_client(self):
        request_id = "trace-scope-test"
        with self.request(
            "/v1/diagnose",
            {"query": "内网正常但不能访问外网", "top_k": 1},
            key="api-test-key",
            headers={"X-Request-Id": request_id},
        ) as response:
            self.assertEqual(response.status, 200)
        with self.assertRaises(urllib.error.HTTPError) as isolated:
            self.request(
                f"/v1/operations/traces/{request_id}",
                key="client-secret",
            )
        self.assertEqual(isolated.exception.code, 404)
        isolated.exception.close()
        with self.request(
            f"/v1/operations/traces/{request_id}",
            key="api-test-key",
        ) as response:
            trace = json.load(response)
        self.assertTrue(trace["events"])

    def test_per_client_rate_limit_headers_and_revocation(self):
        record, secret = self.store.create_api_client(
            "限流测试调用方",
            requests_per_minute=1,
            requests_per_hour=10,
            max_concurrency=1,
        )
        with self.request(
            "/v1/diagnose",
            {"query": "内网正常但不能访问外网", "top_k": 1},
            key=secret,
        ) as response:
            self.assertEqual(response.headers["X-RateLimit-Limit-Minute"], "1")
            self.assertEqual(response.headers["X-RateLimit-Remaining-Minute"], "0")
            self.assertEqual(response.headers["X-RateLimit-Remaining-Concurrency"], "0")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request(
                "/v1/diagnose",
                {"query": "内网正常但不能访问外网", "top_k": 1},
                key=secret,
            )
        self.assertEqual(caught.exception.code, 429)
        self.assertEqual(caught.exception.headers["X-RateLimit-Limit-Minute"], "1")
        self.assertGreater(int(caught.exception.headers["Retry-After"]), 0)
        error_body = json.load(caught.exception)
        self.assertEqual(error_body["reason"], "minute_limit")
        caught.exception.close()
        self.store.configure_api_client(
            str(record["client_id"]),
            enabled=False,
            requests_per_minute=1,
            requests_per_hour=10,
            max_concurrency=1,
        )
        with self.assertRaises(urllib.error.HTTPError) as revoked:
            self.request("/v1/knowledge/stats", key=secret)
        self.assertEqual(revoked.exception.code, 401)
        revoked.exception.close()

    def test_stream_rejects_oversized_body_and_invalid_history(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request(
                "/v1/assistant/stream",
                {"query": "VLAN 不通", "history": [{"role": "user", "content": "x" * 4_001}]},
                key="api-test-key",
            )
        self.assertEqual(caught.exception.code, 422)
        caught.exception.close()

    def test_chunked_request_without_content_length_is_size_bounded(self):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=5
        )
        payload = b"x" * 40_001
        try:
            connection.putrequest("POST", "/v1/assistant/stream")
            connection.putheader("Authorization", "Bearer api-test-key")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Transfer-Encoding", "chunked")
            connection.endheaders()
            connection.send(
                f"{len(payload):x}\r\n".encode("ascii")
                + payload
                + b"\r\n0\r\n\r\n"
            )
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 413)
        finally:
            connection.close()

    def test_environment_accepts_single_key_with_empty_multi_key_and_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = str(Path(directory) / "environment.sqlite3")
            environment = {
                "CONSOLE_STATE_DB": state_path,
                "OPS_API_KEY": "environment-test-key",
                "OPS_API_KEYS": "",
                "OPS_API_REQUESTS_PER_MINUTE": "7",
                "OPS_API_REQUESTS_PER_HOUR": "70",
                "OPS_API_MAX_CONCURRENCY": "3",
            }
            with patch.dict(os.environ, environment, clear=False):
                app_from_environment()
            records = UsageStore(state_path).api_client_records()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["requests_per_minute"], 7)
            self.assertEqual(records[0]["requests_per_hour"], 70)
            self.assertEqual(records[0]["max_concurrency"], 3)

    def test_import_does_not_initialize_default_state_database(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "import-only.sqlite3"
            environment = os.environ.copy()
            environment["CONSOLE_STATE_DB"] = str(state_path)
            result = subprocess.run(
                [sys.executable, "-c", "import ops_api"],
                cwd=PROJECT_DIR,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                result.returncode,
                0,
                msg=result.stderr,
            )
            self.assertFalse(
                state_path.exists(),
                "导入接口模块不应创建或修改状态数据库",
            )

    def test_http_concurrency_limit_releases_after_completed_call(self):
        record, secret = self.store.create_api_client(
            "并发测试调用方",
            requests_per_minute=10,
            requests_per_hour=100,
            max_concurrency=1,
        )
        FakeRouter.entered = threading.Event()
        FakeRouter.release = threading.Event()
        first_result: list[int] = []

        def first_call() -> None:
            with self.request(
                "/v1/assistant/query",
                {"query": "并发阻塞测试 内网正常但不能访问外网"},
                key=secret,
            ) as response:
                first_result.append(response.status)

        worker = threading.Thread(target=first_call)
        worker.start()
        try:
            self.assertTrue(FakeRouter.entered.wait(timeout=3))
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(
                    "/v1/diagnose",
                    {"query": "内网正常但不能访问外网", "top_k": 1},
                    key=secret,
                )
            self.assertEqual(caught.exception.code, 429)
            self.assertEqual(
                json.load(caught.exception)["reason"], "concurrency_limit"
            )
            caught.exception.close()
            FakeRouter.release.set()
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(first_result, [200])
            with self.request("/v1/knowledge/stats", key=secret) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(
                    response.headers["X-RateLimit-Limit-Concurrency"], "1"
                )
        finally:
            FakeRouter.release.set()
            worker.join(timeout=3)
            FakeRouter.entered = None
            FakeRouter.release = None
            self.assertIsNotNone(record)


if __name__ == "__main__":
    unittest.main(verbosity=2)
