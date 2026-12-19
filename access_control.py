# -*- coding: utf-8 -*-
"""远程监听时的内置访问口令保护。

默认本机监听不启用登录。只有管理员显式把 Streamlit 绑定到非回环地址时，
才要求配置访问口令。正式多人部署仍建议由反向代理负责账号、限流和审计。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import streamlit as st

from usage_store import UsageStore, UsageStoreError

MAX_LOGIN_FAILURES = 5
MAX_GLOBAL_LOGIN_FAILURES = 50
LOCK_SECONDS = 60

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "model_admin": {"admin", "platform-admin", "model-admin"},
    "knowledge_editor": {"admin", "platform-admin", "knowledge-editor"},
    "knowledge_reviewer": {"admin", "knowledge-reviewer"},
    "api_admin": {"admin", "platform-admin", "api-admin"},
    "audit_viewer": {"admin", "auditor", "security-auditor"},
    "state_admin": {"admin", "platform-admin"},
}

logger = logging.getLogger("access_control")
logger.setLevel(logging.INFO)


def configured_auth_mode(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    mode = str(env.get("CONSOLE_AUTH_MODE", "auto")).strip().lower()
    return mode if mode in {"auto", "shared", "proxy"} else "auto"


def proxy_listener_allowed(
    address: str | None,
    trust_private_network: bool = False,
) -> bool:
    """代理模式默认只允许回环监听；容器私有网络须显式确认信任。"""
    return not requires_access_gate(address) or trust_private_network


def proxy_identity(
    headers: Mapping[str, str],
    *,
    user_header: str = "X-Auth-Request-User",
    groups_header: str = "X-Auth-Request-Groups",
) -> tuple[str, set[str]] | None:
    """从受信反向代理提供的身份头中读取用户名和角色组。"""
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    username = normalized.get(user_header.lower(), "").strip()
    safe_username = "".join(
        char for char in username if char.isalnum() or char in "._-@"
    )[:100]
    if not safe_username:
        return None
    groups = {
        group.strip().lower()
        for group in normalized.get(groups_header.lower(), "").split(",")
        if group.strip()
    }
    return safe_username, groups


def requires_access_gate(address: str | None) -> bool:
    """非本机监听地址需要口令；空地址按远程监听处理。"""
    normalized = str(address or "").strip().lower()
    return normalized not in {"127.0.0.1", "localhost", "::1"}


def configured_access_password(
    environ: Mapping[str, str] | None = None,
    secrets: Mapping[str, Any] | None = None,
) -> str:
    """环境变量优先于密钥文件中的 console.access_password。"""
    env = os.environ if environ is None else environ
    env_value = str(env.get("CONSOLE_ACCESS_PASSWORD", "")).strip()
    if env_value:
        return env_value
    if secrets is not None:
        console = secrets.get("console", {})
        if isinstance(console, Mapping):
            return str(console.get("access_password", "")).strip()
    return ""


def configured_admin_password(
    environ: Mapping[str, str] | None = None,
    secrets: Mapping[str, Any] | None = None,
) -> str:
    """模型配置权限使用独立口令，不能由普通访问口令自动推导。"""
    env = os.environ if environ is None else environ
    env_value = str(env.get("CONSOLE_ADMIN_PASSWORD", "")).strip()
    if env_value:
        return env_value
    if secrets is not None:
        console = secrets.get("console", {})
        if isinstance(console, Mapping):
            return str(console.get("admin_password", "")).strip()
    return ""


def configuration_access_allowed(
    address: str | None,
    admin_password: str,
    authenticated: bool,
) -> bool:
    """本机用户默认可配置；远程监听必须有独立管理员口令并完成验证。"""
    return not requires_access_gate(address) or bool(
        admin_password and authenticated
    )


def proxy_permission_granted(
    permission: str,
    groups: set[str] | frozenset[str],
) -> bool:
    """按受信代理提供的角色组判断是否具备指定管理权限。"""
    required = ROLE_PERMISSIONS.get(str(permission), set())
    normalized = {
        str(group).strip().lower()
        for group in groups
        if str(group).strip()
    }
    return bool(required & normalized)


def permission_granted(
    permission: str,
    base_access: bool,
    *,
    proxy_mode: bool | None = None,
    groups: set[str] | frozenset[str] | None = None,
) -> bool:
    """代理模式按细粒度角色授权；其他模式沿用已解锁的管理能力。"""
    is_proxy = (
        configured_auth_mode() == "proxy"
        if proxy_mode is None
        else bool(proxy_mode)
    )
    if is_proxy:
        return proxy_permission_granted(
            permission,
            groups
            if groups is not None
            else st.session_state.get("console_roles", set()),
        )
    return bool(base_access)


def _capture_and_clear_admin_password() -> None:
    st.session_state["console_admin_submitted_password"] = st.session_state.get(
        "console_admin_password_input", ""
    )
    st.session_state["console_admin_password_input"] = ""


def _capture_and_clear_access_password() -> None:
    st.session_state["console_access_submitted_password"] = st.session_state.get(
        "console_access_password_input", ""
    )
    st.session_state["console_access_password_input"] = ""


def login_policy_keys(scope: str, source: str) -> tuple[str, str]:
    """返回来源隔离键与高阈值全局键，避免单来源拖累所有会话。"""
    token = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:20]
    clean_scope = str(scope).strip() or "console"
    return (
        f"{clean_scope}:source:{token}",
        f"{clean_scope}:global",
    )


def _login_source() -> str:
    """优先使用 Streamlit 提供的客户端地址，缺失时退回随机会话标识。"""
    try:
        address = str(getattr(st.context, "ip_address", "") or "").strip()
    except Exception as exc:
        logger.debug(
            "login_source_fallback error_type=%s",
            type(exc).__name__,
        )
        address = ""
    if address:
        return address
    token = st.session_state.get("console_login_source_token", "")
    if not token:
        token = secrets.token_hex(16)
        st.session_state["console_login_source_token"] = token
    return f"session:{token}"


def render_model_admin_access(secrets_path: Path) -> bool:
    """远程监听时在侧边栏验证模型配置管理员。"""
    address = st.get_option("server.address")
    if configured_auth_mode() == "proxy":
        return proxy_permission_granted(
            "model_admin",
            st.session_state.get("console_roles", set()),
        )
    if not requires_access_gate(address):
        return True
    secret_values = st.secrets if secrets_path.exists() else {}
    expected = configured_admin_password(secrets=secret_values)
    if not expected:
        st.warning(
            "当前为远程监听且未设置 CONSOLE_ADMIN_PASSWORD，模型接口设置已锁定。"
        )
        return False
    if st.session_state.get("console_admin_authenticated") is True:
        st.caption("模型接口设置：管理员已解锁")
        if st.button("锁定模型设置", key="console_admin_lock"):
            st.session_state["console_admin_authenticated"] = False
            st.rerun()
        return True

    st.caption("模型接口设置需要独立管理员验证。")
    source_key, global_key = login_policy_keys(
        "console_admin", _login_source()
    )
    try:
        store = UsageStore()
        retry_after = max(
            store.login_retry_after(source_key),
            store.login_retry_after(global_key),
        )
    except UsageStoreError as exc:
        st.error(str(exc))
        return False
    if retry_after > 0:
        st.error(f"管理员验证已锁定，请在 {retry_after} 秒后重试。")
        return False
    with st.form("console_admin_form", clear_on_submit=True):
        st.text_input(
            "管理员口令",
            type="password",
            key="console_admin_password_input",
        )
        submitted = st.form_submit_button(
            "解锁模型设置",
            on_click=_capture_and_clear_admin_password,
        )
    if submitted:
        supplied = str(
            st.session_state.pop("console_admin_submitted_password", "")
        ).encode("utf-8")
        if hmac.compare_digest(supplied, expected.encode("utf-8")):
            store.clear_login_failures(source_key)
            st.session_state["console_admin_authenticated"] = True
            st.rerun()
        _, source_locked = store.record_login_failure(
            source_key,
            max_failures=MAX_LOGIN_FAILURES,
            lock_seconds=LOCK_SECONDS,
        )
        _, global_locked = store.record_login_failure(
            global_key,
            max_failures=MAX_GLOBAL_LOGIN_FAILURES,
            lock_seconds=LOCK_SECONDS,
        )
        locked_seconds = max(source_locked, global_locked)
        if locked_seconds:
            st.error(f"管理员口令错误次数过多，已锁定 {locked_seconds} 秒。")
        else:
            st.error("管理员口令不正确。")
    return False


def require_console_access(secrets_path: Path) -> str | None:
    """远程监听时渲染登录页；返回当前会话是否允许继续显示业务内容。"""
    mode = configured_auth_mode()
    if mode == "proxy":
        trust_network = str(
            os.environ.get("CONSOLE_PROXY_TRUST_NETWORK", "")
        ).strip().lower() in {"1", "true", "yes", "on"}
        if not proxy_listener_allowed(
            st.get_option("server.address"),
            trust_network,
        ):
            st.error(
                "proxy 身份模式默认要求 Streamlit 只监听 127.0.0.1；"
                "容器私有网络确实只有受信代理可访问时，才可设置 "
                "CONSOLE_PROXY_TRUST_NETWORK=true。"
            )
            return None
        try:
            identity = proxy_identity(st.context.headers)
        except Exception as exc:
            logger.warning(
                "proxy_identity_rejected error_type=%s",
                type(exc).__name__,
            )
            identity = None
        if identity is None:
            st.error("未收到受信代理提供的用户身份头，已拒绝访问。")
            return None
        username, groups = identity
        st.session_state["console_roles"] = groups
        return f"proxy:{username}"
    if not requires_access_gate(st.get_option("server.address")):
        return "local"
    secret_values = st.secrets if secrets_path.exists() else {}
    expected = configured_access_password(secrets=secret_values)
    if not expected:
        st.error(
            "检测到控制台正在监听非本机地址，但未设置访问口令，业务页面已停止显示。"
        )
        st.caption("请设置 CONSOLE_ACCESS_PASSWORD 或 .streamlit/secrets.toml 的 console.access_password。")
        return None
    if st.session_state.get("console_authenticated") is True:
        if st.sidebar.button("退出访问", key="console_logout"):
            st.session_state["console_authenticated"] = False
            st.rerun()
        return "shared-access"

    st.title("运维控制台访问验证")
    st.caption("控制台当前允许非本机连接，请输入管理员配置的访问口令。")
    source_key, global_key = login_policy_keys(
        "console_access", _login_source()
    )
    try:
        store = UsageStore()
        retry_after = max(
            store.login_retry_after(source_key),
            store.login_retry_after(global_key),
        )
    except UsageStoreError as exc:
        st.error(str(exc))
        return None
    if retry_after > 0:
        st.error(f"尝试次数过多，请在 {retry_after} 秒后重试。")
        return None
    with st.form("console_login_form", clear_on_submit=True):
        st.text_input(
            "访问口令",
            type="password",
            key="console_access_password_input",
        )
        submitted = st.form_submit_button(
            "验证并进入",
            on_click=_capture_and_clear_access_password,
        )
    if submitted:
        supplied = str(
            st.session_state.pop("console_access_submitted_password", "")
        ).encode("utf-8")
        if hmac.compare_digest(supplied, expected.encode("utf-8")):
            store.clear_login_failures(source_key)
            st.session_state["console_authenticated"] = True
            st.rerun()
        _, source_locked = store.record_login_failure(
            source_key,
            max_failures=MAX_LOGIN_FAILURES,
            lock_seconds=LOCK_SECONDS,
        )
        _, global_locked = store.record_login_failure(
            global_key,
            max_failures=MAX_GLOBAL_LOGIN_FAILURES,
            lock_seconds=LOCK_SECONDS,
        )
        locked_seconds = max(source_locked, global_locked)
        if locked_seconds:
            st.error(f"口令错误次数过多，已暂时锁定登录 {locked_seconds} 秒。")
        else:
            st.error("访问口令不正确。")
    return None
