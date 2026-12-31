# -*- coding: utf-8 -*-
"""厂商设备配置知识包与诊断集成测试。"""

from __future__ import annotations

import sys
import copy
import json
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from streamlit.testing.v1 import AppTest  # noqa: E402

from assistant_ui import _local_diagnosis_reply  # noqa: E402
from diagnosis import DiagnosisEngine  # noqa: E402
from knowledge_base import load_knowledge_base  # noqa: E402
from model_api import build_assistant_messages, build_diagnosis_messages  # noqa: E402
from vendor_knowledge import (  # noqa: E402
    CATEGORY_PROFILE_MAP,
    PROFILE_DEFINITIONS,
    VendorKnowledgeError,
    catalog_summary,
    detect_vendor_ids,
    format_local_guidance,
    format_vendor_context,
    list_vendors,
    profile_key_for_category,
    validate_vendor_catalog,
    vendor_guidance,
)
from vendor_commands import (  # noqa: E402
    classify_command,
    collect_vendor_commands,
    command_catalog_summary,
)


def vendor_panel_fixture() -> None:
    import streamlit as st
    from vendor_ui import render_vendor_guidance

    render_vendor_guidance(
        str(st.session_state.get("vendor_query", "华为 S5735 VLAN 不通")),
        "vlan",
    )


