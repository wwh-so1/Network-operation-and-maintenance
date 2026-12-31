# -*- coding: utf-8 -*-
"""大模型控制台端到端测试：使用本机模拟服务，不访问外部网络。"""

from __future__ import annotations

import os
import json
import io
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from streamlit.testing.v1 import AppTest  # noqa: E402
from PIL import Image  # noqa: E402

from assistant_actions import _assistant_answer_markdown  # noqa: E402
from assistant_ui import _validated_web_config, model_data_notice  # noqa: E402
from model_api import ModelConfig, ModelConfigurationError  # noqa: E402
from scripts.test_model_api import LocalModelHandler  # noqa: E402
from usage_store import UsageStore  # noqa: E402

MODEL_ENV_KEYS = (
    "LLM_PROVIDER",
    "LLM_API_URL",
    "LLM_MODEL",
    "LLM_VISION_MODEL",
    "LLM_API_KEY",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_TOKENS",
    "LLM_TEMPERATURE",
    "LLM_MAX_REQUESTS_PER_HOUR",
    "LLM_ALLOW_INSECURE_HTTP",
    "LLM_MAX_INPUT_CHARS",
    "LLM_MAX_RETRIES",
    "LLM_TOTAL_TIMEOUT_SECONDS",
    "LLM_DAILY_TOKEN_LIMIT",
    "LLM_INPUT_COST_PER_MILLION",
    "LLM_OUTPUT_COST_PER_MILLION",
    "LLM_COST_CURRENCY",
    "LLM_AUTH_MODE",
    "LLM_ALLOWED_HOSTS",
    "LLM_ALLOWED_CIDRS",
    "LLM_BLOCK_PRIVATE_ADDRESSES",
)


