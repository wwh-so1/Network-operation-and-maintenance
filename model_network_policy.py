# -*- coding: utf-8 -*-
"""模型服务出口主机、网段和私有地址策略。"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

_DNS_LABEL_PATTERN = re.compile(
    r"^[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?$"
)
_Resolver = Callable[..., list[tuple]]


def _items(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, Iterable):
        return [
            str(item).strip()
            for item in value
            if str(item).strip()
        ]
    raise ValueError("配置必须是逗号分隔文本或字符串列表")


def _normalize_hostname(value: str) -> str:
    clean = value.strip().rstrip(".").lower()
    if not clean:
        raise ValueError("主机名不能为空")
    try:
        canonical = clean.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError(f"无效主机名：{value}") from exc
    if len(canonical) > 253:
        raise ValueError(f"主机名过长：{value}")
    labels = canonical.split(".")
    if not labels or any(not _DNS_LABEL_PATTERN.fullmatch(label) for label in labels):
        raise ValueError(f"无效主机名：{value}")
    return canonical


def _normalize_host_pattern(value: str) -> str:
    clean = value.strip().lower()
    if not clean:
        raise ValueError("允许主机不能为空")
    if clean.startswith("*."):
        suffix = clean[2:]
        if not suffix or "*" in suffix:
            raise ValueError(f"无效通配主机：{value}")
        try:
            ipaddress.ip_address(suffix.rstrip("."))
        except ValueError:
            return "*." + _normalize_hostname(suffix)
        raise ValueError("IP 地址不能使用通配符")
    if "*" in clean:
        raise ValueError("通配符只能写成 *.example.com")
    try:
        return str(ipaddress.ip_address(clean.strip("[]")))
    except ValueError:
        return _normalize_hostname(clean)


def normalize_allowed_hosts(value: object) -> tuple[str, ...]:
    """规范化逗号分隔或列表形式的精确主机名和通配域名。"""
    normalized = (_normalize_host_pattern(item) for item in _items(value))
    return tuple(dict.fromkeys(normalized))


def normalize_allowed_cidrs(value: object) -> tuple[str, ...]:
    """规范化允许访问的 IP 网段，IP 地址按单个主机网段处理。"""
    result: list[str] = []
    for item in _items(value):
        try:
            network = ipaddress.ip_network(item, strict=False)
        except ValueError as exc:
            raise ValueError(f"无效 CIDR：{item}") from exc
        result.append(str(network))
    return tuple(dict.fromkeys(result))


def _host_matches(host: str, pattern: str) -> bool:
    try:
        host_ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        host_ip = None
    try:
        pattern_ip = ipaddress.ip_address(pattern)
    except ValueError:
        pattern_ip = None
    if host_ip is not None or pattern_ip is not None:
        return host_ip is not None and pattern_ip is not None and host_ip == pattern_ip
    canonical = _normalize_hostname(host)
    if pattern.startswith("*."):
        return canonical.endswith("." + pattern[2:])
    return canonical == pattern


def host_allowed(host: str, allowed_hosts: tuple[str, ...]) -> bool:
    """判断主机是否符合精确或通配允许项；未配置允许项表示不限制。"""
    if not allowed_hosts:
        return True
    return any(_host_matches(host, pattern) for pattern in allowed_hosts)


def _canonical_address(
    value: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    address = ipaddress.ip_address(value.split("%", 1)[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def resolve_host_addresses(
    host: str,
    port: int,
    *,
    resolver: _Resolver | None = None,
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    """解析目标主机的全部地址，供网段与私有地址策略一次性判定。"""
    try:
        direct = _canonical_address(host.strip("[]"))
    except ValueError:
        direct = None
    if direct is not None:
        return (direct,)
    resolve = resolver or socket.getaddrinfo
    try:
        rows = resolve(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法解析模型服务主机：{host}") from exc
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for row in rows:
        try:
            address = _canonical_address(str(row[4][0]))
        except (IndexError, TypeError, ValueError):
            continue
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise ValueError(f"模型服务主机没有可用地址：{host}")
    return tuple(addresses)


def validate_model_egress(
    api_url: str,
    *,
    allowed_hosts: tuple[str, ...] = (),
    allowed_cidrs: tuple[str, ...] = (),
    block_private_addresses: bool = False,
    resolver: _Resolver | None = None,
) -> tuple[str, ...]:
    """校验模型目标主机和解析结果，返回用于审计的地址文本。"""
    parsed = urlsplit(api_url)
    host = parsed.hostname or ""
    if not host:
        raise ValueError("模型服务地址缺少主机名")
    if not host_allowed(host, allowed_hosts):
        raise ValueError(
            "模型服务主机不在 LLM_ALLOWED_HOSTS 白名单中："
            + host
        )
    if not allowed_cidrs and not block_private_addresses:
        return ()

    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise ValueError("模型服务地址端口无效") from exc
    addresses = resolve_host_addresses(host, port, resolver=resolver)
    networks = tuple(
        ipaddress.ip_network(item, strict=False) for item in allowed_cidrs
    )
    has_explicit_networks = bool(networks)
    for address in addresses:
        in_allowed_network = bool(
            networks and any(address in network for network in networks)
        )
        if networks and not in_allowed_network:
            raise ValueError(
                "模型服务解析地址不在 LLM_ALLOWED_CIDRS 白名单中："
                + str(address)
            )
        if (
            block_private_addresses
            and not address.is_global
            and not (has_explicit_networks and in_allowed_network)
        ):
            raise ValueError(
                "模型服务解析地址属于私有、回环或保留地址："
                + str(address)
            )
    return tuple(str(address) for address in addresses)
