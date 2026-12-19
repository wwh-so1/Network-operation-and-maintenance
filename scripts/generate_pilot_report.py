# -*- coding: utf-8 -*-
"""生成团队试运行 Markdown 汇总，供复盘和知识复审使用。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from pilot_report import build_pilot_report, render_pilot_markdown  # noqa: E402
from usage_store import UsageStore, UsageStoreError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = build_pilot_report(UsageStore(), args.days)
    except UsageStoreError as exc:
        print(f"生成失败：{exc}", file=sys.stderr)
        return 2
    content = render_pilot_markdown(report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content, encoding="utf-8")
        print(f"试运行汇总已写入：{args.output}")
    else:
        print(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
