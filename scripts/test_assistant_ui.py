# -*- coding: utf-8 -*-
"""大模型控制台端到端测试：使用本机模拟服务，不访问外部网络。"""

from __future__ import annotations

import os
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from streamlit.testing.v1 import AppTest  # noqa: E402

from scripts.test_model_api import LocalModelHandler  # noqa: E402

MODEL_ENV_KEYS = (
    "LLM_API_URL",
    "LLM_MODEL",
    "LLM_API_KEY",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_TOKENS",
    "LLM_TEMPERATURE",
    "LLM_MAX_REQUESTS_PER_HOUR",
    "LLM_ALLOW_INSECURE_HTTP",
)


class AssistantUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.saved_env = {key: os.environ.get(key) for key in MODEL_ENV_KEYS}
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

    def setUp(self) -> None:
        for key in MODEL_ENV_KEYS:
            os.environ.pop(key, None)
        self.server.requests.clear()
        self.server.response_raw = None
        self.server.response_content_type = "application/json"
        self.server.response_sequence = []
        self.at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=120)

    def test_missing_configuration_disables_input(self) -> None:
        self.at.run()
        self.assertFalse(self.at.exception)
        field = self.at.text_area(key="assistant_question")
        self.assertTrue(field.disabled)
        submit = next(button for button in self.at.button if button.label == "发送问题")
        self.assertTrue(submit.disabled)
        warnings = "\n".join(element.value for element in self.at.warning)
        self.assertIn("LLM_API_URL", warnings)
        self.assertIn("LLM_MODEL", warnings)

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

        self.at.text_area(key="assistant_question").set_value(
            "能上内网不能上网，NAT可能有问题，请帮我排查"
        )
        submit = next(button for button in self.at.button if button.label == "发送问题")
        submit.click()
        self.at.run()

        self.assertFalse(self.at.exception)
        page_text = "\n".join(element.value for element in self.at.markdown)
        captions = "\n".join(element.value for element in self.at.caption)
        self.assertIn("请先确认 NAT 策略与出口地址", page_text)
        self.assertIn("INET-01", captions)
        self.assertNotIn("ui-secret-not-for-browser", page_text + captions)
        self.assertEqual(len(self.server.requests), 1)
        sent_context = self.server.requests[0]["body"]["messages"][0]["content"]
        self.assertIn("[INET-01]", sent_context)
        self.assertEqual(
            self.server.requests[0]["headers"]["Authorization"],
            "Bearer ui-secret-not-for-browser",
        )
        self.assertTrue(self.at.text_area(key="assistant_question").disabled)
        warnings = "\n".join(element.value for element in self.at.warning)
        self.assertIn("模型调用额度已用完", warnings)

        self.at.text_input(key="model_settings_model").set_value("other-model")
        save = next(button for button in self.at.button if button.label == "保存配置")
        save.click()
        self.at.run()
        page_text = "\n".join(element.value for element in self.at.markdown)
        self.assertNotIn("请先确认 NAT 策略", page_text)
        success = "\n".join(element.value for element in self.at.success)
        self.assertIn("已清空旧模型对话", success)

    def test_web_form_configures_model_without_echoing_key(self) -> None:
        self.at.run()
        self.at.text_input(key="model_settings_url").set_value(
            f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions"
        )
        self.at.text_input(key="model_settings_model").set_value("browser-model")
        self.at.text_input(key="model_settings_key").set_value("browser-secret-key")
        save_and_test = next(
            button for button in self.at.button if button.label == "保存并测试"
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
            button for button in self.at.button if button.label == "保存并测试"
        )
        self.assertTrue(test_button.disabled)
        captions = "\n".join(element.value for element in self.at.caption)
        self.assertIn("距离上次连接测试不足 60 秒", captions)
        visible_text = "\n".join(element.value for element in self.at.markdown)
        self.assertNotIn("browser-secret-key", visible_text)

        self.at.button(key="model_settings_reset").click()
        self.at.run()
        self.assertTrue(self.at.text_area(key="assistant_question").disabled)


if __name__ == "__main__":
    unittest.main(verbosity=2)
