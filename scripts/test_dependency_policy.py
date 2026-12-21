# -*- coding: utf-8 -*-
"""依赖声明与锁定策略测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from dependency_policy import validate_dependency_files  # noqa: E402


class DependencyPolicyTests(unittest.TestCase):
    def test_project_requirements_are_fully_locked(self) -> None:
        files = {
            name: (PROJECT_DIR / name).read_text(encoding="utf-8")
            for name in (
                "requirements.txt",
                "requirements.lock",
                "requirements-py311.lock",
                "Dockerfile",
            )
        }
        self.assertEqual(validate_dependency_files(files), [])

    def test_missing_direct_lock_and_unpinned_entries_are_reported(self) -> None:
        errors = validate_dependency_files(
            {
                "requirements.txt": "demo>=1\nother>=2\n",
                "requirements.lock": "demo>=1\n",
                "requirements-py311.lock": "demo==1\n",
                "Dockerfile": "COPY requirements.txt .\n",
            }
        )
        output = "\n".join(errors)
        self.assertIn("必须使用 name==version", output)
        self.assertIn("直接依赖未在 requirements.lock 锁定：other", output)
        self.assertIn("直接依赖未在 requirements-py311.lock 锁定：other", output)
        self.assertIn("Dockerfile 未使用 requirements.lock", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
