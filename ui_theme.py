# -*- coding: utf-8 -*-
"""控制台统一样式与全局悬浮入口。"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

PROJECT_DIR = Path(__file__).resolve().parent
STYLE_PATH = PROJECT_DIR / "assets" / "console.css"


def apply_console_theme() -> None:
    """注入独立保存的样式文件并渲染回到顶部入口。"""
    css = STYLE_PATH.read_text(encoding="utf-8")
    markup = (
        f"<style>\n{css}\n</style>\n"
        '<span id="page-top" aria-hidden="true"></span>\n'
        '<a class="back-to-top" href="#page-top" '
        'aria-label="回到网页顶部" title="回到网页顶部">'
        '↑ <span>回到顶部</span></a>'
    )
    st.markdown(
        markup,
        unsafe_allow_html=True,
    )
