# -*- coding: utf-8 -*-
"""控制台统一样式与全局悬浮入口。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import streamlit as st

PROJECT_DIR = Path(__file__).resolve().parent
STYLE_PATH = PROJECT_DIR / "assets" / "console.css"
_ANCHOR_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")


def _anchor_id(value: str) -> str:
    anchor = str(value or "").strip().lower()
    if not _ANCHOR_PATTERN.fullmatch(anchor):
        raise ValueError("滚动定位标识格式无效")
    return anchor


def queue_scroll_to_anchor(anchor: str) -> None:
    """在下一次页面重绘后滚动到指定业务锚点。"""
    st.session_state["pending_scroll_anchor"] = _anchor_id(anchor)


def render_scroll_anchor(anchor: str) -> None:
    """输出无视觉占位的滚动锚点。"""
    clean = _anchor_id(anchor)
    st.markdown(
        f'<span id="{clean}" class="ux-scroll-anchor" aria-hidden="true"></span>',
        unsafe_allow_html=True,
    )


def apply_pending_scroll(anchor: str) -> None:
    """目标内容已渲染时执行一次定位，避免结果写入后停留在长回答末尾。"""
    clean = _anchor_id(anchor)
    if st.session_state.get("pending_scroll_anchor") != clean:
        return
    st.session_state.pop("pending_scroll_anchor", None)
    st.iframe(
        f"""
        <script>
        (() => {{
            const anchorId = {json.dumps(clean)};
            const parentWindow = window.parent;
            const target = parentWindow.document.getElementById(anchorId);
            if (!target) return;
            const reduceMotion = parentWindow.matchMedia(
                "(prefers-reduced-motion: reduce)"
            ).matches;
            parentWindow.setTimeout(() => {{
                target.scrollIntoView({{
                    behavior: reduceMotion ? "auto" : "smooth",
                    block: "start"
                }});
            }}, 120);
        }})();
        </script>
        """,
        height=1,
        tab_index=-1,
        alt="页面结果定位",
    )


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
    # 仅在离开页面顶部后显示悬浮按钮，避免首屏遮挡输入区。
    st.iframe(
        """
        <script>
        (() => {
            const parentWindow = window.parent;
            const parentDocument = parentWindow.document;
            const scroller =
                parentDocument.querySelector("section.stMain") ||
                parentDocument.querySelector('[data-testid="stMain"]');
            if (!scroller) return;
            const sync = () => {
                const button = parentDocument.querySelector(".back-to-top");
                if (!button) return;
                button.dataset.scrollVisible =
                    scroller.scrollTop > 240 ? "true" : "false";
            };
            if (scroller.dataset.backToTopBound !== "true") {
                scroller.dataset.backToTopBound = "true";
                scroller.addEventListener("scroll", sync, { passive: true });
                const observer = new parentWindow.MutationObserver(sync);
                observer.observe(scroller, { childList: true, subtree: true });
            }
            const annotateComposer = () => {
                const textarea = parentDocument.querySelector(
                    ".st-key-assistant_composer textarea"
                );
                if (!textarea) return;
                textarea.setAttribute(
                    "aria-description",
                    "按 Enter 发送，按 Shift+Enter 换行"
                );
                textarea.setAttribute(
                    "title",
                    "按 Enter 发送，按 Shift+Enter 换行"
                );
                const instructions = parentDocument.querySelector(
                    ".st-key-assistant_composer "
                    + '[data-testid="InputInstructions"] > span:first-child'
                );
                const hint = "Enter 发送 · Shift+Enter 换行";
                if (instructions && instructions.textContent !== hint) {
                    instructions.textContent = hint;
                }
            };
            if (scroller.dataset.assistantHintBound !== "true") {
                scroller.dataset.assistantHintBound = "true";
                const hintObserver = new parentWindow.MutationObserver(
                    annotateComposer
                );
                hintObserver.observe(scroller, {
                    childList: true,
                    subtree: true,
                    characterData: true,
                });
            }
            if (
                parentDocument.documentElement.dataset
                    .assistantEnterBound !== "true"
            ) {
                parentDocument.documentElement.dataset
                    .assistantEnterBound = "true";
                parentDocument.addEventListener("keydown", (event) => {
                    if (
                        event.key !== "Enter" ||
                        event.shiftKey ||
                        event.ctrlKey ||
                        event.altKey ||
                        event.metaKey ||
                        event.isComposing ||
                        event.keyCode === 229
                    ) {
                        return;
                    }
                    const textarea = event.target.closest?.(
                        ".st-key-assistant_composer textarea"
                    );
                    if (!textarea || textarea.disabled || textarea.readOnly) {
                        return;
                    }
                    event.preventDefault();
                    if (event.repeat) {
                        return;
                    }
                    const submit = parentDocument.querySelector(
                        ".st-key-assistant_submit button"
                    );
                    const hasText = textarea.value.trim().length > 0;
                    const hasImage = Boolean(
                        parentDocument.querySelector(
                            ".st-key-assistant_composer .assistant-upload-count"
                        )
                    );
                    if (submit && !submit.disabled && (hasText || hasImage)) {
                        submit.click();
                    }
                }, true);
                parentDocument.addEventListener("focusin", (event) => {
                    if (
                        event.target.closest?.(
                            ".st-key-assistant_composer textarea"
                        )
                    ) {
                        parentWindow.requestAnimationFrame(annotateComposer);
                    }
                }, true);
            }
            sync();
            annotateComposer();
            parentWindow.requestAnimationFrame(sync);
            parentWindow.requestAnimationFrame(annotateComposer);
            parentWindow.setTimeout(annotateComposer, 300);
        })();
        </script>
        """,
        height=1,
        tab_index=-1,
        alt="回到顶部显示控制",
    )
