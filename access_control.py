# -*- coding: utf-8 -*-
"""远程监听时的内置访问口令保护。

默认本机监听不启用登录。只有管理员显式把 Streamlit 绑定到非回环地址时，
才要求配置访问口令。正式多人部署仍建议由反向代理负责账号、限流和审计。
"""

from __future__ import annotations

import hmac
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import streamlit as st

MAX_LOGIN_FAILURES = 5
LOCK_SECONDS = 60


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


def require_console_access(secrets_path: Path) -> bool:
    """远程监听时渲染登录页；返回当前会话是否允许继续显示业务内容。"""
    if not requires_access_gate(st.get_option("server.address")):
        return True
    secret_values = st.secrets if secrets_path.exists() else {}
    expected = configured_access_password(secrets=secret_values)
    if not expected:
        st.error(
            "检测到控制台正在监听非本机地址，但未设置访问口令，业务页面已停止显示。"
        )
        st.caption("请设置 CONSOLE_ACCESS_PASSWORD 或 .streamlit/secrets.toml 的 console.access_password。")
        return False
    if st.session_state.get("console_authenticated") is True:
        if st.sidebar.button("退出访问", key="console_logout"):
            st.session_state["console_authenticated"] = False
            st.rerun()
        return True

    st.title("运维控制台访问验证")
    st.caption("控制台当前允许非本机连接，请输入管理员配置的访问口令。")
    locked_until = float(st.session_state.get("console_login_locked_until", 0.0))
    now = time.monotonic()
    if locked_until > now:
        st.error(f"尝试次数过多，请在 {int(locked_until - now) + 1} 秒后重试。")
        return False
    with st.form("console_login_form", clear_on_submit=True):
        password = st.text_input(
            "访问口令",
            type="password",
            key="console_login_password",
        )
        submitted = st.form_submit_button("验证并进入")
    if submitted:
        supplied = (password or "").encode("utf-8")
        if hmac.compare_digest(supplied, expected.encode("utf-8")):
            st.session_state["console_authenticated"] = True
            st.session_state["console_login_failures"] = 0
            st.session_state["console_login_locked_until"] = 0.0
            st.rerun()
        failures = int(st.session_state.get("console_login_failures", 0)) + 1
        if failures >= MAX_LOGIN_FAILURES:
            st.session_state["console_login_failures"] = 0
            st.session_state["console_login_locked_until"] = now + LOCK_SECONDS
            st.error("口令错误次数过多，已暂时锁定登录 60 秒。")
        else:
            st.session_state["console_login_failures"] = failures
            st.error("访问口令不正确。")
    return False