class VendorCatalogTests(unittest.TestCase):
    def test_five_vendors_cover_every_supported_profile(self) -> None:
        vendors = list_vendors()
        self.assertEqual(
            [vendor["name"] for vendor in vendors],
            ["华为", "H3C", "锐捷", "思科", "深信服"],
        )
        expected_profiles = set(PROFILE_DEFINITIONS)
        for vendor in vendors:
            self.assertEqual(set(vendor["profiles"]), expected_profiles)
            for profile in vendor["profiles"].values():
                self.assertGreaterEqual(len(profile["checks"]), 3)
                self.assertGreaterEqual(
                    len(profile["configuration_review"]),
                    2,
                )
        self.assertEqual(
            catalog_summary(),
            {"vendor_count": 5, "scenario_count": 45},
        )

    def test_vendor_command_catalog_is_read_only_and_source_traceable(self) -> None:
        entries = collect_vendor_commands()
        summary = command_catalog_summary(entries)
        self.assertEqual(summary["total"], 223)
        self.assertEqual(summary["automatic_execution_count"], 0)
        self.assertEqual(
            summary["by_risk"],
            {"read_only": 187, "not_applicable": 36},
        )
        self.assertEqual(
            summary["by_execution_mode"],
            {"cli_read_only": 187, "guidance_only": 36},
        )
        self.assertTrue(
            all(item.source_url.startswith("https://") for item in entries)
        )
        self.assertTrue(
            all(item.version_scope for item in entries)
        )
        self.assertTrue(
            all(
                item.risk == "read_only"
                and item.execution_mode == "cli_read_only"
                for item in entries
                if item.execution_mode != "guidance_only"
            )
        )

    def test_command_classifier_does_not_treat_unknown_text_as_safe_cli(
        self,
    ) -> None:
        self.assertEqual(
            classify_command("display arp all"),
            ("read_only", "cli_read_only"),
        )
        self.assertEqual(
            classify_command("undo interface GigabitEthernet0/0/1"),
            ("change", "manual_change"),
        )
        self.assertEqual(
            classify_command("控制台核对 NAT 规则和会话记录"),
            ("not_applicable", "guidance_only"),
        )
        self.assertEqual(
            classify_command("vendor-specific-command"),
            ("unknown", "unknown"),
        )
        self.assertEqual(
            classify_command("   "),
            ("unknown", "unsupported"),
        )

    def test_invalid_catalog_is_rejected(self) -> None:
        with self.assertRaises(VendorKnowledgeError):
            validate_vendor_catalog({})
        payload = json.loads(
            (PROJECT_DIR / "data" / "vendor_device_profiles.json").read_text(
                encoding="utf-8"
            )
        )
        invalid = copy.deepcopy(payload)
        invalid["vendors"][0]["reference_portal"] = "http://invalid.example"
        with self.assertRaises(VendorKnowledgeError):
            validate_vendor_catalog(invalid)
        self.assertTrue(CATEGORY_PROFILE_MAP)

    def test_aliases_require_complete_ascii_words(self) -> None:
        self.assertEqual(detect_vendor_ids("华为 S5735 VLAN 不通"), ("huawei",))
        self.assertEqual(detect_vendor_ids("H3C Comware 交换机"), ("h3c",))
        self.assertEqual(detect_vendor_ids("Ruijie AP 掉线"), ("ruijie",))
        self.assertEqual(detect_vendor_ids("Cisco Catalyst 交换机"), ("cisco",))
        self.assertEqual(detect_vendor_ids("深信服 AF 策略异常"), ("sangfor",))
        self.assertEqual(detect_vendor_ids("普通交换机无法上网"), ())
        self.assertEqual(detect_vendor_ids("microh3c-demo"), ())
        self.assertEqual(
            detect_vendor_ids("华为与 Cisco 对端 OSPF 不通"),
            ("huawei", "cisco"),
        )

    def test_device_model_hints_identify_unambiguous_vendor_series(self) -> None:
        cases = (
            ("S5735S-L48T4X VLAN 不通", ("huawei",)),
            ("S5560X OSPF 邻居异常", ("h3c",)),
            ("RG-S5750-48GT Trunk 不通", ("ruijie",)),
            ("C9300X-48T 交换机端口异常", ("cisco",)),
            ("AF-2000-FH2130 VPN 不通", ("sangfor",)),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(detect_vendor_ids(text), expected)
        # 用户明确写出的厂商优先，型号提示不能覆盖明示品牌。
        self.assertEqual(detect_vendor_ids("H3C S5735 对比测试"), ("h3c",))

    def test_category_mapping_and_vendor_selection(self) -> None:
        self.assertEqual(profile_key_for_category("vlan"), "switching")
        self.assertEqual(profile_key_for_category("stp"), "spanning_tree")
        self.assertEqual(
            profile_key_for_category("firewall_vpn"),
            "security_gateway",
        )
        self.assertIsNone(profile_key_for_category("server"))
        self.assertIsNone(profile_key_for_category("office"))
        self.assertEqual(vendor_guidance("VLAN 不通", "vlan"), ())
        all_vendors = vendor_guidance(
            "VLAN 不通",
            "vlan",
            include_all_if_unspecified=True,
        )
        self.assertEqual(len(all_vendors), 5)
        only_huawei = vendor_guidance("华为 VLAN 不通", "vlan")
        self.assertEqual([item.vendor_name for item in only_huawei], ["华为"])

    def test_context_is_specific_safe_and_bounded(self) -> None:
        context = format_vendor_context("华为 S5735 VLAN 不通", "vlan")
        self.assertIn("display vlan", context)
        self.assertIn("port trunk allow-pass vlan", context)
        self.assertIn("变更边界", context)
        self.assertIn("官方版本核验入口", context)
        self.assertIn("只读核验", context)
        self.assertTrue(
            only_huawei[0].reference_portal.startswith("https://")
            if (only_huawei := vendor_guidance("华为 VLAN 不通", "vlan"))
            else False
        )
        self.assertNotIn("show vlan brief", context)
        self.assertLessEqual(
            len(format_vendor_context("华为 VLAN 不通", "vlan", max_chars=160)),
            160,
        )
        unspecified = format_vendor_context("VLAN 不通", "vlan")
        self.assertIn("不要猜测厂商专用命令", unspecified)
        self.assertEqual(format_vendor_context("服务器", "server"), "")

    def test_local_guidance_contains_review_and_read_only_checks(self) -> None:
        lines = format_local_guidance("H3C OSPF 邻居异常", "routing")
        text = "\n".join(lines)
        self.assertIn("H3C｜路由、出口与 DNS 转发", text)
        self.assertIn("display ospf peer", text)
        self.assertIn("配置核对", text)
        unspecified = "\n".join(
            format_local_guidance("VLAN 不通", "vlan")
        )
        self.assertIn("尚未从问题中识别设备厂商", unspecified)

    def test_model_context_and_local_fallback_use_matched_vendor(self) -> None:
        kb = load_knowledge_base()
        engine = DiagnosisEngine(kb)
        hits = engine.diagnose("华为交换机 VLAN 不通，Trunk 可能有问题", top_k=3)
        self.assertTrue(hits)
        assistant = build_assistant_messages(
            "华为交换机 VLAN 不通，Trunk 可能有问题",
            hits,
            max_input_chars=12_000,
        )
        assistant_context = assistant[0]["content"]
        self.assertIn("[华为] VLAN、Trunk 与接入端口", assistant_context)
        self.assertIn("display port vlan", assistant_context)
        self.assertIn("port trunk allow-pass vlan", assistant_context)
        self.assertEqual(
            assistant_context.count("<vendor_configuration_context>"),
            1,
        )
        self.assertEqual(
            assistant_context.count("厂商配置资料：[华为] VLAN、Trunk 与接入端口"),
            1,
        )

        diagnosis = build_diagnosis_messages(
            "华为交换机 VLAN 不通，Trunk 可能有问题",
            hits,
            max_input_chars=12_000,
        )
        self.assertIn("display vlan", diagnosis[0]["content"])
        self.assertIn("配置核对点", diagnosis[0]["content"])
        self.assertEqual(
            diagnosis[0]["content"].count(
                "厂商配置资料：[华为] VLAN、Trunk 与接入端口"
            ),
            1,
        )

        unspecified = build_assistant_messages(
            "交换机 VLAN 不通",
            hits,
            max_input_chars=12_000,
        )
        self.assertIn(
            "不要猜测厂商专用命令",
            unspecified[0]["content"],
        )

        local = _local_diagnosis_reply(
            hits,
            kb,
            query="华为交换机 VLAN 不通，Trunk 可能有问题",
        )
        self.assertIn("判断结果：[", local)
        self.assertIn("**结果来源**：本地知识库案例", local)
        self.assertIn("具体可能原因（来源：本地知识库案例", local)
        self.assertIn("厂商配置建议", local)
        self.assertIn("来源：内置厂商配置知识库（华为）", local)
        self.assertIn("华为｜VLAN、Trunk 与接入端口", local)
        self.assertIn("display vlan", local)
        self.assertIn("备份当前配置", local)

    def test_vendor_terms_do_not_disrupt_case_ranking(self) -> None:
        engine = DiagnosisEngine(load_knowledge_base())
        cases = (
            ("华为交换机 Trunk 导致跨 VLAN 不通", "VLAN-02"),
            ("H3C OSPF 邻居卡在 EXSTART", "RT-01"),
            ("锐捷 Wi-Fi 连上但无法上网", "WLAN-02"),
            ("Cisco 防火墙 IPsec 第一阶段失败", "FWVPN-01"),
            ("深信服 AF 内网正常但不能访问互联网", "INET-01"),
        )
        for query, expected in cases:
            with self.subTest(query=query):
                hits = engine.diagnose(query, top_k=3)
                self.assertTrue(hits)
                self.assertEqual(hits[0].case["id"], expected)

    def test_vendor_panel_renders_detected_vendor(self) -> None:
        app = AppTest.from_function(vendor_panel_fixture, default_timeout=30)
        app.session_state["vendor_query"] = "华为 S5735 VLAN 不通"
        app.run()
        self.assertFalse(app.exception)
        text = "\n".join(element.value for element in app.markdown)
        captions = "\n".join(element.value for element in app.caption)
        code = "\n".join(element.value for element in app.code)
        self.assertIn("厂商设备配置建议", text)
        self.assertIn("已按问题中的厂商名称或设备型号匹配：华为", captions)
        self.assertIn("display vlan", code)
        self.assertIn("port trunk allow-pass vlan", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
