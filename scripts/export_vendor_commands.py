# -*- coding: utf-8 -*-
"""导出厂商命令元数据，供论文附录、审计和后续接口使用。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from vendor_commands import (  # noqa: E402
    collect_vendor_commands,
    command_catalog_summary,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "vendor_commands.json",
    )
    args = parser.parse_args()
    entries = collect_vendor_commands()
    payload = {
        "summary": command_catalog_summary(entries),
        "commands": [item.to_dict() for item in entries],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
