# -*- coding: utf-8 -*-
"""远程访问保护配置测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from access_control import (  # noqa: E402
    configured_access_password,
    requires_access_gate,
)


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
