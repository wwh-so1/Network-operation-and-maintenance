# -*- coding: utf-8 -*-
"""跨平台时间转换工具。"""

from __future__ import annotations

from datetime import datetime, timezone


def local_datetime(timestamp: float) -> datetime:
    """先按 UTC 解析再转换本地时区，规避 Windows 负时区低时间戳缺陷。"""
    return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).astimezone()