class AssistantUITests(unittest.TestCase):
    def test_assistant_answer_markdown_preserves_question_and_sources(
        self,
    ) -> None:
        content = _assistant_answer_markdown(
            "能上内网不能上网",
            {
                "content": "**判断结果：** 优先检查 [INET-01]。",
                "model": "本地知识库",
                "answer_mode": "standard",
                "references": ["INET-01", "WLAN-05"],
                "citation_check": {
                    "valid": ["INET-01"],
                    "invalid": [],
                },
                "duration_ms": 1500,
            },
        )
        self.assertIn("# 智能故障诊断回答", content)
        self.assertIn("原始问题：能上内网不能上网", content)
        self.assertIn("回答模型：本地知识库", content)
        self.assertIn("回答方式：标准分析", content)
        self.assertIn("参考案例：INET-01、WLAN-05", content)
        self.assertIn("引用核验通过：INET-01", content)
        self.assertIn("生成耗时：1.5 秒", content)
        self.assertIn("## 回答正文", content)

    def test_model_data_notice_names_destination_without_exposing_key(
        self,
    ) -> None:
        config = ModelConfig(
            api_url="https://model.example/v1/chat/completions",
            model="demo",
            api_key="do-not-show",
        )
        notice = model_data_notice(config)
        self.assertIn("model.example", notice)
        self.assertIn("截图", notice)
        self.assertNotIn("do-not-show", notice)
        self.assertEqual(model_data_notice(ModelConfig()), "")

    def test_key_is_never_carried_to_a_different_origin(self) -> None:
        current = ModelConfig(
            api_url="https://a.example/v1/chat/completions",
            model="model-a",
            api_key="key-a",
        )
        with self.assertRaises(ModelConfigurationError):
            _validated_web_config(
                current,
                "https://b.example/v1/chat/completions",
                "model-b",
                "",
                False,
            )
        same_origin = _validated_web_config(
            current,
            "https://a.example/v1/chat/completions",
            "model-b",
            "",
            False,
            "vision-model",
        )
        self.assertEqual(same_origin.api_key, "key-a")
        self.assertEqual(same_origin.vision_model, "vision-model")
        budgeted = _validated_web_config(
            current,
            current.api_url,
            current.model,
            "",
            False,
            "vision-model",
            120_000,
            2.5,
            8.0,
            "usd",
        )
        self.assertEqual(budgeted.daily_token_limit, 120_000)
        self.assertEqual(budgeted.input_cost_per_million, 2.5)
        self.assertEqual(budgeted.output_cost_per_million, 8.0)
        self.assertEqual(budgeted.cost_currency, "USD")
        no_auth_new_origin = _validated_web_config(
            current,
            "http://127.0.0.1:11434/v1/chat/completions",
            "local-model",
            "",
            True,
        )
        self.assertEqual(no_auth_new_origin.api_key, "")
        native = _validated_web_config(
            current,
            "https://api.anthropic.com/v1/messages",
            "claude-test",
            "anthropic-key",
            False,
            provider_id="anthropic",
        )
        self.assertEqual(native.provider, "anthropic")
        self.assertEqual(native.protocol, "anthropic_messages")
        self.assertEqual(native.auth_mode, "api-key")

    def test_provider_picker_fills_defaults_and_accepts_custom_model(self):
        self.at.run()
        self.at.selectbox(key="model_settings_provider").set_value("deepseek")
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertEqual(
            self.at.selectbox(key="model_settings_provider").value,
            "deepseek",
        )
        self.assertEqual(
            self.at.text_input(key="model_settings_url").value,
            "https://api.deepseek.com/chat/completions",
        )
        self.assertEqual(
            self.at.selectbox(key="model_settings_auth_mode").value,
            "Bearer Authorization",
        )
        model_select = self.at.selectbox(
            key="model_settings_model_select"
        )
        self.assertEqual(model_select.value, "deepseek-chat")
        custom_model = self.at.text_input(
            key="model_settings_model_custom"
        )
        self.assertEqual(custom_model.value, "")
        custom_model.set_value("deepseek-future-model")
        self.at.text_input(key="model_settings_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        )
        save = next(
            button for button in self.at.button if button.label == "保存配置"
        )
        save.click()
        self.at.run()
        self.assertFalse(self.at.exception)
        self.assertEqual(
            self.at.session_state["model_session_config"].model,
            "deepseek-future-model",
        )

    def test_full_model_settings_provider_switch_updates_preset(self):
        self.at.run()
        self.at.selectbox(key="model_settings_provider").set_value("deepseek")
        self.at.run()
        self.assertEqual(
            self.at.selectbox(key="model_settings_model_select").value,
            "deepseek-chat",
        )
        self.assertEqual(
            self.at.text_input(key="model_settings_url").value,
            "https://api.deepseek.com/chat/completions",
        )

        self.at.selectbox(key="model_settings_provider").set_value("openai")
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertEqual(
            self.at.selectbox(key="model_settings_provider").value,
            "openai",
        )
        self.assertEqual(
            self.at.selectbox(key="model_settings_model_select").value,
            "gpt-4.1-mini",
        )
        self.assertEqual(
            self.at.text_input(key="model_settings_url").value,
            "https://api.openai.com/v1/chat/completions",
        )

    def test_quick_model_setup_enables_provider_from_dialog(self):
        self.at.run()
        self.at.selectbox(key="quick_model_provider").set_value("deepseek")
        self.at.run()
        self.at.text_input(key="quick_model_api_key").set_value(
            "quick-deepseek-key"
        )
        save = next(
            button
            for button in self.at.button
            if button.label == "保存并启用"
        )
        save.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        config = self.at.session_state["model_session_config"]
        self.assertEqual(config.provider, "deepseek")
        self.assertEqual(config.model, "deepseek-chat")
        self.assertEqual(
            config.api_url,
            "https://api.deepseek.com/chat/completions",
        )
        self.assertEqual(config.api_key, "quick-deepseek-key")
        self.assertEqual(config.auth_mode, "bearer")
        self.assertEqual(
            self.at.text_input(key="quick_model_api_key").value,
            "",
        )
        self.assertEqual(
            self.at.selectbox(key="assistant_dialog_model").value,
            "deepseek-chat",
        )
        self.assertEqual(
            self.at.selectbox(key="quick_model_provider").value,
            "deepseek",
        )

    def test_quick_model_provider_switch_resets_common_model(self):
        self.at.run()
        self.at.selectbox(key="quick_model_provider").set_value("deepseek")
        self.at.run()
        self.assertEqual(
            self.at.selectbox(key="quick_model_choice_deepseek").value,
            "deepseek-chat",
        )

        self.at.selectbox(key="quick_model_provider").set_value("openai")
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertEqual(
            self.at.selectbox(key="quick_model_provider").value,
            "openai",
        )
        self.assertEqual(
            self.at.selectbox(key="quick_model_choice_openai").value,
            "gpt-4.1-mini",
        )
        self.assertEqual(
            self.at.session_state["quick_model_form_provider"],
            "openai",
        )

    def test_quick_model_setup_rejects_incomplete_custom_endpoint(self):
        self.at.run()
        self.at.text_input(key="quick_model_api_key").set_value(
            "temporary-key"
        )
        save = next(
            button
            for button in self.at.button
            if button.label == "保存并启用"
        )
        save.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertNotIn("model_session_config", self.at.session_state)
        errors = "\n".join(element.value for element in self.at.error)
        self.assertIn("模型接口地址", errors)
        self.assertIn("模型名称", errors)

    def test_quick_model_setup_can_save_and_test_local_connection(self):
        self.at.run()
        self.at.text_input(key="quick_model_name").set_value(
            "quick-local-model"
        )
        self.at.text_input(key="quick_model_api_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        )
        self.at.text_input(key="quick_model_api_key").set_value(
            "quick-local-key"
        )
        test = next(
            button
            for button in self.at.button
            if button.label == "保存并测试"
        )
        test.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        config = self.at.session_state["model_session_config"]
        self.assertEqual(config.model, "quick-local-model")
        self.assertEqual(config.api_key, "quick-local-key")
        self.assertEqual(len(self.server.requests), 1)
        request = self.server.requests[0]
        self.assertEqual(request["body"]["model"], "quick-local-model")
        self.assertEqual(
            request["headers"]["Authorization"],
            "Bearer quick-local-key",
        )
        self.assertEqual(
            self.at.text_input(key="quick_model_api_key").value,
            "",
        )
        success = "\n".join(
            element.value for element in self.at.success
        )
        self.assertIn("连接测试成功", success)
        self.assertIn("quick-local-model", success)

    @classmethod
    def setUpClass(cls) -> None:
        cls.saved_env = {key: os.environ.get(key) for key in MODEL_ENV_KEYS}
        cls.saved_state_db = os.environ.get("CONSOLE_STATE_DB")
        cls.state_dir = tempfile.TemporaryDirectory()
        os.environ["CONSOLE_STATE_DB"] = str(
            Path(cls.state_dir.name) / "console-test.sqlite3"
        )
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalModelHandler)
        cls.server.requests = []
        cls.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "请先确认 NAT 策略与出口地址，再逐段验证连通性。",
                    }
                }
            ]
        }
        cls.server.response_status = 200
        cls.server.response_raw = None
        cls.server.response_content_type = "application/json"
        cls.server.response_sequence = []
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        for key, value in cls.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if cls.saved_state_db is None:
            os.environ.pop("CONSOLE_STATE_DB", None)
        else:
            os.environ["CONSOLE_STATE_DB"] = cls.saved_state_db
        cls.state_dir.cleanup()

    def setUp(self) -> None:
        for key in MODEL_ENV_KEYS:
            os.environ.pop(key, None)
        for suffix in ("", "-wal", "-shm"):
            Path(os.environ["CONSOLE_STATE_DB"] + suffix).unlink(missing_ok=True)
        self.server.requests.clear()
        self.server.response_status = 200
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "请先确认 NAT 策略与出口地址，再逐段验证连通性。",
                    }
                }
            ]
        }
        self.server.response_raw = None
        self.server.response_content_type = "application/json"
        self.server.response_sequence = []
        self.at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=120)

    def test_missing_configuration_keeps_local_diagnosis_available(self) -> None:
        self.at.run()
        self.assertFalse(self.at.exception)
        field = self.at.text_area(key="assistant_question")
        self.assertFalse(field.disabled)
        self.assertEqual(field.placeholder, "随心意输入")
        submit = self.at.button(key="assistant_submit")
        self.assertFalse(submit.disabled)
        self.assertEqual(
            self.at.selectbox(key="assistant_mode_selector").value,
            "标准分析",
        )
        welcome_markup = "\n".join(
            element.value for element in self.at.markdown
        )
        self.assertIn("assistant-welcome-title", welcome_markup)
        self.assertIn("你想让我们在", welcome_markup)
        self.assertNotIn("assistant-welcome-mark", welcome_markup)
        self.assertNotIn("assistant-context-strip", welcome_markup)
        self.assertNotIn("此计算机", welcome_markup)
        self.assertIn("运维手册", welcome_markup)
        image_uploader = next(
            item
            for item in self.at.get("file_uploader")
            if item.label == "添加故障截图（可选）"
        )
        self.assertTrue(image_uploader.disabled)
        notices = "\n".join(
            element.value
            for element in [
                *self.at.info,
                *self.at.warning,
                *self.at.caption,
            ]
        )
        self.assertIn("模型接口地址", notices)
        self.assertIn("模型名称", notices)
        self.assertIn("当前使用本地知识库诊断", notices)
        self.assertNotIn("LLM_API_URL", notices)

    def test_question_retrieves_case_and_renders_model_reply(self) -> None:
        self.at.run()
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
                ),
                "LLM_MODEL": "ui-test-model",
                "LLM_API_KEY": "ui-secret-not-for-browser",
                "LLM_MAX_REQUESTS_PER_HOUR": "1",
            }
        )
        events = [
            {"choices": [{"delta": {"content": "请先确认 NAT 策略"}}]},
            {"choices": [{"delta": {"content": "与出口地址，再逐段验证连通性。"}}]},
        ]
        self.server.response_content_type = "text/event-stream; charset=utf-8"
        self.server.response_raw = (
            "".join(
                "data: "
                + json.dumps(event, ensure_ascii=False)
                + "\n\n"
                for event in events
            )
            + "data: [DONE]\n\n"
        ).encode("utf-8")
        self.at.run()

        mode = self.at.selectbox(key="assistant_mode_selector")
        mode.set_value("深入排障")
        self.at.text_area(key="assistant_question").set_value(
            "能上内网不能上网，NAT可能有问题，请帮我排查"
        )
        submit = self.at.button(key="assistant_submit")
        submit.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        page_text = "\n".join(element.value for element in self.at.markdown)
        captions = "\n".join(element.value for element in self.at.caption)
        self.assertIn("请先确认 NAT 策略与出口地址", page_text)
        self.assertIn("INET-01", captions)
        self.assertIn("本地鉴别补充（来源：本地知识库候选）", page_text)
        self.assertIn("WLAN-05", page_text)
        self.assertIn("参考资料 3 条", captions)
        self.assertIn("模型未标注案例编号", captions)
        self.assertNotIn("本次参考资料", captions)
        self.assertNotIn("ui-secret-not-for-browser", page_text + captions)
        self.assertEqual(len(self.server.requests), 1)
        sent_context = self.server.requests[0]["body"]["messages"][0]["content"]
        self.assertIn("[INET-01]", sent_context)
        self.assertIn("深入排障模式", sent_context)
        self.assertEqual(
            self.server.requests[0]["headers"]["Authorization"],
            "Bearer ui-secret-not-for-browser",
        )
        self.assertFalse(self.at.text_area(key="assistant_question").disabled)
        warnings = "\n".join(element.value for element in self.at.warning)
        self.assertIn("模型调用额度已用完", warnings)

        assistant_message = self.at.session_state["assistant_messages"][-1]
        self.assertIn("attempts", assistant_message)
        self.at.button(
            key=f"assistant_helpful_{assistant_message['message_id']}"
        ).click()
        self.at.run()
        summary = UsageStore().feedback_summary()
        self.assertEqual(summary, {"total": 1, "helpful": 1})
        self.assertEqual(
            self.at.session_state["assistant_feedback"][
                assistant_message["message_id"]
            ],
            True,
        )

        self.at.text_input(key="model_settings_model").set_value("other-model")
        self.at.text_input(key="model_settings_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        )
        save = next(button for button in self.at.button if button.label == "保存配置")
        save.click()
        self.at.run()
        self.assertEqual(self.at.session_state["assistant_messages"], [])
        success = "\n".join(element.value for element in self.at.success)
        self.assertIn("已清空旧模型对话", success)

    def test_dialog_model_switch_clears_context_and_changes_request(self):
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "先核对网关与出口策略。",
                    }
                }
            ]
        }
        os.environ.update(
            {
                "LLM_PROVIDER": "openai",
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}"
                    "/v1/chat/completions"
                ),
                "LLM_MODEL": "configured-model",
                "LLM_MAX_REQUESTS_PER_HOUR": "5",
            }
        )
        self.at.run()
        rendered_captions = "\n".join(
            element.value for element in self.at.caption
        )
        self.assertIn("数据外发提示", rendered_captions)
        self.assertIn("127.0.0.1", rendered_captions)
        model_select = self.at.selectbox(key="assistant_dialog_model")
        self.assertEqual(
            model_select.options,
            [
                "configured-model",
                "gpt-4.1-mini",
                "gpt-4.1",
                "gpt-4o-mini",
            ],
        )
        self.at.text_area(key="assistant_question").set_value(
            "内网正常但无法上网"
        )
        self.at.button(key="assistant_submit").click()
        self.at.run()
        self.assertEqual(
            self.server.requests[0]["body"]["model"],
            "configured-model",
        )
        self.assertEqual(
            len(self.at.session_state["assistant_messages"]),
            2,
        )

        self.at.selectbox(key="assistant_dialog_model").set_value("gpt-4.1")
        self.at.run()
        self.assertFalse(self.at.exception)
        self.assertEqual(self.at.session_state["assistant_messages"], [])
        self.assertEqual(
            self.at.session_state["assistant_dialog_model"],
            "gpt-4.1",
        )

        self.at.text_area(key="assistant_question").set_value(
            "继续排查出口策略"
        )
        self.at.button(key="assistant_submit").click()
        self.at.run()
        self.assertEqual(
            self.server.requests[1]["body"]["model"],
            "gpt-4.1",
        )
        self.assertEqual(
            self.at.session_state["assistant_messages"][-1]["model"],
            "gpt-4.1",
        )

    def test_web_form_configures_model_without_echoing_key(self) -> None:
        self.at.run()
        self.at.text_input(key="model_settings_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        )
        self.at.text_input(key="model_settings_model").set_value("browser-model")
        self.at.text_input(key="model_settings_key").set_value("browser-secret-key")
        save_and_test = next(
            button for button in self.at.button if button.label == "保存并测试文字"
        )
        save_and_test.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertFalse(self.at.text_area(key="assistant_question").disabled)
        self.assertTrue(self.at.text_input(key="model_settings_key").value == "")
        success = "\n".join(element.value for element in self.at.success)
        self.assertIn("接口测试成功", success)
        self.assertIn("模型：browser-model", success)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(
            self.server.requests[0]["headers"]["Authorization"],
            "Bearer browser-secret-key",
        )
        test_button = next(
            button for button in self.at.button if button.label == "保存并测试文字"
        )
        self.assertTrue(test_button.disabled)
        captions = "\n".join(element.value for element in self.at.caption)
        self.assertIn("距离上次连接测试不足 60 秒", captions)
        visible_text = "\n".join(element.value for element in self.at.markdown)
        self.assertNotIn("browser-secret-key", visible_text)

        self.at.button(key="model_settings_reset").click()
        self.at.run()
        self.assertFalse(self.at.text_area(key="assistant_question").disabled)

    def test_vision_probe_uses_vision_model_and_api_key_header(self):
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "视觉连接成功",
                    }
                }
            ]
        }
        self.at.run()
        self.at.text_input(key="model_settings_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1"
        )
        self.at.text_input(key="model_settings_model").set_value("text-model")
        self.at.text_input(key="model_settings_vision_model").set_value(
            "vision-model"
        )
        self.at.selectbox(key="model_settings_auth_mode").set_value(
            "api-key 请求头"
        )
        self.at.text_input(key="model_settings_key").set_value("vision-api-key")
        vision_test = next(
            button
            for button in self.at.button
            if button.label == "保存并测试图像"
        )
        vision_test.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertEqual(len(self.server.requests), 1)
        request = self.server.requests[0]
        self.assertEqual(request["body"]["model"], "vision-model")
        headers = {
            key.lower(): value
            for key, value in request["headers"].items()
        }
        self.assertEqual(headers["api-key"], "vision-api-key")
        self.assertNotIn("authorization", headers)
        content = request["body"]["messages"][0]["content"]
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(
            content[1]["image_url"]["url"].startswith(
                "data:image/png;base64,"
            )
        )
        success = "\n".join(item.value for item in self.at.success)
        self.assertIn("视觉模型接口测试成功", success)

    def test_image_only_question_sends_multimodal_payload_and_keeps_preview(self):
        image_buffer = io.BytesIO()
        Image.new("RGBA", (800, 600), (255, 255, 255, 255)).save(
            image_buffer, format="PNG"
        )
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "截图显示接口状态为 down，请先核对端口与 VLAN。",
                    }
                }
            ]
        }
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
                ),
                "LLM_MODEL": "text-ui-model",
                "LLM_VISION_MODEL": "vision-ui-model",
                "LLM_MAX_REQUESTS_PER_HOUR": "5",
            }
        )
        self.at.run()
        uploader = next(
            item
            for item in self.at.get("file_uploader")
            if item.label == "添加故障截图（可选）"
        )
        self.assertFalse(uploader.disabled)
        uploader.upload(
            "fault-screen.png",
            image_buffer.getvalue(),
            "image/png",
        )
        submit = self.at.button(key="assistant_submit")
        submit.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        page_text = "\n".join(item.value for item in self.at.markdown)
        self.assertIn("截图显示接口状态为 down", page_text)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(
            self.server.requests[0]["body"]["model"], "vision-ui-model"
        )
        content = self.server.requests[0]["body"]["messages"][-1]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertIn("请识别图片中的故障内容", content[0]["text"])
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(
            content[1]["image_url"]["url"].startswith(
                "data:image/png;base64,"
            )
        )
        history = self.at.session_state["assistant_messages"]
        user_message = history[-2]
        self.assertEqual(user_message["role"], "user")
        self.assertEqual(
            user_message["attachments"][0]["filename"], "fault-screen.png"
        )
        self.assertEqual(
            self.server.requests[0]["body"]["messages"][0]["content"].count(
                "图片分析规则"
            ),
            1,
        )
        self.assertIn("preview", user_message["attachments"][0])
        self.assertNotIn("content", user_message["attachments"][0])
        self.assertEqual(
            self.at.session_state["assistant_pending_images"], []
        )
        self.assertEqual(
            self.at.session_state["assistant_pending_mode"], "standard"
        )

    def test_followup_action_reuses_context_with_new_answer_mode(self):
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "请先检查网关与出口策略。",
                    }
                }
            ]
        }
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
                ),
                "LLM_MODEL": "followup-model",
                "LLM_MAX_REQUESTS_PER_HOUR": "5",
            }
        )
        self.at.run()
        self.at.text_area(key="assistant_question").set_value(
            "内网正常但无法上网，怎么排查？"
        )
        submit = self.at.button(key="assistant_submit")
        submit.click()
        self.at.run()
        assistant = self.at.session_state["assistant_messages"][-1]
        followup_button = self.at.button(
            key=f"assistant_followup_deep_{assistant['message_id']}"
        )
        followup_button.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        self.assertEqual(len(self.server.requests), 2)
        second_system = self.server.requests[1]["body"]["messages"][0]["content"]
        self.assertIn("深入排障模式", second_system)
        self.assertIn("本地候选排名：第 1 名", second_system)
        self.assertIn("综合相似度", second_system)
        messages = self.at.session_state["assistant_messages"]
        self.assertEqual(len(messages), 4)
        self.assertEqual(messages[-1]["answer_mode"], "deep")
        self.assertEqual(
            [item["id"] for item in messages[-3]["matches"]],
            [item["id"] for item in messages[-1]["matches"]],
        )

    def test_model_failure_falls_back_to_local_diagnosis_in_same_thread(self):
        self.server.response_status = 503
        self.server.response_payload = {
            "error": {"message": "模拟模型服务不可用"}
        }
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
                ),
                "LLM_MODEL": "unstable-model",
                "LLM_MAX_REQUESTS_PER_HOUR": "5",
                "LLM_MAX_RETRIES": "0",
            }
        )
        self.at.run()
        self.at.text_area(key="assistant_question").set_value(
            "能上内网不能上网，NAT可能有问题"
        )
        self.at.button(key="assistant_submit").click()
        self.at.run()

        self.assertFalse(self.at.exception)
        assistant = self.at.session_state["assistant_messages"][-1]
        self.assertTrue(assistant["local_only"])
        self.assertEqual(assistant["model"], "本地知识库")
        self.assertIn("INET-01", [match["id"] for match in assistant["matches"]])
        self.assertIn("大模型调用失败", assistant["content"])
        self.assertIn("本地诊断结果", assistant["content"])

    def test_daily_token_budget_degrades_to_local_without_second_call(self):
        self.server.response_payload = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "先核对出口 NAT。",
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 8,
                "completion_tokens": 4,
                "total_tokens": 12,
            },
        }
        os.environ.update(
            {
                "LLM_API_URL": (
                    f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
                ),
                "LLM_MODEL": "budget-model",
                "LLM_MAX_REQUESTS_PER_HOUR": "5",
                "LLM_DAILY_TOKEN_LIMIT": "1",
            }
        )
        self.at.run()
        self.at.text_area(key="assistant_question").set_value(
            "内网正常但不能访问互联网"
        )
        self.at.button(key="assistant_submit").click()
        self.at.run()
        self.at.text_area(key="assistant_question").set_value(
            "再检查一次出口"
        )
        self.at.button(key="assistant_submit").click()
        self.at.run()

        self.assertEqual(len(self.server.requests), 1)
        assistant = self.at.session_state["assistant_messages"][-1]
        self.assertTrue(assistant["local_only"])
        self.assertIn("模型额度暂不可用", assistant["content"])
        captions = "\n".join(item.value for item in self.at.caption)
        self.assertIn("最近 24 小时输入 8、输出 4 令牌", captions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
