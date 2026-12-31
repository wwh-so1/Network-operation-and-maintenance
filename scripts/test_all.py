# -*- coding: utf-8 -*-
"""顺序运行全部自动化测试，任一脚本失败即返回非零退出码。"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
TEST_SCRIPTS = [
    "test_diagnosis.py",
    "test_project_hygiene.py",
    "test_dependency_policy.py",
    "test_statistics_standards.py",
    "test_compatibility.py",
    "test_image_input.py",
    "test_device_evidence.py",
    "test_knowledge_base.py",
    "test_knowledge_editor.py",
    "test_access_control.py",
    "test_session_state.py",
    "test_usage_store.py",
    "test_load.py",
    "test_research_tools.py",
    "test_model_api.py",
    "test_vendor_knowledge.py",
    "test_hybrid_retrieval.py",
    "test_troubleshooting_wizard.py",
    "test_diagnosis_ai.py",
    "test_ops_api.py",
    "test_assistant_ui.py",
    "test_app.py",
]


def test_command(script: str, *, coverage: bool = False) -> list[str]:
    """返回单脚本测试命令；可选通过 coverage 汇总跨进程导入覆盖率。"""
    script_path = str(SCRIPT_DIR / script)
    if coverage:
        return [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "--parallel-mode",
            script_path,
        ]
    return [sys.executable, script_path]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="使用 coverage.py 运行每个测试脚本，生成并行覆盖率数据",
    )
    args = parser.parse_args(argv)
    if args.coverage:
        try:
            __import__("coverage")
        except ImportError:
            print(
                "缺少 coverage，请先安装 requirements-dev.txt。",
                file=sys.stderr,
            )
            return 2
    for script in TEST_SCRIPTS:
        print(f"\n===== {script} =====", flush=True)
        result = subprocess.run(
            test_command(script, coverage=args.coverage),
            cwd=SCRIPT_DIR.parent,
            check=False,
        )
        if result.returncode != 0:
            print(f"测试失败：{script}", file=sys.stderr)
            return result.returncode
    print(f"\n全部 {len(TEST_SCRIPTS)} 个测试脚本通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
