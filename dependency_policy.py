# -*- coding: utf-8 -*-
"""依赖声明一致性检查。"""

from __future__ import annotations

import re
from collections.abc import Mapping

_NAME = re.compile(r"^([A-Za-z0-9_.-]+)")
_EXACT = re.compile(
    r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9][A-Za-z0-9.+!_-]*)$"
)


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _logical_lines(content: str) -> list[str]:
    lines: list[str] = []
    for raw in content.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            lines.append(line)
    return lines


def validate_dependency_files(
    files: Mapping[str, str],
) -> list[str]:
    """返回 requirements、lock 与 Dockerfile 的一致性问题。"""
    required = (
        "requirements.txt",
        "requirements.lock",
        "requirements-py311.lock",
        "Dockerfile",
    )
    missing = [name for name in required if name not in files]
    if missing:
        return [f"缺少依赖文件：{name}" for name in missing]
    errors: list[str] = []
    direct_names: set[str] = set()
    for line in _logical_lines(files["requirements.txt"]):
        match = _NAME.match(line)
        if not match:
            errors.append(f"requirements.txt 无法识别：{line}")
            continue
        name = _canonical(match.group(1))
        if name in direct_names:
            errors.append(f"requirements.txt 重复声明：{name}")
        direct_names.add(name)

    for lock_name in ("requirements.lock", "requirements-py311.lock"):
        locked_names: set[str] = set()
        for line in _logical_lines(files.get(lock_name, "")):
            match = _EXACT.match(line)
            if not match:
                errors.append(
                    f"{lock_name} 必须使用 name==version：{line}"
                )
                continue
            name = _canonical(match.group(1))
            if name in locked_names:
                errors.append(f"{lock_name} 重复锁定：{name}")
            locked_names.add(name)
        for name in sorted(direct_names - locked_names):
            errors.append(f"直接依赖未在 {lock_name} 锁定：{name}")
    dockerfile = files["Dockerfile"]
    if "requirements.lock" not in dockerfile:
        errors.append("Dockerfile 未使用 requirements.lock")
    return errors
