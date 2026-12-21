# -*- coding: utf-8 -*-
"""把厂商配置检查项转换为可审计的命令元数据。"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from vendor_knowledge import list_vendors

READ_ONLY_PREFIXES = (
    "display ",
    "show ",
    "get ",
    "diagnose ",
    "ping ",
    "tracert ",
    "traceroute ",
)
MUTATING_PATTERN = re.compile(
    r"^\s*(?:undo|shutdown|reset|delete|save|commit|reboot|"
    r"write\s+memory|clear|set|edit|configure)\b",
    re.IGNORECASE,
)
CJK_PATTERN = re.compile(r"[\u3400-\u9fff]")


@dataclass(frozen=True)
class VendorCommandMetadata:
    vendor_id: str
    vendor_name: str
    profile_key: str
    command: str
    risk: str
    execution_mode: str
    version_scope: str
    source_url: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def classify_command(command: str) -> tuple[str, str]:
    """返回风险等级和执行方式，不把自然语言或未知文本误标为命令。"""
    clean = str(command or "").strip()
    lowered = clean.casefold()
    if MUTATING_PATTERN.search(clean):
        return "change", "manual_change"
    if lowered.startswith(READ_ONLY_PREFIXES):
        return "read_only", "cli_read_only"
    if CJK_PATTERN.search(clean):
        return "not_applicable", "guidance_only"
    if clean:
        return "unknown", "unknown"
    return "unknown", "unsupported"


def collect_vendor_commands(
    vendors: list[Mapping[str, Any]] | None = None,
) -> list[VendorCommandMetadata]:
    """展开全部厂商检查项并附带版本范围和官方支持入口。"""
    catalog = vendors if vendors is not None else list(list_vendors())
    result: list[VendorCommandMetadata] = []
    for vendor in catalog:
        for profile_key, profile in sorted(vendor["profiles"].items()):
            for command in profile["checks"]:
                risk, mode = classify_command(str(command))
                result.append(
                    VendorCommandMetadata(
                        vendor_id=str(vendor["id"]),
                        vendor_name=str(vendor["name"]),
                        profile_key=str(profile_key),
                        command=str(command),
                        risk=risk,
                        execution_mode=mode,
                        version_scope=str(vendor["command_system"]),
                        source_url=str(vendor["reference_portal"]),
                    )
                )
    return result


def command_catalog_summary(
    entries: list[VendorCommandMetadata] | None = None,
) -> dict[str, object]:
    values = entries if entries is not None else collect_vendor_commands()
    by_vendor: dict[str, int] = {}
    by_risk: dict[str, int] = {}
    by_mode: dict[str, int] = {}
    for item in values:
        by_vendor[item.vendor_name] = by_vendor.get(item.vendor_name, 0) + 1
        by_risk[item.risk] = by_risk.get(item.risk, 0) + 1
        by_mode[item.execution_mode] = (
            by_mode.get(item.execution_mode, 0) + 1
        )
    return {
        "total": len(values),
        "by_vendor": by_vendor,
        "by_risk": by_risk,
        "by_execution_mode": by_mode,
        "automatic_execution_count": 0,
    }
