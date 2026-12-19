# -*- coding: utf-8 -*-
"""远程访问保护配置测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from access_control import (  # noqa: E402
    configuration_access_allowed,
    configured_auth_mode,
    configured_admin_password,
    configured_access_password,
    requires_access_gate,
    proxy_identity,
    proxy_listener_allowed,
    login_policy_keys,
    permission_granted,
    proxy_permission_granted,
)
import access_control  # noqa: E402


class AccessControlTests(unittest.TestCase):
    def test_loopback_listeners_do_not_require_login(self) -> None:
        for address in ("127.0.0.1", "localhost", "::1", "LOCALHOST"):
            self.assertFalse(requires_access_gate(address), address)
        for address in ("0.0.0.0", "::", "10.0.0.5", None, ""):
            self.assertTrue(requires_access_gate(address), address)

    def test_environment_password_precedes_secret_file(self) -> None:
        secrets = {"console": {"access_password": "secret-value"}}
        self.assertEqual(
            configured_access_password(
                {"CONSOLE_ACCESS_PASSWORD": "env-value"}, secrets
            ),
            "env-value",
        )
        self.assertEqual(
            configured_access_password({}, secrets),
            "secret-value",
        )
        self.assertEqual(configured_access_password({}, {}), "")

    def test_admin_configuration_requires_separate_remote_password(self) -> None:
        secrets = {"console": {"admin_password": "admin-secret"}}
        self.assertEqual(
            configured_admin_password(
                {"CONSOLE_ADMIN_PASSWORD": "env-admin"}, secrets
            ),
            "env-admin",
        )
        self.assertEqual(configured_admin_password({}, secrets), "admin-secret")
        self.assertTrue(
            configuration_access_allowed("127.0.0.1", "", False)
        )
        self.assertFalse(
            configuration_access_allowed("0.0.0.0", "", True)
        )
        self.assertFalse(
            configuration_access_allowed("0.0.0.0", "admin-secret", False)
        )
        self.assertTrue(
            configuration_access_allowed("0.0.0.0", "admin-secret", True)
        )

    def test_proxy_identity_and_roles_are_read_from_trusted_headers(self) -> None:
        identity = proxy_identity(
            {
                "x-auth-request-user": "alice@example.com",
                "X-Auth-Request-Groups": "network-ops, admin",
            }
        )
        self.assertEqual(identity, ("alice@example.com", {"network-ops", "admin"}))
        self.assertIsNone(proxy_identity({"x-other": "value"}))
        self.assertEqual(
            configured_auth_mode({"CONSOLE_AUTH_MODE": "proxy"}), "proxy"
        )
        self.assertEqual(
            configured_auth_mode({"CONSOLE_AUTH_MODE": "invalid"}), "auto"
        )
        self.assertTrue(proxy_listener_allowed("127.0.0.1"))
        self.assertFalse(proxy_listener_allowed("0.0.0.0"))
        self.assertTrue(proxy_listener_allowed("0.0.0.0", True))

    def test_shared_access_password_is_captured_and_cleared_immediately(self) -> None:
        state = {"console_access_password_input": "temporary-secret"}
        fake_st = SimpleNamespace(session_state=state)
        with patch.object(access_control, "st", fake_st):
            access_control._capture_and_clear_access_password()
        self.assertEqual(state["console_access_password_input"], "")
        self.assertEqual(
            state["console_access_submitted_password"],
            "temporary-secret",
        )

    def test_login_policy_isolated_by_source_with_shared_global_fallback(self) -> None:
        first_source, first_global = login_policy_keys(
            "console_access", "203.0.113.10"
        )
        repeated_source, repeated_global = login_policy_keys(
            "console_access", "203.0.113.10"
        )
        other_source, other_global = login_policy_keys(
            "console_access", "198.51.100.20"
        )
        self.assertEqual(first_source, repeated_source)
        self.assertEqual(first_global, repeated_global)
        self.assertNotEqual(first_source, other_source)
        self.assertEqual(first_global, other_global)
        self.assertNotIn("203.0.113.10", first_source)

        fake_st = SimpleNamespace(
            context=SimpleNamespace(ip_address="203.0.113.10"),
            session_state={},
        )
        with patch.object(access_control, "st", fake_st):
            self.assertEqual(access_control._login_source(), "203.0.113.10")
            fake_st.context.ip_address = ""
            fallback = access_control._login_source()
            self.assertEqual(access_control._login_source(), fallback)
            self.assertTrue(fallback.startswith("session:"))

    def test_login_source_fallback_logs_only_error_type(self) -> None:
        class BrokenContext:
            @property
            def ip_address(self):
                raise RuntimeError("sensitive-client-address")

        fake_st = SimpleNamespace(
            context=BrokenContext(),
            session_state={},
        )
        with self.assertLogs("access_control", level="DEBUG") as logs:
            with patch.object(access_control, "st", fake_st):
                source = access_control._login_source()
        output = "\n".join(logs.output)
        self.assertTrue(source.startswith("session:"))
        self.assertIn("error_type=RuntimeError", output)
        self.assertNotIn("sensitive-client-address", output)

    def test_proxy_permissions_support_separate_editor_reviewer_and_auditor_roles(
        self,
    ) -> None:
        self.assertTrue(
            proxy_permission_granted(
                "knowledge_editor",
                {"knowledge-editor"},
            )
        )
        self.assertFalse(
            proxy_permission_granted(
                "knowledge_reviewer",
                {"knowledge-editor"},
            )
        )
        self.assertTrue(
            proxy_permission_granted(
                "knowledge_reviewer",
                {"knowledge-reviewer"},
            )
        )
        self.assertTrue(
            proxy_permission_granted(
                "audit_viewer",
                {"auditor"},
            )
        )
        self.assertTrue(
            proxy_permission_granted(
                "state_admin",
                {"admin"},
            )
        )
        self.assertTrue(
            permission_granted(
                "api_admin",
                False,
                proxy_mode=True,
                groups={"api-admin"},
            )
        )
        self.assertTrue(
            permission_granted(
                "api_admin",
                True,
                proxy_mode=False,
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
