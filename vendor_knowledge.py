# -*- coding: utf-8 -*-
"""主流网络与安全厂商的结构化设备配置知识包。

这里保存的是可审计的排障知识与配置核对点，不在设备上自动执行命令，也不
替代厂商针对具体型号和软件版本的正式文档。诊断引擎先匹配故障案例，再按
用户提到的厂商附加对应资料，避免厂商关键词改变原有案例排序。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_VENDOR_PATH = PROJECT_DIR / "data" / "vendor_device_profiles.json"

PROFILE_DEFINITIONS: Mapping[str, Mapping[str, Any]] = {
    "switching": {
        "title": "VLAN、Trunk 与接入端口",
        "evidence": (
            "接入端口 PVID、链路类型和所属 VLAN 与终端规划一致。",
            "Trunk 两端允许 VLAN 一致，聚合口成员状态和哈希结果一致。",
            "SVI/Vlanif/Vlan-interface 地址正确且协议状态为 Up。",
        ),
    },
    "spanning_tree": {
        "title": "生成树与二层防环",
        "evidence": (
            "根桥位置符合设计，所有聚合链路均参与生成树且无异常阻塞。",
            "边缘端口只连接终端，并已启用边缘端口与 BPDU 防护策略。",
            "拓扑变化计数、端口角色和实例映射未持续异常变化。",
        ),
    },
    "address_security": {
        "title": "ARP、MAC 与接入安全",
        "evidence": (
            "异常终端 MAC 位于预期端口，没有 MAC 漂移或伪造网关 MAC。",
            "ARP 表项类型、网关真实 MAC 与终端地址记录相互一致。",
            "DHCP Snooping、动态 ARP 检测或端口安全策略的信任关系正确。",
        ),
    },
    "dhcp": {
        "title": "DHCP、中继与地址池",
        "evidence": (
            "地址池启用、租约、排除地址与网段掩码和 VLAN 规划一致。",
            "中继接口、服务器地址及回程路由双向可达。",
            "Snooping 上联口为信任口，终端绑定记录指向实际接入端口。",
        ),
    },
    "routing": {
        "title": "路由、出口与 DNS 转发",
        "evidence": (
            "目标前缀存在且下一跳递归可达，主备路由优先级符合预期。",
            "OSPF/BGP 邻居状态、区域或自治系统及认证参数两端一致。",
            "出口 NAT、安全策略、默认路由和 DNS 转发路径相互匹配。",
        ),
    },
    "wireless": {
        "title": "无线控制器、AP 与认证",
        "evidence": (
            "AP 注册、供电、CAPWAP 隧道和软件版本处于受支持状态。",
            "SSID 到业务 VLAN、地址池、认证和访问策略的映射一致。",
            "终端信号、信道利用率、漫游记录与认证日志能够相互印证。",
        ),
    },
    "security_gateway": {
        "title": "防火墙策略、NAT 与 VPN",
        "evidence": (
            "流量命中的区域、接口、用户、应用和策略顺序可以解释会话结果。",
            "NAT 前后地址与路由方向匹配，未发生非预期代理 ARP 或回流绕行。",
            "IKE/IPsec 或 SSL VPN 协商、用户、路由、策略和日志均匹配。",
        ),
    },
    "link": {
        "title": "物理接口、光模块与转发质量",
        "evidence": (
            "接口协商速率和双工一致，CRC、错包、丢包计数随流量持续增长。",
            "光模块收发光功率、温度、电压和告警处于设备支持范围。",
            "QoS 队列、缓存、MTU/MSS 与拥塞丢弃记录可解释业务现象。",
        ),
    },
    "device": {
        "title": "设备管理、日志与高可用",
        "evidence": (
            "CPU、内存、温度、风扇、电源和关键进程持续处于正常范围。",
            "AAA、管理源限制、日志时间、NTP 与配置变更记录相互一致。",
            "双机状态、心跳、抢占、优先级和上下行链路跟踪满足设计。",
        ),
    },
}

# 一个故障分类只使用最贴近设备配置的厂商资料。服务器和办公终端类问题
# 不强行附加网络设备命令，避免给出无关操作。
CATEGORY_PROFILE_MAP: Mapping[str, str] = {
    "terminal": "switching",
    "vlan": "switching",
    "stp": "spanning_tree",
    "arp": "address_security",
    "dhcp": "dhcp",
    "dns": "routing",
    "routing": "routing",
    "wireless": "wireless",
    "firewall_vpn": "security_gateway",
    "link": "link",
    "internet": "routing",
    "device": "device",
    "security": "security_gateway",
}

REQUIRED_VENDOR_FIELDS = (
    "id",
    "name",
    "aliases",
    "model_hints",
    "platforms",
    "command_system",
    "reference_portal",
    "backup",
    "save_note",
    "change_boundaries",
    "profiles",
)
REQUIRED_PROFILE_FIELDS = ("checks", "configuration_review")


class VendorKnowledgeError(ValueError):
    """厂商配置知识包格式无效。"""


@dataclass(frozen=True)
class VendorGuidance:
    """已按故障分类选出的单厂商配置建议。"""

    vendor_id: str
    vendor_name: str
    platforms: tuple[str, ...]
    command_system: str
    reference_portal: str
    profile_key: str
    title: str
    checks: tuple[str, ...]
    configuration_review: tuple[str, ...]
    evidence: tuple[str, ...]
    backup: str
    save_note: str
    change_boundaries: tuple[str, ...]


def _text_list(value: object, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise VendorKnowledgeError(f"{label} 必须是非空字符串列表。")
    result: list[str] = []
    for item in value:
        text = str(item).strip() if isinstance(item, str) else ""
        if not text:
            raise VendorKnowledgeError(f"{label} 不能包含空值。")
        if len(text) > 1_000:
            raise VendorKnowledgeError(f"{label} 单项超过 1000 个字符。")
        result.append(text)
    return result


def validate_vendor_catalog(payload: object) -> dict[str, Any]:
    """校验并返回厂商知识包；自定义扩展时可复用于启动前检查。"""
    if not isinstance(payload, dict):
        raise VendorKnowledgeError("厂商知识包顶层必须是对象。")
    metadata = payload.get("metadata")
    vendors = payload.get("vendors")
    if not isinstance(metadata, dict) or not isinstance(vendors, list):
        raise VendorKnowledgeError("厂商知识包缺少 metadata 或 vendors。")
    if not vendors or len(vendors) > 30:
        raise VendorKnowledgeError("厂商数量必须在 1 到 30 之间。")
    seen_ids: set[str] = set()
    seen_aliases: set[str] = set()
    seen_model_hints: set[str] = set()
    required_profiles = set(PROFILE_DEFINITIONS)
    for index, vendor in enumerate(vendors, start=1):
        label = f"第 {index} 个厂商"
        if not isinstance(vendor, dict):
            raise VendorKnowledgeError(f"{label}必须是对象。")
        for field in REQUIRED_VENDOR_FIELDS:
            if field not in vendor:
                raise VendorKnowledgeError(f"{label}缺少字段：{field}")
        vendor_id = str(vendor["id"]).strip().lower()
        if not vendor_id or vendor_id in seen_ids:
            raise VendorKnowledgeError(f"厂商 id 为空或重复：{vendor_id}")
        seen_ids.add(vendor_id)
        for field in ("name", "command_system", "backup", "save_note"):
            if not isinstance(vendor[field], str) or not vendor[field].strip():
                raise VendorKnowledgeError(f"{label}的 {field} 必须是非空文本。")
        portal = str(vendor["reference_portal"]).strip()
        parsed_portal = urlsplit(portal)
        if (
            parsed_portal.scheme != "https"
            or not parsed_portal.netloc
            or parsed_portal.username is not None
            or parsed_portal.password is not None
        ):
            raise VendorKnowledgeError(
                f"{label}的 reference_portal 必须是 HTTPS 地址。"
            )
        aliases = _text_list(vendor["aliases"], f"{label}的 aliases")
        normalized_aliases = {
            unicodedata.normalize("NFKC", alias).casefold()
            for alias in aliases
        }
        overlap = seen_aliases & normalized_aliases
        if overlap:
            raise VendorKnowledgeError(
                f"{label}的别名与其他厂商重复：{', '.join(sorted(overlap))}"
            )
        seen_aliases.update(normalized_aliases)
        model_hints = _text_list(
            vendor["model_hints"],
            f"{label}的 model_hints",
        )
        normalized_hints = {
            unicodedata.normalize("NFKC", hint).casefold()
            for hint in model_hints
        }
        hint_overlap = seen_model_hints & normalized_hints
        if hint_overlap:
            raise VendorKnowledgeError(
                f"{label}的型号特征与其他厂商重复："
                f"{', '.join(sorted(hint_overlap))}"
            )
        seen_model_hints.update(normalized_hints)
        _text_list(vendor["platforms"], f"{label}的 platforms")
        _text_list(
            vendor["change_boundaries"],
            f"{label}的 change_boundaries",
        )
        profiles = vendor["profiles"]
        if not isinstance(profiles, dict) or set(profiles) != required_profiles:
            missing = sorted(required_profiles - set(profiles or {}))
            extra = sorted(set(profiles or {}) - required_profiles)
            raise VendorKnowledgeError(
                f"{label}的故障配置档不完整；缺少 {missing}，多余 {extra}"
            )
        for profile_key, profile in profiles.items():
            profile_label = f"{label}的 {profile_key}"
            if not isinstance(profile, dict):
                raise VendorKnowledgeError(f"{profile_label} 必须是对象。")
            for field in REQUIRED_PROFILE_FIELDS:
                if field not in profile:
                    raise VendorKnowledgeError(
                        f"{profile_label} 缺少字段：{field}"
                    )
            _text_list(
                profile["checks"],
                f"{profile_label}.checks",
            )
            _text_list(
                profile["configuration_review"],
                f"{profile_label}.configuration_review",
            )
    return payload


@lru_cache(maxsize=4)
def load_vendor_catalog(path: str | Path | None = None) -> dict[str, Any]:
    """读取并缓存厂商配置知识包；文件较小时一次性验证即可。"""
    catalog_path = Path(path) if path else DEFAULT_VENDOR_PATH
    try:
        content = catalog_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VendorKnowledgeError(
            f"无法读取厂商配置知识包：{catalog_path}"
        ) from exc
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise VendorKnowledgeError(
            f"厂商配置知识包 JSON 无效：{exc.msg}"
        ) from exc
    return validate_vendor_catalog(payload)


def list_vendors() -> tuple[Mapping[str, Any], ...]:
    """按展示顺序返回厂商。"""
    return tuple(load_vendor_catalog()["vendors"])


def catalog_summary() -> dict[str, int]:
    """返回界面和健康检查使用的知识包规模。"""
    vendors = list_vendors()
    return {
        "vendor_count": len(vendors),
        "scenario_count": sum(
            len(vendor["profiles"]) for vendor in vendors
        ),
    }


def get_vendor(vendor_id: str) -> Mapping[str, Any] | None:
    """按稳定 id 返回厂商。"""
    target = str(vendor_id).strip().lower()
    return next(
        (
            vendor
            for vendor in list_vendors()
            if str(vendor["id"]).lower() == target
        ),
        None,
    )


def _alias_position(text: str, alias: str) -> int:
    alias = unicodedata.normalize("NFKC", alias).casefold()
    if alias.isascii() and re.fullmatch(r"[a-z0-9._ -]+", alias):
        pattern = (
            rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])"
        )
        match = re.search(pattern, text)
        return match.start() if match else -1
    return text.find(alias)


def detect_vendor_ids(text: str) -> tuple[str, ...]:
    """识别明确厂商名或可区分的设备型号，不凭模糊型号猜测品牌。"""
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    if not normalized:
        return ()
    explicit_found: list[tuple[int, str]] = []
    for vendor in list_vendors():
        positions = [
            position
            for alias in vendor["aliases"]
            if (position := _alias_position(normalized, alias)) >= 0
        ]
        if positions:
            explicit_found.append((min(positions), str(vendor["id"])))
    if explicit_found:
        explicit_found.sort()
        return tuple(
            dict.fromkeys(vendor_id for _, vendor_id in explicit_found)
        )

    # 只有未出现明确厂商标识时才用型号系列推断，避免用户明确写出的品牌
    # 被型号中的通用字母数字覆盖。特征允许紧跟后缀，例如 C9300X、S5735S。
    hint_found: list[tuple[int, str]] = []
    for vendor in list_vendors():
        positions = [
            position
            for hint in vendor["model_hints"]
            if (position := _hint_position(normalized, hint)) >= 0
        ]
        if positions:
            hint_found.append((min(positions), str(vendor["id"])))
    hint_found.sort()
    return tuple(dict.fromkeys(vendor_id for _, vendor_id in hint_found))


def _hint_position(text: str, hint: str) -> int:
    """按型号系列前缀匹配，保留 C9300X 这类后缀扩展。"""
    normalized = unicodedata.normalize("NFKC", hint).casefold()
    if normalized.isascii() and re.fullmatch(r"[a-z0-9_-]+", normalized):
        match = re.search(
            rf"(?<![a-z0-9]){re.escape(normalized)}",
            text,
        )
        return match.start() if match else -1
    return text.find(normalized)


def profile_key_for_category(category_id: str) -> str | None:
    """返回故障分类对应的厂商配置档；不适用时返回 None。"""
    return CATEGORY_PROFILE_MAP.get(str(category_id or "").strip())


def vendor_guidance(
    text: str,
    category_id: str,
    *,
    include_all_if_unspecified: bool = False,
) -> tuple[VendorGuidance, ...]:
    """选出查询提到的厂商并附加上下文；支持显式请求查看全部厂商。"""
    profile_key = profile_key_for_category(category_id)
    if profile_key is None:
        return ()
    vendor_ids = list(detect_vendor_ids(text))
    if not vendor_ids and include_all_if_unspecified:
        vendor_ids = [str(vendor["id"]) for vendor in list_vendors()]
    if not vendor_ids:
        return ()
    definition = PROFILE_DEFINITIONS[profile_key]
    guidance: list[VendorGuidance] = []
    for vendor_id in vendor_ids:
        vendor = get_vendor(vendor_id)
        if vendor is None:
            continue
        profile = vendor["profiles"][profile_key]
        guidance.append(
            VendorGuidance(
                vendor_id=str(vendor["id"]),
                vendor_name=str(vendor["name"]),
                platforms=tuple(str(item) for item in vendor["platforms"]),
                command_system=str(vendor["command_system"]),
                reference_portal=str(vendor["reference_portal"]),
                profile_key=profile_key,
                title=str(definition["title"]),
                checks=tuple(str(item) for item in profile["checks"]),
                configuration_review=tuple(
                    str(item) for item in profile["configuration_review"]
                ),
                evidence=tuple(str(item) for item in definition["evidence"]),
                backup=str(vendor["backup"]),
                save_note=str(vendor["save_note"]),
                change_boundaries=tuple(
                    str(item) for item in vendor["change_boundaries"]
                ),
            )
        )
    return tuple(guidance)


def format_vendor_context(
    text: str,
    category_id: str,
    *,
    max_chars: int = 2_600,
) -> str:
    """生成供大模型使用的匹配厂商资料；未识别厂商时不猜测具体命令。"""
    guidance = vendor_guidance(text, category_id)
    if not guidance:
        if profile_key_for_category(category_id) is not None and not detect_vendor_ids(text):
            return (
                "厂商配置资料：用户尚未说明设备厂商。不要猜测厂商专用命令；"
                "如后续步骤依赖厂商语法，先请用户补充厂商和型号。"
            )
        return ""
    blocks: list[str] = []
    for item in guidance:
        blocks.append(
            "\n".join(
                [
                    f"厂商配置资料：[{item.vendor_name}] {item.title}",
                    f"适用平台与系统：{'、'.join(item.platforms)}；{item.command_system}",
                    f"官方版本核验入口：{item.reference_portal}",
                    "只读检查（执行前按型号和软件版本核验）：\n"
                    + "\n".join(
                        f"- [只读核验] {value}"
                        for value in item.checks
                    ),
                    "配置核对点：\n"
                    + "\n".join(
                        f"- {value}" for value in item.configuration_review
                    ),
                    "判定证据：\n"
                    + "\n".join(f"- {value}" for value in item.evidence),
                    f"配置备份：{item.backup}",
                    f"保存边界：{item.save_note}",
                    "变更边界：\n"
                    + "\n".join(
                        f"- {value}" for value in item.change_boundaries
                    ),
                ]
            )
        )
    text_value = "\n\n".join(blocks)
    if len(text_value) <= max_chars:
        return text_value
    return text_value[: max_chars - 1].rstrip() + "…"


def format_local_guidance(
    text: str,
    category_id: str,
    *,
    max_vendors: int = 2,
) -> list[str]:
    """生成控制台本地降级结果中的精简厂商建议。"""
    guidance = vendor_guidance(text, category_id)[:max_vendors]
    if not guidance:
        if profile_key_for_category(category_id) is not None:
            return [
                "### 厂商配置建议（来源：系统厂商识别规则）",
                (
                    "- 尚未从问题中识别设备厂商。请补充华为、H3C、锐捷、思科或"
                    "深信服，以及设备型号和软件版本，再匹配厂商专用命令。"
                ),
                "",
            ]
        return []
    lines = ["### 厂商配置建议（来源：内置厂商配置知识库）"]
    for item in guidance:
        lines.extend(
            [
                f"#### {item.vendor_name}｜{item.title}",
                f"- 来源：内置厂商配置知识库（{item.vendor_name}）",
                "- 配置核对：" + "；".join(item.configuration_review[:3]),
                "- 只读检查：",
                *(f"  `{command}`" for command in item.checks[:5]),
                "- 判定证据：" + item.evidence[0],
                "",
            ]
        )
    lines.append(
        "- 厂商资料只用于辅助定位；执行配置变更前须核对具体型号与版本、"
        "备份当前配置并按变更流程准备回滚。"
    )
    lines.append("")
    return lines
