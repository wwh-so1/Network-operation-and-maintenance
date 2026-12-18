# -*- coding: utf-8 -*-
"""仓库凭据边界与部署文件一致性测试。"""

from __future__ import annotations

import sys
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
