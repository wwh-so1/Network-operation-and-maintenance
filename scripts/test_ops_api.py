# -*- coding: utf-8 -*-
"""独立诊断 HTTP 服务集成测试。"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

import uvicorn  # noqa: E402
from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from ops_api import create_app  # noqa: E402


class OpsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        kb = load_knowledge_base()
        application = create_app(kb, DiagnosisEngine(kb), api_key="api-test-key")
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

    def request(self, path, data=None, key=None):
        headers = {"Content-Type": "application/json"}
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
        self.assertEqual(body["results"][0]["case"]["id"], "INET-01")
        self.assertFalse(body["retrieval"]["semantic_enabled"])

    def test_invalid_requests_are_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/v1/diagnose", {"query": ""}, key="api-test-key")
        self.assertEqual(caught.exception.code, 422)
        caught.exception.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
