# -*- coding: utf-8 -*-
"""状态数据库备份、统计与保留策略命令行工具。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_DIR))

from usage_store import UsageStore, UsageStoreError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="管理控制台服务端状态数据库")
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup = subparsers.add_parser("backup", help="生成一致性备份")
    backup.add_argument("--output", type=Path, default=PROJECT_DIR / "console-backup.sqlite3")
    prune = subparsers.add_parser("prune", help="清理过期记录和多余未发布版本")
    prune.add_argument("--audit-days", type=int, default=365)
    prune.add_argument("--feedback-days", type=int, default=365)
    prune.add_argument("--keep-unpublished", type=int, default=50)
    prune.add_argument("--model-usage-days", type=int, default=90)
    prune.add_argument("--verification-days", type=int, default=365)
    prune.add_argument("--performance-days", type=int, default=30)
    subparsers.add_parser("stats", help="查看数据库记录数量和版本占用")
    args = parser.parse_args()

    try:
        store = UsageStore()
        if args.command == "backup":
            content = store.backup_database()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(content)
            print(f"备份已写入：{args.output.resolve()}（{len(content)} 字节）")
        elif args.command == "prune":
            removed = store.prune_inactive_data(
                audit_days=args.audit_days,
                feedback_days=args.feedback_days,
                keep_unpublished_versions=args.keep_unpublished,
                model_usage_days=args.model_usage_days,
                verification_days=args.verification_days,
                performance_days=args.performance_days,
            )
            print("已清理：" + "，".join(f"{key}={value}" for key, value in removed.items()))
        else:
            stats = store.state_stats()
            print("状态数据库统计：")
            for key, value in stats.items():
                print(f"  {key} = {value}")
    except (UsageStoreError, OSError) as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
