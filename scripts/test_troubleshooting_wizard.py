# -*- coding: utf-8 -*-
"""动态排障决策树、回退和报告测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from knowledge_base import load_knowledge_base  # noqa: E402
from wizard_core import (  # noqa: E402
    build_plan,
    build_tree,
    finish_early,
    go_back,
    path_is_valid,
    render_report,
    route_content_digest,
    transition,
)
from wizard_routes import WIZARD_ROUTES  # noqa: E402


class WizardTests(unittest.TestCase):
    def test_plan_and_generic_normal_path(self):
        case = {
            "id": "DEMO-01",
            "title": "测试案例",
            "troubleshooting": ["检查链路", "检查地址"],
            "causes": ["链路故障"],
            "solutions": ["修复链路"],
        }
        self.assertEqual(build_plan(case), ["检查链路", "检查地址"])
        self.assertEqual(
            build_plan({"causes": ["网关错误"]}),
            ["核对是否存在：网关错误"],
        )
        tree = build_tree(case)
        assert tree is not None
        self.assertEqual(tree.start_id, "check-1")
        self.assertEqual(tree.total_checks, 2)
        next_id, first = transition(tree, tree.start_id, "normal")
        self.assertEqual(next_id, "check-2")
        next_id, second = transition(tree, next_id, "normal")
        self.assertEqual(next_id, tree.complete_id)
        path = [tree.start_id, "check-2", tree.complete_id]
        log = [first, second]
        self.assertTrue(path_is_valid(tree, path, log))
        report = render_report("网络异常", case, tree, path, log)
        self.assertIn("向导状态：已完成", report)
        self.assertIn("检查链路 → **正常**", report)
        self.assertIn("修复链路", report)

    def test_abnormal_branch_focuses_related_evidence_and_can_resume(self):
        case = {
            "id": "DEMO-02",
            "title": "分支案例",
            "troubleshooting": ["检查网关路由", "检查打印队列"],
            "causes": ["网关默认路由错误", "打印机脱机"],
            "solutions": ["修正网关默认路由", "重新启动打印服务"],
            "commands": ["show ip route", "net stop spooler"],
        }
        tree = build_tree(case)
        assert tree is not None
        finding_id, entry = transition(tree, tree.start_id, "abnormal")
        self.assertEqual(finding_id, "check-1::finding")
        finding = tree.nodes[finding_id]
        self.assertEqual(finding.causes, ("网关默认路由错误",))
        self.assertIn("修正网关默认路由", finding.solutions)
        self.assertEqual(entry["result_label"], "发现异常")
        next_id, persist = transition(tree, finding_id, "persist")
        self.assertEqual(next_id, "check-2")
        self.assertEqual(persist["result_label"], "仍需排查")

        path = [tree.start_id, finding_id, next_id]
        log = [entry, persist]
        path, log = go_back(path, log)
        self.assertEqual(path, [tree.start_id, finding_id])
        self.assertEqual(log, [entry])
        report = render_report(
            "网关不通",
            case,
            tree,
            [tree.start_id, finding_id],
            [entry],
        )
        self.assertIn("聚焦处置分支", report)
        self.assertIn("网关默认路由错误", report)
        self.assertIn("尚未完成", report)

    def test_unknown_enters_verification_branch_with_three_routes(self):
        case = {
            "id": "DEMO-03",
            "title": "补充验证案例",
            "troubleshooting": ["检查第一项", "检查第二项"],
            "causes": ["第一项原因", "第二项原因"],
            "solutions": ["处置第一项", "处置第二项"],
            "commands": ["show first", "show second"],
        }
        tree = build_tree(case)
        assert tree is not None
        verify_id, entry = transition(tree, tree.start_id, "unknown")
        self.assertEqual(verify_id, "check-1::verify")
        verify = tree.nodes[verify_id]
        self.assertEqual(len(verify.options), 3)
        self.assertEqual(len(verify.commands), 2)

        normal_id, _ = transition(tree, verify_id, "verified_normal")
        self.assertEqual(normal_id, "check-2")
        skip_id, skip_entry = transition(tree, verify_id, "skip")
        self.assertEqual(skip_id, "check-2")
        self.assertEqual(skip_entry["result_label"], "保留疑点并继续")
        abnormal_id, _ = transition(tree, verify_id, "verified_abnormal")
        self.assertEqual(abnormal_id, "check-1::finding")

        report = render_report(
            "无法确认",
            case,
            tree,
            [tree.start_id, verify_id, skip_id],
            [entry, skip_entry],
        )
        self.assertIn("补充验证分支", report)
        self.assertIn("未决项", report)
        self.assertIn("保留疑点并继续", report)

    def test_high_frequency_case_uses_declared_dynamic_routes(self):
        kb = load_knowledge_base()
        inet = kb.get_case("INET-01")
        assert inet is not None
        tree = build_tree(inet)
        assert tree is not None
        self.assertEqual(tree.start_id, "reachability")
        self.assertEqual(
            transition(tree, tree.start_id, "normal")[0], "dns"
        )
        self.assertEqual(
            transition(tree, tree.start_id, "abnormal")[0],
            "default-route",
        )
        verify_id, _ = transition(tree, tree.start_id, "unknown")
        self.assertEqual(verify_id, "reachability::verify")
        self.assertEqual(
            transition(tree, verify_id, "verified_normal")[0], "dns"
        )
        self.assertEqual(
            transition(tree, verify_id, "verified_abnormal")[0],
            "default-route",
        )
        self.assertEqual(
            transition(tree, verify_id, "skip")[0], "default-route"
        )

        terminal = kb.get_case("T-01")
        assert terminal is not None
        t_tree = build_tree(terminal)
        assert t_tree is not None
        self.assertEqual(
            transition(t_tree, t_tree.start_id, "normal")[0],
            "connectivity",
        )
        finding_id, _ = transition(
            t_tree, t_tree.start_id, "abnormal"
        )
        self.assertEqual(finding_id, "address::finding")
        self.assertIn("IP", t_tree.nodes[finding_id].causes[0])

    def test_incompatible_custom_case_falls_back_to_generic_tree(self):
        custom = {
            "id": "INET-01",
            "title": "自定义单步骤案例",
            "troubleshooting": ["只检查网关"],
            "causes": ["网关故障"],
            "solutions": ["修复网关"],
        }
        tree = build_tree(custom)
        assert tree is not None
        self.assertEqual(tree.start_id, "check-1")
        self.assertEqual(tree.total_checks, 1)

    def test_same_id_with_different_content_does_not_reuse_declared_route(self):
        custom = {
            "id": "INET-01",
            "title": "自定义打印故障",
            "troubleshooting": [
                "检查打印机电源",
                "检查打印队列",
                "重启打印服务",
                "检查打印驱动",
                "交叉测试另一台电脑",
            ],
            "causes": ["打印机脱机", "驱动异常"],
            "solutions": ["重启打印服务", "重装驱动"],
            "commands": ["net stop spooler"],
        }
        tree = build_tree(custom)
        assert tree is not None
        self.assertEqual(tree.start_id, "check-1")
        self.assertEqual(tree.total_checks, 5)

    def test_declared_routes_match_builtin_case_content(self):
        kb = load_knowledge_base()
        for case_id, route in WIZARD_ROUTES.items():
            case = kb.get_case(case_id)
            self.assertIsNotNone(case, case_id)
            assert case is not None
            self.assertEqual(
                route["content_digest"],
                route_content_digest(case),
                f"{case_id} 的专属分支摘要已过期，需要重新核对路由配置",
            )

    def test_all_builtin_trees_are_connected_and_manual_finish_keeps_report(self):
        kb = load_knowledge_base()
        count = 0
        for case in kb.iter_cases():
            tree = build_tree(case)
            self.assertIsNotNone(tree, case["id"])
            assert tree is not None
            self.assertIn(tree.start_id, tree.nodes)
            for node in tree.nodes.values():
                for option in node.options:
                    self.assertIn(
                        option.next_id,
                        tree.nodes,
                        f"{case['id']} {node.id} {option.action}",
                    )
            count += 1
        self.assertEqual(count, 68)

        case = {
            "id": "DEMO-04",
            "title": "提前结束案例",
            "troubleshooting": ["检查链路"],
            "causes": ["链路故障"],
            "solutions": ["修复链路"],
        }
        tree = build_tree(case)
        assert tree is not None
        terminal_id, entry = finish_early(tree, tree.start_id)
        self.assertEqual(terminal_id, tree.complete_id)
        self.assertTrue(
            path_is_valid(
                tree,
                [tree.start_id, terminal_id],
                [entry],
            )
        )
        report = render_report(
            "提前结束",
            case,
            tree,
            [tree.start_id, terminal_id],
            [entry],
        )
        self.assertIn("手动结束", report)
        self.assertIn("未决项", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
