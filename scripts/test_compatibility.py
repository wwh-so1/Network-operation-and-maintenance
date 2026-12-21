# -*- coding: utf-8 -*-
"""Python 3.11+ 语法、跨平台路径和依赖锁定兼容测试。"""

from __future__ import annotations

import ast
import argparse
import re
import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
systems_dir = PROJECT_DIR / "scripts"
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(systems_dir))

from scripts.start_console import (  # noqa: E402
    MINIMUM_PYTHON,
    REQUIRED_IMPORTS,
    lock_file_name,
    python_supported,
    validate_port,
    venv_directory,
    venv_python_path,
)


class CompatibilityTests(unittest.TestCase):
    def test_minimum_python_and_lock_selection(self) -> None:
        self.assertEqual(MINIMUM_PYTHON, (3, 11))
        self.assertTrue(python_supported((3, 11, 9)))
        self.assertTrue(python_supported((3, 12, 0)))
        self.assertFalse(python_supported((3, 10, 14)))
        self.assertEqual(lock_file_name((3, 11, 9)), "requirements-py311.lock")
        self.assertEqual(lock_file_name((3, 12, 0)), "requirements.lock")
        self.assertEqual(lock_file_name((3, 15, 2)), "requirements.lock")

    def test_venv_paths_are_platform_specific(self) -> None:
        root = Path("project")
        self.assertEqual(
            venv_python_path(root / ".venv-311", platform_name="nt"),
            root / ".venv-311" / "Scripts" / "python.exe",
        )
        self.assertEqual(
            venv_python_path(root / ".venv-311", platform_name="posix"),
            root / ".venv-311" / "bin" / "python",
        )
        self.assertEqual(
            venv_directory(root, (3, 11, 9)),
            root / ".venv-311",
        )

    def test_port_validation_rejects_cross_platform_invalid_values(self) -> None:
        self.assertEqual(validate_port("8501"), 8501)
        for invalid in ("0", "65536", "abc"):
            with self.assertRaises(argparse.ArgumentTypeError):
                validate_port(invalid)

    def test_all_python_sources_parse_with_python_311_grammar(self) -> None:
        excluded = {"legacy", ".git", ".state"}
        for path in PROJECT_DIR.rglob("*.py"):
            relative = path.relative_to(PROJECT_DIR)
            if any(
                part in excluded or part.startswith(".venv")
                for part in relative.parts
            ):
                continue
            source = path.read_text(encoding="utf-8")
            try:
                ast.parse(
                    source,
                    filename=str(relative),
                    feature_version=(3, 11),
                )
            except SyntaxError as exc:
                self.fail(f"{relative} 不兼容 Python 3.11 语法：{exc}")

    def test_python311_lock_uses_compatible_scientific_versions(self) -> None:
        content = (PROJECT_DIR / "requirements-py311.lock").read_text(
            encoding="utf-8"
        )
        versions = {
            name.lower(): tuple(int(part) for part in version.split(".")[:2])
            for name, version in re.findall(
                r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9.+!_-]+)$",
                content,
                flags=re.MULTILINE,
            )
        }
        self.assertLess(versions["scikit-learn"], (1, 10))
        self.assertLess(versions["numpy"], (2, 5))
        self.assertLess(versions["scipy"], (1, 18))

    def test_only_scientific_packages_differ_between_lock_files(self) -> None:
        pattern = re.compile(
            r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9.+!_-]+)$",
            re.MULTILINE,
        )

        def versions(name: str) -> dict[str, str]:
            return {
                re.sub(r"[-_.]+", "-", package).lower(): version
                for package, version in pattern.findall(
                    (PROJECT_DIR / name).read_text(encoding="utf-8")
                )
            }

        main_versions = versions("requirements.lock")
        py311_versions = versions("requirements-py311.lock")
        differences = {
            package
            for package in set(main_versions) | set(py311_versions)
            if main_versions.get(package) != py311_versions.get(package)
        }
        self.assertEqual(
            differences,
            {"numpy", "scikit-learn", "scipy"},
        )

    def test_cross_platform_launchers_and_docs_use_python311_baseline(self) -> None:
        self.assertTrue((PROJECT_DIR / "scripts" / "start_console.py").exists())
        self.assertTrue((PROJECT_DIR / "scripts" / "start_console.sh").exists())
        powershell = (PROJECT_DIR / "scripts" / "start_console.ps1").read_text(
            encoding="utf-8-sig"
        )
        self.assertIn("3.11", powershell)
        self.assertIn("requirements-py311.lock", powershell)
        self.assertIn('".venv-"', powershell)
        self.assertIn("starlette", REQUIRED_IMPORTS)
        self.assertIn("uvicorn", REQUIRED_IMPORTS)
        self.assertIn("starlette,uvicorn", powershell)


if __name__ == "__main__":
    unittest.main(verbosity=2)
