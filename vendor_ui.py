# -*- coding: utf-8 -*-
"""诊断结果中的厂商设备配置建议界面。"""

from __future__ import annotations

from collections.abc import Sequence

import streamlit as st

from vendor_knowledge import (
    VendorGuidance,
    detect_vendor_ids,
    profile_key_for_category,
    vendor_guidance,
)


def _render_guidance_card(item: VendorGuidance) -> None:
    st.caption(
        f"适用平台：{'、'.join(item.platforms)}　｜　命令体系：{item.command_system}"
    )
    st.caption(
        "以下检查项均为只读或控制台核对；执行前须在厂商官方支持入口确认型号、软件版本和命令参数。"
    )
    st.markdown(f"官方支持与版本核验入口：{item.reference_portal}")
    st.markdown("**配置核对点**")
    st.markdown(
        "\n".join(f"- {value}" for value in item.configuration_review)
    )
    st.markdown("**只读检查或控制台核对**")
    st.code("\n".join(item.checks), language="text")
    st.markdown("**判定证据**")
    st.markdown("\n".join(f"- {value}" for value in item.evidence))
    with st.expander("配置备份、保存与变更边界", expanded=False):
        st.markdown(f"- 备份：{item.backup}")
        st.markdown(f"- 保存：{item.save_note}")
        st.markdown(
            "\n".join(
                f"- {value}" for value in item.change_boundaries
            )
        )


def render_vendor_guidance(
    text: str,
    category_id: str,
    *,
    key_prefix: str = "diagnosis",
) -> None:
    """显示与当前故障类别匹配的主流厂商配置资料。"""
    profile_key = profile_key_for_category(category_id)
    with st.container(border=True, key=f"{key_prefix}_vendor_panel"):
        st.markdown("### 厂商设备配置建议")
        if profile_key is None:
            st.info(
                "当前候选属于服务器、业务系统或办公终端问题，"
                "不附加网络设备厂商配置；请优先按服务器、应用和终端证据排查。"
            )
            return
        detected = detect_vendor_ids(text)
        guidance: Sequence[VendorGuidance] = vendor_guidance(
            text,
            category_id,
            include_all_if_unspecified=True,
        )
        if not detected:
            st.caption(
                "问题中未识别到厂商名称或明确的设备型号，以下展示五个常用厂商的核对要点。"
                "实际执行前请确认厂商、型号和软件版本。"
            )
        else:
            st.caption(
                "已按问题中的厂商名称或设备型号匹配："
                + "、".join(item.vendor_name for item in guidance)
                + "。资料仅用于只读定位和变更前核对，不自动下发配置。"
            )
        if len(guidance) == 1:
            _render_guidance_card(guidance[0])
            return
        tabs = st.tabs([item.vendor_name for item in guidance])
        for tab, item in zip(tabs, guidance):
            with tab:
                _render_guidance_card(item)
