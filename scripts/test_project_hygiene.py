# -*- coding: utf-8 -*-
"""仓库凭据边界与部署文件一致性测试。"""

from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))


def _rules(path: str) -> set[str]:
    return {
        line.strip()
        for line in (PROJECT_DIR / path).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


class ProjectHygieneTests(unittest.TestCase):
    def test_environment_and_private_key_files_are_excluded_everywhere(self) -> None:
        required = {".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx"}
        self.assertTrue(required <= _rules(".gitignore"))
        self.assertTrue(required <= _rules(".dockerignore"))
        self.assertIn(".streamlit/secrets.toml", _rules(".gitignore"))
        self.assertIn(".streamlit/secrets.toml", _rules(".dockerignore"))

    def test_container_context_keeps_runtime_manual_download(self) -> None:
        rules = _rules(".dockerignore")
        self.assertNotIn("docs", rules)
        self.assertNotIn("docs/**", rules)
        manual = PROJECT_DIR / "docs" / "企业组网案例故障排除手册.md"
        self.assertTrue(manual.is_file())
        self.assertGreater(manual.stat().st_size, 1_000)

    def test_streamlit_upload_limit_covers_fault_screenshots(self) -> None:
        from image_input import MAX_UPLOAD_BYTES

        config = tomllib.loads(
            (PROJECT_DIR / ".streamlit" / "config.toml").read_text(
                encoding="utf-8"
            )
        )
        configured_bytes = int(config["server"]["maxUploadSize"]) * 1_000_000
        self.assertGreaterEqual(configured_bytes, MAX_UPLOAD_BYTES)

    def test_oidc_example_uses_fail_closed_security_defaults(self) -> None:
        content = (PROJECT_DIR / "compose.auth.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "--email-domain=${OAUTH2_EMAIL_DOMAIN:?请设置允许登录的邮箱域}",
            content,
        )
        self.assertIn(
            "--cookie-secure=${OAUTH2_COOKIE_SECURE:-true}",
            content,
        )
        self.assertIn("--cookie-samesite=lax", content)

    def test_test_runner_builds_optional_coverage_command(self) -> None:
        from scripts.test_all import test_command

        normal = test_command("test_app.py")
        measured = test_command("test_app.py", coverage=True)
        self.assertEqual(normal[0], sys.executable)
        self.assertTrue(normal[1].endswith("test_app.py"))
        self.assertEqual(measured[1:4], ["-m", "coverage", "run"])
        self.assertIn("--parallel-mode", measured)


if __name__ == "__main__":
    unittest.main(verbosity=2)
