# -*- coding: utf-8 -*-
"""分析用户实验 CSV，输出条件指标和配对比较。"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from user_study import UserStudyError, analyze_user_study  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "user_study.csv",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        with args.input.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        report = analyze_user_study(rows)
    except (OSError, UserStudyError, ValueError) as exc:
        print(f"分析失败：{exc}", file=sys.stderr)
        return 2
    content = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content + "\n", encoding="utf-8")
        print(f"用户实验分析已写入：{args.output}")
    else:
        print(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
