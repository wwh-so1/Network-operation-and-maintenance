# -*- coding: utf-8 -*-
"""大模型适配层测试，不访问外部网络。"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from model_api import (  # noqa: E402
    ModelAPIError,
    ModelClient,
    ModelConfig,
    ModelConfigurationError,
    ModelRouter,
    build_assistant_messages,
    build_diagnosis_messages,
    build_retrieval_query,
    load_model_config,
    model_context_changed,
    model_origin_changed,
    validate_case_citations,
)
from model_network_policy import (  # noqa: E402
    host_allowed,
    normalize_allowed_cidrs,
    normalize_allowed_hosts,
    validate_model_egress,
)
from grounding_eval import build_judge_messages, parse_judge_result  # noqa: E402
from scripts.evaluate_models import score_answer  # noqa: E402


class LocalModelHandler(BaseHTTPRequestHandler):
    """模拟兼容 Chat Completions 协议的本地服务。"""

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.server.requests.append(
            {
                "path": self.path,
                "headers": dict(self.headers),
                "body": json.loads(self.rfile.read(length).decode("utf-8")),
            }
        )
        override = (
            self.server.response_sequence.pop(0)
            if self.server.response_sequence
            else {}
        )
        status = override.get("status", self.server.response_status)
        content_type = override.get(
            "content_type", self.server.response_content_type
        )
        body = override.get("raw", self.server.response_raw)
        payload = override.get("payload", self.server.response_payload)
        if body is None:
            body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for key, value in override.get("headers", {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args) -> None:
        return


class ModelConfigTests(unittest.TestCase):
    def test_provider_presets_fill_native_protocol_defaults(self) -> None:
        anthropic = load_model_config(
            {
                "LLM_PROVIDER": "anthropic",
                "LLM_MODEL": "claude-test",
            }
        )
        self.assertEqual(
            anthropic.api_url,
            "https://api.anthropic.com/v1/messages",
        )
        self.assertEqual(anthropic.protocol, "anthropic_messages")
        self.assertEqual(anthropic.auth_mode, "api-key")

        gemini = load_model_config(
            {
                "LLM_PROVIDER": "google",
                "LLM_MODEL": "gemini-test",
            }
        )
        self.assertEqual(
            gemini.api_url,
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "{model}:streamGenerateContent?alt=sse",
        )
        self.assertEqual(gemini.protocol, "gemini_generate_content")
        self.assertEqual(gemini.auth_mode, "api-key")

        deepseek = load_model_config(
            {
                "LLM_PROVIDER": "deepseek",
                "LLM_MODEL": "deepseek-chat",
            }
        )
        self.assertEqual(
            deepseek.api_url,
            "https://api.deepseek.com/chat/completions",
        )
        self.assertEqual(deepseek.protocol, "openai_chat")
        self.assertEqual(deepseek.auth_mode, "bearer")

    def test_endpoint_or_model_change_invalidates_conversation_context(self) -> None:
        base = ModelConfig(api_url="https://a.example/v1/chat/completions", model="m1")
        same = ModelConfig(api_url="https://a.example/v1/chat/completions/", model="m1")
        other_model = ModelConfig(api_url=base.api_url, model="m2")
        other_endpoint = ModelConfig(api_url="https://b.example/v1/chat/completions", model="m1")
        self.assertFalse(model_context_changed(base, same))
        self.assertTrue(model_context_changed(base, other_model))
        self.assertTrue(model_context_changed(base, other_endpoint))
        self.assertTrue(
            model_context_changed(
                base,
                ModelConfig(
                    api_url=base.api_url,
                    model="m1",
                    vision_model="vision-model",
                ),
            )
        )
        self.assertFalse(model_origin_changed(base, other_model))
        self.assertTrue(model_origin_changed(base, other_endpoint))
        same_origin_path = ModelConfig(
            api_url="https://a.example:443/v2/chat/completions", model="m1"
        )
        self.assertFalse(model_origin_changed(base, same_origin_path))
        protocol_change = ModelConfig(
            api_url=base.api_url,
            model="m1",
            provider="local-gateway",
            protocol="anthropic_messages",
        )
        self.assertTrue(model_origin_changed(base, protocol_change))

    def test_environment_overrides_secrets_and_key_is_optional(self) -> None:
        config = load_model_config(
            {
                "LLM_API_URL": "https://env.example/v1/chat/completions",
                "LLM_MODEL": "env-model",
                "LLM_VISION_MODEL": "env-vision",
                "LLM_DAILY_TOKEN_LIMIT": "250000",
                "LLM_INPUT_COST_PER_MILLION": "2.5",
                "LLM_OUTPUT_COST_PER_MILLION": "8",
                "LLM_COST_CURRENCY": "usd",
            },
            {
                "llm": {
                    "api_url": "https://secret.example/v1/chat/completions",
                    "model": "secret-model",
                    "api_key": "secret-key",
                }
            },
        )
        self.assertEqual(config.model, "env-model")
        self.assertEqual(config.vision_model, "env-vision")
        self.assertEqual(config.daily_token_limit, 250_000)
        self.assertEqual(config.input_cost_per_million, 2.5)
        self.assertEqual(config.output_cost_per_million, 8)
        self.assertEqual(config.cost_currency, "USD")
        self.assertEqual(config.service_host, "env.example")
        self.assertTrue(config.is_ready)
        self.assertEqual(config.max_requests_per_hour, 20)
        self.assertEqual(config.max_input_chars, 12_000)
        self.assertEqual(config.max_retries, 2)
        self.assertEqual(config.total_timeout_seconds, 120)

        no_key = load_model_config(
            {
                "LLM_API_URL": "http://127.0.0.1:11434/v1/chat/completions",
                "LLM_MODEL": "local",
                "LLM_MAX_REQUESTS_PER_HOUR": "0",
            }
        )
        self.assertTrue(no_key.is_ready)
        self.assertEqual(no_key.api_key, "")
        self.assertEqual(no_key.max_requests_per_hour, 0)

    def test_model_egress_policy_configuration(self) -> None:
        config = load_model_config(
            {
                "LLM_API_URL": "https://api.example.com/v1/chat/completions",
                "LLM_MODEL": "demo",
                "LLM_ALLOWED_HOSTS": "api.example.com,*.gateway.example.com",
                "LLM_ALLOWED_CIDRS": "203.0.113.0/24,2001:db8::/48",
                "LLM_BLOCK_PRIVATE_ADDRESSES": "true",
            }
        )
        self.assertEqual(
            config.allowed_hosts,
            ("api.example.com", "*.gateway.example.com"),
        )
        self.assertEqual(
            config.allowed_cidrs,
            ("203.0.113.0/24", "2001:db8::/48"),
        )
        self.assertTrue(config.block_private_addresses)
        with self.assertRaises(ModelConfigurationError):
            load_model_config(
                {
                    "LLM_API_URL": "https://api.example.com/v1",
                    "LLM_MODEL": "demo",
                    "LLM_ALLOWED_HOSTS": "bad host",
                }
            )
        with self.assertRaises(ModelConfigurationError):
            load_model_config(
                {
                    "LLM_API_URL": "https://api.example.com/v1",
                    "LLM_MODEL": "demo",
                    "LLM_ALLOWED_CIDRS": "not-a-network",
                }
            )

    def test_base_url_normalization_and_api_key_auth_mode(self):
        config = load_model_config(
            {
                "LLM_API_URL": "https://gateway.example/v1",
                "LLM_MODEL": "demo",
                "LLM_AUTH_MODE": "api-key",
            }
        )
        self.assertEqual(
            config.api_url,
            "https://gateway.example/v1/chat/completions",
        )
        self.assertEqual(config.auth_mode, "api-key")
        query_config = load_model_config(
            {
                "LLM_API_URL": (
                    "https://gateway.example/openai/deployments/demo"
                    "/chat/completions?api-version=2024-10-21"
                ),
                "LLM_MODEL": "demo",
            }
        )
        self.assertIn("api-version=2024-10-21", query_config.api_url)
        with self.assertRaises(ModelConfigurationError):
            load_model_config(
                {
                    "LLM_API_URL": "https://gateway.example/v1",
                    "LLM_MODEL": "demo",
                    "LLM_AUTH_MODE": "unknown",
                }
            )

    def test_secret_names_and_repr_do_not_expose_key(self) -> None:
        config = load_model_config(
            {},
            {
                "llm": {
                    "api_url": "https://model.example/v1/chat/completions",
                    "model": "demo",
                    "api_key": "do-not-print",
                }
            },
        )
        self.assertEqual(config.model, "demo")
        self.assertNotIn("do-not-print", repr(config))

    def test_incomplete_or_invalid_configuration(self) -> None:
        config = load_model_config({"LLM_MODEL": "demo"}, {})
        self.assertFalse(config.is_ready)
        self.assertEqual(config.missing_fields, ["LLM_API_URL"])
        self.assertEqual(config.missing_field_labels, ["模型接口地址"])
        with self.assertRaises(ModelConfigurationError):
            load_model_config({"LLM_API_URL": "file:///tmp/model", "LLM_MODEL": "demo"}, {})
        with self.assertRaises(ModelConfigurationError) as caught:
            load_model_config(
                {
                    "LLM_API_URL": "http://model.example/v1/chat/completions",
                    "LLM_MODEL": "demo",
                },
                {},
            )
        self.assertIn("必须使用 HTTPS", str(caught.exception))
        allowed = load_model_config(
            {
                "LLM_API_URL": "http://10.0.0.8/v1/chat/completions",
                "LLM_MODEL": "demo",
                "LLM_ALLOW_INSECURE_HTTP": "true",
            },
            {},
        )
        self.assertTrue(allowed.allow_insecure_http)
        with self.assertRaises(ModelConfigurationError):
            load_model_config(
                {
                    "LLM_API_URL": "https://model.example/v1/chat/completions",
                    "LLM_MODEL": "demo",
                    "LLM_MAX_TOKENS": "999999",
                },
                {},
            )


class ModelNetworkPolicyTests(unittest.TestCase):
    @staticmethod
    def _resolver(*addresses: str):
        def resolve(host, port, **kwargs):
            return [
                (
                    2 if ":" not in address else 10,
                    1,
                    6,
                    "",
                    (address, port),
                )
                for address in addresses
            ]

        return resolve

    def test_host_patterns_are_exact_and_bounded(self) -> None:
        patterns = normalize_allowed_hosts(
            "api.example.com,*.gateway.example.com,2001:db8::1"
        )
        self.assertEqual(
            patterns,
            ("api.example.com", "*.gateway.example.com", "2001:db8::1"),
        )
        self.assertTrue(host_allowed("api.example.com", patterns))
        self.assertTrue(host_allowed("CN.gateway.example.com", patterns))
        self.assertFalse(host_allowed("gateway.example.com", patterns))
        self.assertFalse(host_allowed("api.example.com.evil.test", patterns))
        self.assertEqual(
            normalize_allowed_cidrs("10.0.0.8/8,2001:db8::/48"),
            ("10.0.0.0/8", "2001:db8::/48"),
        )

    def test_private_addresses_and_cidrs_are_enforced(self) -> None:
        with self.assertRaises(ValueError):
            validate_model_egress(
                "https://gateway.example.com/v1",
                allowed_hosts=("*.example.com",),
                block_private_addresses=True,
                resolver=self._resolver("127.0.0.1"),
            )
        addresses = validate_model_egress(
            "https://gateway.example.com/v1",
            allowed_hosts=("*.example.com",),
            allowed_cidrs=("10.0.0.0/8",),
            block_private_addresses=True,
            resolver=self._resolver("10.2.3.4", "10.2.3.5"),
        )
        self.assertEqual(addresses, ("10.2.3.4", "10.2.3.5"))
        with self.assertRaises(ValueError):
            validate_model_egress(
                "https://gateway.example.com/v1",
                allowed_cidrs=("10.0.0.0/8",),
                resolver=self._resolver("10.2.3.4", "192.168.1.2"),
            )
        with self.assertRaises(ValueError):
            validate_model_egress(
                "https://outside.example/v1",
                allowed_hosts=("*.example.com",),
            )


class ModelClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalModelHandler)
        cls.server.requests = []
        cls.server.response_payload = {}
        cls.server.response_status = 200
        cls.server.response_raw = None
        cls.server.response_content_type = "application/json"
        cls.server.response_sequence = []
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.api_url = f"http://127.0.0.1:{cls.server.server_port}/v1/chat/completions"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self) -> None:
        self.server.requests.clear()
        self.server.response_status = 200
        self.server.response_raw = None
        self.server.response_content_type = "application/json"
        self.server.response_sequence = []
        self.server.response_payload = {
            "choices": [{"message": {"role": "assistant", "content": "先核对网关地址。"}}]
        }
        self.config = ModelConfig(
            api_url=self.api_url,
            model="demo-model",
            api_key="test-key",
            timeout_seconds=5,
            max_tokens=321,
            temperature=0.1,
        )

    def test_egress_policy_stops_private_destination_before_http(self) -> None:
        client = ModelClient(
            ModelConfig(
                api_url=self.api_url,
                model="demo-model",
                block_private_addresses=True,
            )
        )
        with self.assertRaises(ModelAPIError) as caught:
            client.complete([{"role": "user", "content": "策略测试"}])
        self.assertIn("私有、回环或保留地址", str(caught.exception))
        self.assertEqual(self.server.requests, [])

    def test_request_shape_authentication_and_reply(self) -> None:
        client = ModelClient(self.config)
        reply = client.complete(
            [{"role": "user", "content": "网关不通怎么排查？"}]
        )
        self.assertEqual(reply, "先核对网关地址。")
        request = self.server.requests[0]
        self.assertEqual(request["headers"]["Authorization"], "Bearer test-key")
        self.assertEqual(request["body"]["model"], "demo-model")
        self.assertEqual(request["body"]["max_tokens"], 321)
        self.assertTrue(request["body"]["stream"])
        self.assertEqual(request["body"]["messages"][0]["role"], "user")
        self.assertGreater(client.last_usage["prompt_tokens"], 0)
        self.assertGreater(client.last_usage["completion_tokens"], 0)
        self.assertTrue(client.last_usage_estimated)

    def test_multimodal_image_payload_is_sent_without_logging_image_data(self):
        image_url = "data:image/png;base64,QUJDRA=="
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "识别图片中的故障"},
                    {
                        "type": "image_url",
                        "image_url": {"url": image_url},
                    },
                ],
            }
        ]
        client = ModelClient(self.config)
        with self.assertLogs("model_api", level="INFO") as logs:
            reply = client.complete(messages)
        self.assertEqual(reply, "先核对网关地址。")
        content = self.server.requests[0]["body"]["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["image_url"]["url"], image_url)
        self.assertNotIn("QUJDRA", "\n".join(logs.output))

        with self.assertRaises(ValueError):
            client.complete(
                [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": "https://remote.example/a.png"
                                },
                            }
                        ],
                    }
                ]
            )

    def test_api_key_auth_mode_uses_api_key_header(self):
        config = ModelConfig(
            api_url=self.api_url,
            model="demo-model",
            api_key="gateway-key",
            auth_mode="api-key",
        )
        ModelClient(config).complete(
            [{"role": "user", "content": "测试认证方式"}]
        )
        headers = {
            key.lower(): value
            for key, value in self.server.requests[0]["headers"].items()
        }
        self.assertEqual(headers["api-key"], "gateway-key")
        self.assertNotIn("authorization", headers)

    def test_anthropic_native_request_sse_text_and_usage(self) -> None:
        config = ModelConfig(
            api_url=(
                f"http://127.0.0.1:{self.server.server_port}/v1/messages"
            ),
            model="claude-test",
            api_key="claude-key",
            auth_mode="api-key",
            provider="anthropic",
            protocol="anthropic_messages",
        )
        events = [
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 10}},
            },
            {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "先核对"},
            },
            {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "链路状态。"},
            },
            {
                "type": "message_delta",
                "usage": {"output_tokens": 7},
            },
            {"type": "message_stop"},
        ]
        self.server.response_content_type = (
            "text/event-stream; charset=utf-8"
        )
        self.server.response_raw = "".join(
            "event: message\n"
            + "data: "
            + json.dumps(event, ensure_ascii=False)
            + "\n\n"
            for event in events
        ).encode("utf-8")
        image_url = "data:image/png;base64,QUJDRA=="
        client = ModelClient(config)
        reply = client.complete(
            [
                {"role": "system", "content": "只依据证据回答。"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "识别故障截图"},
                        {
                            "type": "image_url",
                            "image_url": {"url": image_url},
                        },
                    ],
                },
            ]
        )
        self.assertEqual(reply, "先核对链路状态。")
        self.assertEqual(
            client.last_usage,
            {
                "prompt_tokens": 10,
                "completion_tokens": 7,
                "total_tokens": 17,
            },
        )
        self.assertFalse(client.last_usage_estimated)
        request = self.server.requests[0]
        headers = {
            key.lower(): value
            for key, value in request["headers"].items()
        }
        self.assertEqual(headers["x-api-key"], "claude-key")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertNotIn("authorization", headers)
        self.assertEqual(request["body"]["system"], "只依据证据回答。")
        content = request["body"]["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(
            content[1],
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": "QUJDRA==",
                },
            },
        )

        self.server.requests.clear()
        self.server.response_content_type = "application/json"
        self.server.response_raw = None
        self.server.response_payload = {
            "content": [
                {"type": "text", "text": "完整 Claude 回复"}
            ],
            "usage": {"input_tokens": 5, "output_tokens": 4},
        }
        non_stream_client = ModelClient(config)
        self.assertEqual(
            non_stream_client.complete(
                [{"role": "user", "content": "测试非流式响应"}]
            ),
            "完整 Claude 回复",
        )
        self.assertEqual(
            non_stream_client.last_usage,
            {
                "prompt_tokens": 5,
                "completion_tokens": 4,
                "total_tokens": 9,
            },
        )

    def test_gemini_native_url_request_sse_json_and_usage(self) -> None:
        config = ModelConfig(
            api_url=(
                f"http://127.0.0.1:{self.server.server_port}"
                "/v1beta/models/{model}:streamGenerateContent?alt=sse"
            ),
            model="gemini-test",
            api_key="gemini-key",
            auth_mode="api-key",
            provider="google",
            protocol="gemini_generate_content",
        )
        events = [
            {
                "candidates": [
                    {"content": {"parts": [{"text": "先检查"}]}}
                ]
            },
            {
                "candidates": [
                    {"content": {"parts": [{"text": "上联端口。"}]}}
                ],
                "usageMetadata": {
                    "promptTokenCount": 12,
                    "candidatesTokenCount": 6,
                    "totalTokenCount": 18,
                },
            },
        ]
        self.server.response_content_type = (
            "text/event-stream; charset=utf-8"
        )
        self.server.response_raw = b"".join(
            b"data: "
            + json.dumps(event, ensure_ascii=False).encode("utf-8")
            + b"\n\n"
            for event in events
        )
        image_url = "data:image/jpeg;base64,QUJDRA=="
        client = ModelClient(config)
        reply = client.complete(
            [
                {"role": "system", "content": "遵循运维规则。"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "识别截图"},
                        {
                            "type": "image_url",
                            "image_url": {"url": image_url},
                        },
                    ],
                },
            ]
        )
        self.assertEqual(reply, "先检查上联端口。")
        self.assertEqual(
            client.last_usage,
            {
                "prompt_tokens": 12,
                "completion_tokens": 6,
                "total_tokens": 18,
            },
        )
        request = self.server.requests[0]
        self.assertEqual(
            request["path"],
            "/v1beta/models/gemini-test:streamGenerateContent?alt=sse",
        )
        headers = {
            key.lower(): value
            for key, value in request["headers"].items()
        }
        self.assertEqual(headers["x-goog-api-key"], "gemini-key")
        self.assertNotIn("authorization", headers)
        self.assertEqual(
            request["body"]["systemInstruction"],
            {"parts": [{"text": "遵循运维规则。"}]},
        )
        parts = request["body"]["contents"][0]["parts"]
        self.assertEqual(parts[0], {"text": "识别截图"})
        self.assertEqual(
            parts[1],
            {
                "inlineData": {
                    "mimeType": "image/jpeg",
                    "data": "QUJDRA==",
                }
            },
        )

        self.server.requests.clear()
        self.server.response_content_type = "application/json"
        self.server.response_raw = None
        self.server.response_payload = {
            "candidates": [
                {"content": {"parts": [{"text": "完整 JSON 回复"}]}}
            ],
            "usageMetadata": {
                "promptTokenCount": 4,
                "candidatesTokenCount": 3,
                "totalTokenCount": 7,
            },
        }
        self.assertEqual(
            ModelClient(config).complete(
                [{"role": "user", "content": "测试非流式响应"}]
            ),
            "完整 JSON 回复",
        )

    def test_http_error_is_concise_and_does_not_echo_key(self) -> None:
        self.server.response_status = 401
        self.server.response_payload = {
            "error": {"message": "认证失败\n请检查凭据"}
        }
        with self.assertRaises(ModelAPIError) as caught:
            ModelClient(self.config).complete([{"role": "user", "content": "测试"}])
        message = str(caught.exception)
        self.assertIn("HTTP 401", message)
        self.assertIn("认证失败 请检查凭据", message)
        self.assertNotIn("test-key", message)
        self.assertEqual(len(self.server.requests), 1)

    def test_invalid_json_and_empty_reply_are_rejected(self) -> None:
        self.server.response_payload = {"choices": []}
        with self.assertRaises(ModelAPIError):
            ModelClient(self.config).complete([{"role": "user", "content": "测试"}])
        with self.assertRaises(ValueError):
            ModelClient(self.config).complete([])

    def test_sse_chunks_are_streamed_and_usage_is_captured(self) -> None:
        events = [
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "先核对"}}]},
            {
                "choices": [{"delta": {"content": "网关地址。"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        ]
        text = "".join(
            "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
            for event in events
        ) + "data: [DONE]\n\n"
        self.server.response_content_type = "text/event-stream; charset=utf-8"
        self.server.response_raw = text.encode("utf-8")
        client = ModelClient(self.config)
        with self.assertLogs("model_api", level="INFO") as logs:
            chunks = list(client.stream([{"role": "user", "content": "怎么查？"}]))
        self.assertEqual(chunks, ["先核对", "网关地址。"])
        self.assertEqual(client.last_usage["total_tokens"], 17)
        self.assertFalse(client.last_usage_estimated)
        self.assertIn("status=ok", "\n".join(logs.output))
        self.assertNotIn("怎么查", "\n".join(logs.output))

    def test_multiline_sse_event_and_comment_are_handled_as_one_frame(self):
        self.server.response_content_type = (
            "text/event-stream; charset=utf-8"
        )
        self.server.response_raw = (
            ": keepalive\r\n"
            "event: message\r\n"
            'data: {"choices":[{"delta":\r\n'
            'data: {"content":"多行事件回复"}}]}\r\n'
            "\r\n"
            "data:[DONE]\r\n\r\n"
        ).encode("utf-8")
        client = ModelClient(self.config)
        chunks = list(
            client.stream([{"role": "user", "content": "测试事件帧"}])
        )
        self.assertEqual(chunks, ["多行事件回复"])
        self.assertGreater(client.last_usage["completion_tokens"], 0)

    def test_retries_transient_http_error_before_first_chunk(self) -> None:
        sse = (
            'data: {"choices":[{"delta":{"content":"重试后成功"}}]}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        self.server.response_sequence = [
            {
                "status": 503,
                "content_type": "application/json",
                "payload": {"error": {"message": "暂时不可用"}},
                "headers": {"Retry-After": "0"},
            },
            {
                "status": 200,
                "content_type": "text/event-stream",
                "raw": sse,
            },
        ]
        client = ModelClient(self.config)
        with patch("model_api.time.sleep") as sleep:
            reply = client.complete(
                [{"role": "user", "content": "测试重试"}]
            )
        self.assertEqual(reply, "重试后成功")
        self.assertEqual(len(self.server.requests), 2)
        sleep.assert_called_once_with(0.0)
        self.assertEqual(client.last_attempts, 2)
        keys = [
            request["headers"]["Idempotency-Key"]
            for request in self.server.requests
        ]
        self.assertTrue(keys[0])
        self.assertEqual(keys[0], keys[1])

    def test_retry_limit_stops_repeated_server_errors(self) -> None:
        self.server.response_status = 503
        self.server.response_payload = {"error": {"message": "暂时不可用"}}
        with patch("model_api.time.sleep"):
            with self.assertRaises(ModelAPIError) as caught:
                ModelClient(self.config).complete(
                    [{"role": "user", "content": "测试重试上限"}]
                )
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(caught.exception.status_code, 503)

    def test_retry_after_over_safety_limit_is_not_shortened(self) -> None:
        self.server.response_status = 429
        self.server.response_sequence = [
            {
                "status": 429,
                "content_type": "application/json",
                "payload": {"error": {"message": "请求过多"}},
                "headers": {"Retry-After": "60"},
            }
        ]
        with patch("model_api.time.sleep") as sleep:
            with self.assertRaises(ModelAPIError) as caught:
                ModelClient(self.config).complete(
                    [{"role": "user", "content": "测试等待时间"}]
                )
        sleep.assert_not_called()
        self.assertEqual(len(self.server.requests), 1)
        self.assertIn("60 秒", str(caught.exception))

    def test_router_falls_back_before_first_chunk_only(self) -> None:
        calls = []

        class FakeClient:
            def __init__(self, config):
                self.config = config
                self.last_attempts = 1
                self.last_usage = {}
                calls.append(config.model)

            def stream(self, messages):
                if self.config.model == "bad":
                    raise ModelAPIError("不可用", retryable=True)
                yield "备用成功"

        config = ModelConfig(
            api_url="https://model.example/v1/chat/completions",
            model="bad",
            fallback_models=("good",),
        )
        router = ModelRouter(config)
        with patch("model_api.ModelClient", FakeClient):
            self.assertEqual(router.complete([{"role": "user", "content": "测试"}]), "备用成功")
        self.assertEqual(calls, ["bad", "good"])
        self.assertTrue(router.fallback_used)
        self.assertEqual(router.model_used, "good")
        self.assertEqual(router.total_attempts, 2)

        calls.clear()

        class PartialClient(FakeClient):
            def stream(self, messages):
                yield "部分"
                raise ModelAPIError("中断")

        router = ModelRouter(config)
        with patch("model_api.ModelClient", PartialClient):
            with self.assertRaises(ModelAPIError):
                list(router.stream([{"role": "user", "content": "测试"}]))
        self.assertEqual(calls, ["bad"])

    def test_router_uses_vision_model_only_when_requested(self) -> None:
        calls = []

        class RecordingClient:
            def __init__(self, config):
                self.config = config
                self.last_attempts = 1
                self.last_usage = {}

            def stream(self, messages):
                calls.append(self.config.model)
                yield self.config.model

        config = ModelConfig(
            api_url="https://model.example/v1/chat/completions",
            model="text-model",
            vision_model="vision-model",
        )
        with patch("model_api.ModelClient", RecordingClient):
            text_router = ModelRouter(config)
            self.assertEqual(
                text_router.complete([{"role": "user", "content": "文字"}]),
                "text-model",
            )
            vision_router = ModelRouter(config, require_vision=True)
            self.assertEqual(
                vision_router.complete(
                    [{"role": "user", "content": "图片"}]
                ),
                "vision-model",
            )
        self.assertEqual(calls, ["text-model", "vision-model"])


class AssistantMessagesTests(unittest.TestCase):
    def test_model_evaluation_scores_citations_and_expected_case(self) -> None:
        result = score_answer(
            "建议先参考 [INET-01]，不要套用 [DNS-09]。",
            ["INET-01"],
            ["INET-01", "DNS-01"],
        )
        self.assertEqual(result["expected_mentioned"], ["INET-01"])
        self.assertEqual(result["valid_citations"], ["INET-01"])
        self.assertEqual(result["invalid_citations"], ["DNS-09"])
        self.assertFalse(result["grounded"])

    def test_semantic_grounding_judge_parses_valid_and_invalid_output(self) -> None:
        messages = build_judge_messages(
            "接口 down",
            "检查接口错误计数 [LINK-02]",
            [
                {
                    "id": "LINK-02",
                    "title": "间歇性丢包",
                    "phenomenon": "端口错误计数增长",
                    "causes": ["光模块异常"],
                    "troubleshooting": ["检查 CRC 计数"],
                    "solutions": ["更换光模块"],
                }
            ],
        )
        self.assertIn("<reference_cases>", messages[0]["content"])
        parsed = parse_judge_result(
            '```json\n{"verdict":"supported","score":2,'
            '"unsupported_claims":[],"reason":"证据一致"}\n```'
        )
        self.assertEqual(parsed["verdict"], "supported")
        self.assertEqual(parsed["score"], 2)
        invalid = parse_judge_result("不是 JSON")
        self.assertEqual(invalid["verdict"], "error")

    def test_case_citation_validation_detects_unknown_ids(self) -> None:
        result = validate_case_citations(
            "请先参考［INET-01］，不要套用 [DNS-09] 的步骤。",
            ["INET-01", "DNS-01"],
        )
        self.assertEqual(result["valid"], ["INET-01"])
        self.assertEqual(result["invalid"], ["DNS-09"])

    def test_retrieval_is_limited_to_three_trimmed_cases(self) -> None:
        hits = [
            SimpleNamespace(
                case={
                    "id": f"T-{index:02d}",
                    "title": f"案例 {index}",
                    "phenomenon": "现象" * 2_000,
                    "causes": ["原因"],
                    "troubleshooting": ["步骤一", "步骤二"],
                    "solutions": ["方案"],
                    "commands": ["display ip routing-table"],
                }
            )
            for index in range(1, 5)
        ]
        messages = build_assistant_messages("怎么排查？", hits)
        context = messages[0]["content"]
        self.assertIn("[T-01]", context)
        self.assertIn("[T-03]", context)
        self.assertNotIn("[T-04]", context)
        self.assertIn("本地候选排名：第 1 名", context)
        self.assertIn("检索置信提示", context)
        self.assertIn("判断结果：", context)
        self.assertIn("来源：知识库案例", context)
        self.assertIn("来源：一般性建议", context)
        self.assertIn("来源：待现场验证假设", context)
        self.assertIn("至少比较 2～3 个竞争假设", context)
        self.assertIn("鉴别诊断与排除", context)
        self.assertEqual(messages[-1], {"role": "user", "content": "怎么排查？"})
        self.assertLess(len(context), 10_000)

    def test_current_image_is_only_attached_to_latest_user_message(self) -> None:
        image_url = "data:image/png;base64,QUJDRA=="
        history = [
            {"role": "user", "content": "上一轮问题"},
            {"role": "assistant", "content": "上一轮回答"},
        ]
        messages = build_assistant_messages(
            "请识别这张故障截图",
            [],
            history,
            max_input_chars=4_000,
            image_data_urls=[image_url],
        )
        self.assertEqual(messages[1]["content"], "上一轮问题")
        self.assertEqual(messages[2]["content"], "上一轮回答")
        latest = messages[-1]["content"]
        self.assertEqual(latest[0], {"type": "text", "text": "请识别这张故障截图"})
        self.assertEqual(latest[1]["image_url"]["url"], image_url)
        system = messages[0]["content"]
        self.assertIn("图片分析规则", system)
        self.assertIn("图中可见", system)
        self.assertNotIn(image_url, messages[0]["content"])
        with self.assertRaises(ValueError):
            build_assistant_messages(
                "故障",
                [],
                image_data_urls=["data:text/plain;base64,QUJD"],
            )

    def test_response_modes_change_model_instructions(self) -> None:
        quick = build_assistant_messages(
            "怎么排查", [], answer_mode="quick"
        )[0]["content"]
        deep = build_assistant_messages(
            "怎么排查", [], answer_mode="deep"
        )[0]["content"]
        change = build_assistant_messages(
            "怎么排查", [], answer_mode="change"
        )[0]["content"]
        self.assertIn("快速定位模式", quick)
        self.assertIn("多个竞争假设", deep)
        self.assertIn("回滚步骤", change)
        with self.assertRaises(ValueError):
            build_assistant_messages("故障", [], answer_mode="unknown")

    def test_low_confidence_retrieval_adds_conservative_guidance(self) -> None:
        hits = [
            SimpleNamespace(
                score=0.17,
                matched_terms=["端口"],
                case={
                    "id": "LOW-01",
                    "title": "低相似案例",
                    "phenomenon": "现象",
                    "causes": ["原因"],
                    "troubleshooting": ["检查"],
                    "solutions": ["处置"],
                    "commands": [],
                },
            )
        ]
        system = build_assistant_messages("模糊故障", hits)[0]["content"]
        self.assertIn("置信等级 低", system)
        self.assertIn("应先补充故障范围、报错原文和设备信息", system)

    def test_history_is_bounded_and_starts_with_user(self) -> None:
        history = []
        for index in range(8):
            history.extend(
                [
                    {"role": "user", "content": f"问题 {index} " + "甲" * 1_000},
                    {"role": "assistant", "content": f"回答 {index} " + "乙" * 1_000},
                ]
            )
        messages = build_assistant_messages("继续", [], history)
        dialog = messages[1:-1]
        self.assertLessEqual(len(dialog), 8)
        self.assertEqual(dialog[0]["role"], "user")
        self.assertLessEqual(sum(len(item["content"]) for item in dialog), 6_000)

    def test_follow_up_inherits_topic_but_new_question_does_not(self) -> None:
        history = [
            {"role": "user", "content": "整个部门 VLAN 不通"},
            {
                "role": "assistant",
                "content": "先检查 Trunk 和 VLAN 放行。",
                "retrieval_query": "整个部门 VLAN 不通",
            },
        ]
        self.assertEqual(
            build_retrieval_query("那第二步怎么验证？", history),
            "整个部门 VLAN 不通 那第二步怎么验证？",
        )
        self.assertEqual(
            build_retrieval_query("DNS 解析失败如何排查？", history),
            "DNS 解析失败如何排查？",
        )

    def test_context_respects_configured_input_budget(self) -> None:
        hits = [
            SimpleNamespace(
                case={
                    "id": f"T-{index:02d}",
                    "title": "标题" * 200,
                    "phenomenon": "故障现象" * 800,
                    "causes": ["原因" * 300],
                    "troubleshooting": ["排查步骤" * 200],
                    "solutions": ["解决方案" * 200],
                    "commands": ["show running-config"],
                }
            )
            for index in range(1, 4)
        ]
        history = [
            {"role": "user", "content": "旧问题" * 500},
            {"role": "assistant", "content": "旧回答" * 500},
        ]
        messages = build_assistant_messages(
            "当前问题" * 200,
            hits,
            history,
            max_input_chars=4_000,
        )
        self.assertLessEqual(
            sum(len(item["content"]) for item in messages), 4_000
        )
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[-1]["role"], "user")

    def test_diagnosis_messages_include_ranking_and_fixed_sections(self) -> None:
        hits = [
            SimpleNamespace(
                score=0.4321 - (index - 1) * 0.01,
                matched_terms=["NAT", "默认路由"],
                case={
                    "id": f"INET-{index:02d}",
                    "title": f"出口案例 {index}",
                    "phenomenon": "内网正常但无法访问互联网",
                    "causes": ["NAT 配置错误", "默认路由缺失"],
                    "troubleshooting": ["检查默认路由", "检查 NAT"],
                    "solutions": ["修正默认路由"],
                    "commands": ["show ip route"],
                },
            )
            for index in range(1, 5)
        ]
        messages = build_diagnosis_messages(
            "能上内网不能上网，怀疑 NAT",
            hits,
            max_input_chars=4_000,
        )
        self.assertEqual([item["role"] for item in messages], ["system", "user"])
        system = messages[0]["content"]
        self.assertIn("[INET-01]", system)
        self.assertIn("[INET-03]", system)
        self.assertNotIn("[INET-04]", system)
        self.assertIn("综合相似度：0.432", system)
        self.assertIn("命中术语：NAT、默认路由", system)
        self.assertIn("## 初步研判", system)
        self.assertIn("## 鉴别诊断与排除", system)
        self.assertIn("## 变更风险与回退", system)
        self.assertIn("第一行必须以", system)
        self.assertIn("至少 2 个可能方向", system)
        self.assertIn("六个 Markdown 标题", messages[1]["content"])
        self.assertIn("判断结果：", system)
        self.assertIn("来源：知识库案例", system)
        self.assertIn("来源：厂商配置资料", system)
        self.assertLessEqual(
            sum(len(item["content"]) for item in messages), 4_000
        )
        with self.assertRaises(ValueError):
            build_diagnosis_messages("故障", hits, max_input_chars=2_999)

    def test_diagnosis_context_stays_within_small_input_budget(self) -> None:
        hits = [
            SimpleNamespace(
                score=0.4,
                matched_terms=["网关"],
                case={
                    "id": f"BIG-{index:02d}",
                    "title": "标题" * 200,
                    "phenomenon": "故障现象" * 800,
                    "causes": ["原因" * 300],
                    "troubleshooting": ["步骤" * 200],
                    "solutions": ["方案" * 200],
                    "commands": ["show running-config"],
                },
            )
            for index in range(1, 4)
        ]
        messages = build_diagnosis_messages(
            "网关故障" * 500,
            hits,
            max_input_chars=3_000,
        )
        self.assertLessEqual(
            sum(len(item["content"]) for item in messages), 3_000
        )
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[1]["role"], "user")


if __name__ == "__main__":
    unittest.main(verbosity=2)
