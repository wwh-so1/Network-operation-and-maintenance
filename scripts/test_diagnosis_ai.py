# -*- coding: utf-8 -*-
"""故障诊断大模型研判服务与界面端到端测试。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from streamlit.testing.v1 import AppTest  # noqa: E402

from diagnosis_ai_ui import (  # noqa: E402
    DiagnosisAIQuotaError,
    analyze_diagnosis,
    diagnosis_ai_signature,
    diagnosis_report,
)
from grounding import validate_answer_grounding  # noqa: E402
from model_api import ModelAPIError, ModelConfig  # noqa: E402
from scripts.test_model_api import LocalModelHandler  # noqa: E402
from usage_store import UsageStore  # noqa: E402


def make_hits():
    return [
        SimpleNamespace(
            score=0.432 - index * 0.01,
            matched_terms=["NAT", "出口"],
            case={
                "id": f"INET-{index + 1:02d}",
                "title": "能访问内网但无法访问互联网",
                "phenomenon": "内网正常，访问公网失败。",
                "causes": ["NAT 配置错误", "默认路由缺失"],
                "troubleshooting": ["检查默认路由", "检查 NAT 会话"],
                "solutions": ["修正出口 NAT"],
                "commands": ["show ip route"],
            },
        )
        for index in range(4)
    ]


class FakeDiagnosisRouter:
    calls = 0

    def __init__(self, config):
        self.model_used = config.model
        self.fallback_used = False
        self.total_attempts = 1
        self.duration_ms = 85.0
        self.usage = {"prompt_tokens": 30, "completion_tokens": 18}

    def stream(self, messages):
        FakeDiagnosisRouter.calls += 1
        yield "## 初步研判\n先检查出口 NAT。\n## 案例证据与引用\n"
        yield (
            "证据见 [INET-01]。\n"
            "## 鉴别诊断与排除\n"
            "与默认路由缺失、防火墙策略阻断对照验证。\n"
            "## 仍需补充的现场信息\n无。\n"
            "## 建议验证顺序\n检查默认路由。\n"
            "## 变更风险与回退\n备份配置后变更。"
        )


class FailingDiagnosisRouter(FakeDiagnosisRouter):
    def stream(self, messages):
        raise ModelAPIError("模拟模型故障")
        yield ""


class UnexpectedDiagnosisRouter(FakeDiagnosisRouter):
    def stream(self, messages):
        raise RuntimeError("sensitive-diagnosis-detail")
        yield ""


class DiagnosisAIServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = UsageStore(Path(self.temp.name) / "state.sqlite3")
        self.config = ModelConfig(
            api_url="https://model.example/v1/chat/completions",
            model="diagnosis-model",
            max_requests_per_hour=2,
        )
        FakeDiagnosisRouter.calls = 0

    def tearDown(self):
        self.temp.cleanup()

    def test_analysis_streams_verifies_citations_and_records_metrics(self):
        partials = []
        result = analyze_diagnosis(
            self.config,
            "alice",
            "能上内网不能上网",
            make_hits(),
            usage_store=self.store,
            router_factory=FakeDiagnosisRouter,
            on_delta=partials.append,
        )
        self.assertIn("先检查出口 NAT", result["answer"])
        self.assertEqual(result["references"], ["INET-01", "INET-02", "INET-03"])
        self.assertEqual(result["citation_check"]["valid"], ["INET-01"])
        self.assertIn(
            result["grounding_check"]["status"],
            {"supported", "citations_present"},
        )
        self.assertEqual(result["missing_sections"], [])
        self.assertEqual(result["model"], "diagnosis-model")
        self.assertEqual(len(partials), 2)
        metrics = self.store.model_call_metrics(30)
        self.assertEqual(metrics[0]["calls"], 1)
        self.assertEqual(metrics[0]["success"], 1)
        self.assertEqual(metrics[0]["completion_tokens"], 18)
        report = diagnosis_report(
            "能上内网不能上网", make_hits(), result
        ).decode("utf-8")
        self.assertIn("原始故障：能上内网不能上网", report)
        self.assertIn("[INET-01]", report)
        self.assertIn("引用核验通过：INET-01", report)
        self.assertIn("候选覆盖：1/3", report)
        self.assertIn("证据一致性状态", report)

    def test_signature_changes_when_query_or_candidate_changes(self):
        hits = make_hits()
        first = diagnosis_ai_signature("故障一", hits, self.config)
        self.assertEqual(
            first,
            diagnosis_ai_signature("故障一", make_hits(), self.config),
        )
        self.assertNotEqual(
            first,
            diagnosis_ai_signature("故障二", hits, self.config),
        )
        changed = make_hits()
        changed[0].score = 0.9
        self.assertNotEqual(
            first,
            diagnosis_ai_signature("故障一", changed, self.config),
        )
        self.assertNotEqual(
            first,
            diagnosis_ai_signature(
                "故障一",
                hits,
                self.config,
                "interface GigabitEthernet0/0/1 down",
            ),
        )

    def test_quota_and_failure_preserve_usage_accounting(self):
        limited = ModelConfig(
            api_url=self.config.api_url,
            model=self.config.model,
            max_requests_per_hour=1,
        )
        analyze_diagnosis(
            limited,
            "alice",
            "能上内网不能上网",
            make_hits(),
            usage_store=self.store,
            router_factory=FakeDiagnosisRouter,
        )
        with self.assertRaises(DiagnosisAIQuotaError) as blocked:
            analyze_diagnosis(
                limited,
                "alice",
                "能上内网不能上网",
                make_hits(),
                usage_store=self.store,
                router_factory=FakeDiagnosisRouter,
            )
        self.assertEqual(blocked.exception.reason, "quota_exhausted")
        self.assertGreater(blocked.exception.retry_after, 0)

        failure_config = ModelConfig(
            api_url=self.config.api_url,
            model=self.config.model,
            max_requests_per_hour=5,
        )
        with self.assertRaises(ModelAPIError):
            analyze_diagnosis(
                failure_config,
                "bob",
                "能上内网不能上网",
                make_hits(),
                usage_store=self.store,
                router_factory=FailingDiagnosisRouter,
            )
        metrics = self.store.model_call_metrics(30)
        self.assertEqual(sum(int(item["calls"]) for item in metrics), 2)
        self.assertEqual(sum(int(item["success"]) for item in metrics), 1)

    def test_unexpected_error_logs_only_type_and_records_failure(self):
        with self.assertLogs("diagnosis_ai_ui", level="ERROR") as logs:
            with self.assertRaisesRegex(
                RuntimeError, "sensitive-diagnosis-detail"
            ):
                analyze_diagnosis(
                    self.config,
                    "carol",
                    "故障排查时出现意外异常",
                    make_hits(),
                    usage_store=self.store,
                    router_factory=UnexpectedDiagnosisRouter,
                )
        output = "\n".join(logs.output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertNotIn("sensitive-diagnosis-detail", output)
        metrics = self.store.model_call_metrics(30)
        self.assertEqual(sum(int(item["calls"]) for item in metrics), 1)
        self.assertEqual(sum(int(item["success"]) for item in metrics), 0)

    def test_daily_token_budget_blocks_secondary_analysis_call(self):
        config = ModelConfig(
            api_url=self.config.api_url,
            model=self.config.model,
            daily_token_limit=1,
        )
        analyze_diagnosis(
            config,
            "token-user",
            "能上内网不能上网",
            make_hits(),
            usage_store=self.store,
            router_factory=FakeDiagnosisRouter,
        )
        with self.assertRaises(DiagnosisAIQuotaError) as blocked:
            analyze_diagnosis(
                config,
                "token-user",
                "能上内网不能上网",
                make_hits(),
                usage_store=self.store,
                router_factory=FakeDiagnosisRouter,
            )
        self.assertEqual(
            blocked.exception.reason, "token_budget_exhausted"
        )
        self.assertGreater(blocked.exception.retry_after, 80_000)

    def test_grounding_check_distinguishes_supported_and_unrelated_claims(self):
        candidates = [hit.case for hit in make_hits()]
        supported = validate_answer_grounding(
            "出口 NAT 配置错误或默认路由缺失，需要检查 NAT 会话 [INET-01]。",
            ["INET-01"],
            candidates,
        )
        self.assertEqual(supported["status"], "supported")
        self.assertGreater(supported["support_rate"], 0)
        unrelated = validate_answer_grounding(
            "区块链节点证书轮换失败导致交易签名异常 [INET-01]。",
            ["INET-01"],
            candidates,
        )
        self.assertEqual(unrelated["status"], "weak_evidence")
        self.assertEqual(unrelated["unsupported"][0]["case_id"], "INET-01")
        invalid = validate_answer_grounding(
            "需要检查 NAT 会话 [DNS-99]。",
            ["INET-01"],
            candidates,
        )
        self.assertEqual(invalid["status"], "invalid_citations")


class DiagnosisAIUITests(unittest.TestCase):
    ENV_KEYS = (
        "LLM_API_URL",
        "LLM_MODEL",
        "LLM_API_KEY",
        "LLM_MAX_REQUESTS_PER_HOUR",
        "CONSOLE_STATE_DB",
    )

    @classmethod
    def setUpClass(cls):
        cls.saved_env = {key: os.environ.get(key) for key in cls.ENV_KEYS}
        cls.temp = tempfile.TemporaryDirectory()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalModelHandler)
        cls.server.requests = []
        cls.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": (
                            "## 初步研判\n"
                            "模型建议先检查出口 NAT 与默认路由，参考 [INET-01]。\n"
                            "## 案例证据与引用\n见 [INET-01]。\n"
                            "## 鉴别诊断与排除\n"
                            "对照默认路由缺失与防火墙阻断，逐步排除。\n"
                            "## 仍需补充的现场信息\n确认影响范围。\n"
                            "## 建议验证顺序\n检查默认路由。\n"
                            "## 变更风险与回退\n备份后变更。"
                        ),
                    }
                }
            ]
        }
        cls.server.response_status = 200
        cls.server.response_raw = None
        cls.server.response_content_type = "application/json"
        cls.server.response_sequence = []
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True
        )
        cls.thread.start()
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{cls.server.server_port}"
                    "/v1/chat/completions"
                ),
                "LLM_MODEL": "diagnosis-ui-model",
                "LLM_API_KEY": "diagnosis-ui-secret",
                "LLM_MAX_REQUESTS_PER_HOUR": "1",
                "CONSOLE_STATE_DB": str(
                    Path(cls.temp.name) / "diagnosis-ui.sqlite3"
                ),
            }
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        for key, value in cls.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        cls.temp.cleanup()

    def test_diagnosis_page_generates_grounded_analysis_and_consumes_quota(self):
        application = AppTest.from_file(
            str(PROJECT_DIR / "app.py"), default_timeout=120
        )
        application.run()
        application.radio(key="active_view").set_value("故障诊断")
        application.run()
        application.text_area(key="query_input").set_value(
            "能上内网不能上网，NAT可能有问题"
        )
        start = next(
            button
            for button in application.button
            if button.label == "开始诊断"
        )
        start.click()
        application.run()
        self.assertFalse(application.exception)
        self.assertIn(
            "大模型综合研判",
            "\n".join(item.value for item in application.markdown),
        )
        generate = application.button(key="diagnosis_ai_generate")
        self.assertFalse(generate.disabled)
        generate.click()
        application.run()

        self.assertFalse(application.exception)
        page_text = "\n".join(item.value for item in application.markdown)
        self.assertIn("模型建议先检查出口 NAT", page_text)
        captions = "\n".join(item.value for item in application.caption)
        self.assertIn(
            "回答覆盖：模型明确引用 1/3 个本地候选",
            captions,
        )
        self.assertNotIn("diagnosis-ui-secret", page_text)
        result = application.session_state["diagnosis_ai_result"]
        self.assertEqual(result["model"], "diagnosis-ui-model")
        self.assertIn("INET-01", result["citation_check"]["valid"])
        self.assertEqual(len(self.server.requests), 1)
        sent_system = self.server.requests[0]["body"]["messages"][0]["content"]
        self.assertIn("<diagnosis_context>", sent_system)
        self.assertIn("[INET-01]", sent_system)
        self.assertEqual(
            self.server.requests[0]["headers"]["Authorization"],
            "Bearer diagnosis-ui-secret",
        )
        self.assertTrue(
            application.button(key="diagnosis_ai_generate").disabled
        )
        metrics = UsageStore().model_call_metrics(30)
        self.assertEqual(metrics[0]["model"], "diagnosis-ui-model")
        self.assertEqual(metrics[0]["calls"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
