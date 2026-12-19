# -*- coding: utf-8 -*-
"""启动独立诊断 API 服务。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

import uvicorn  # noqa: E402


def main() -> None:
    if not (
        os.environ.get("OPS_API_KEY", "").strip()
        or os.environ.get("OPS_API_KEYS", "").strip()
    ):
        raise SystemExit("启动失败：必须设置 OPS_API_KEY 或 OPS_API_KEYS")
    uvicorn.run(
        "ops_api:create_application",
        factory=True,
        host=os.environ.get("OPS_API_HOST", "127.0.0.1"),
        port=int(os.environ.get("OPS_API_PORT", "8088")),
        log_level="info",
    )


if __name__ == "__main__":
    main()
