# -*- coding: utf-8 -*-
"""检查专家标注和用户实验是否达到试运行分析门槛。"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from expert_queries import ExpertQueryError  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from pilot_readiness import evaluate_pilot_readiness  # noqa: E402
from user_study import UserStudyError  # noqa: E402


def _read_csv(path: Path) -> list[dict[str, object]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--expert-csv",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "expert_queries.csv",
    )
    parser.add_argument(
        "--user-csv",
        type=Path,
        default=PROJECT_DIR / "evaluation" / "user_study.csv",
    )
    parser.add_argument("--min-expert-queries", type=int, default=100)
    parser.add_argument("--min-experts", type=int, default=3)
    parser.add_argument("--min-participants", type=int, default=12)
    args = parser.parse_args()
    missing = [
        str(path)
        for path in (args.expert_csv, args.user_csv)
        if not path.exists()
    ]
    if missing:
        print(
            json.dumps(
                {
                    "ready": False,
                    "blockers": [
                        "缺少数据文件：" + "、".join(missing)
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1
    try:
        report = evaluate_pilot_readiness(
            _read_csv(args.expert_csv),
            _read_csv(args.user_csv),
            {
                str(case["id"])
                for case in load_knowledge_base().iter_cases()
            },
            min_expert_queries=args.min_expert_queries,
            min_experts=args.min_experts,
            min_user_participants=args.min_participants,
        )
    except (ExpertQueryError, UserStudyError, ValueError) as exc:
        print(f"检查失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
