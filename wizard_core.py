# -*- coding: utf-8 -*-
"""不依赖外部模型的动态排障决策树核心逻辑。"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from wizard_routes import WIZARD_ROUTES


@dataclass(frozen=True)
class WizardOption:
    """一个可执行的向导分支。"""

    action: str
    label: str
    result_label: str
    next_id: str


@dataclass(frozen=True)
class WizardNode:
    """当前检查或分支节点的完整展示信息。"""

    id: str
    kind: str
    heading: str
    instruction: str
    options: tuple[WizardOption, ...] = ()
    causes: tuple[str, ...] = ()
    solutions: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    step_number: int = 0


@dataclass(frozen=True)
class WizardTree:
    """会话只保存节点编号，界面用该树解析节点内容。"""

    case_id: str
    start_id: str
    complete_id: str
    nodes: dict[str, WizardNode]
    total_checks: int


RESULT_LABELS = {
    "normal": "正常",
    "abnormal": "发现异常",
    "unknown": "无法验证",
    "resolved": "处置后恢复",
    "persist": "仍需排查",
    "verified_normal": "补充验证正常",
    "verified_abnormal": "补充验证确认异常",
    "skip": "保留疑点并继续",
    "manual_finish": "手动结束",
}


def build_plan(case: Mapping) -> list[str]:
    """优先采用排查步骤，缺失时用可能原因生成检查项。"""
    steps = [
        str(item).strip()
        for item in case.get("troubleshooting", [])
        if str(item).strip()
    ]
    if not steps:
        steps = [
            f"核对是否存在：{item}"
            for item in case.get("causes", [])
            if str(item).strip()
        ]
    return steps[:12]


def route_content_digest(case: Mapping) -> str:
    """摘要分支配置依赖的案例字段，防止同名案例误用专属路径。"""
    payload = {
        "troubleshooting": [
            str(item)
            for item in case.get("troubleshooting", [])
            if str(item).strip()
        ][:12],
        "causes": [str(item) for item in case.get("causes", [])],
        "solutions": [str(item) for item in case.get("solutions", [])],
        "commands": [str(item) for item in case.get("commands", [])],
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _terms(text: str) -> set[str]:
    """提取字符二元组与英文词，用于聚焦当前检查相关的条目。"""
    terms: set[str] = set()
    for run in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", str(text).lower()):
        if run.isascii():
            if len(run) >= 2:
                terms.add(run)
            continue
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(
                run[index : index + 2] for index in range(len(run) - 1)
            )
    return terms


def _focused_values(text: str, values: Sequence, limit: int) -> tuple[str, ...]:
    """优先返回与检查项有词面关联的条目，没有关联时保留原顺序。"""
    source_terms = _terms(text)
    scored: list[tuple[int, int, str]] = []
    for index, value in enumerate(values):
        clean = str(value).strip()
        if not clean:
            continue
        scored.append((len(source_terms & _terms(clean)), index, clean))
    positive = [item for item in scored if item[0] > 0]
    chosen = positive if positive else scored
    chosen.sort(key=lambda item: (-item[0], item[1]))
    return tuple(item[2] for item in chosen[:limit])


def _indexed_values(
    values: Sequence, indices: object, limit: int = 8
) -> tuple[str, ...]:
    """按配置读取索引，并忽略旧知识库中不存在的可选索引。"""
    if not isinstance(indices, Sequence) or isinstance(indices, (str, bytes)):
        return ()
    selected: list[str] = []
    for raw_index in indices:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if 0 <= index < len(values):
            clean = str(values[index]).strip()
            if clean:
                selected.append(clean)
        if len(selected) >= limit:
            break
    return tuple(selected)


def _check_target(value: object, raw_ids: set[str]) -> str:
    target = str(value)
    if target == "complete" or target in raw_ids:
        return target
    raise ValueError(f"未知的排障节点目标：{target}")


def _special_target(
    value: object, source_id: str, raw_ids: set[str]
) -> str:
    target = str(value)
    if target == "finding":
        return f"{source_id}::finding"
    if target == "verify":
        return f"{source_id}::verify"
    if target == "complete" or target in raw_ids:
        return target
    raise ValueError(f"未知的排障节点目标：{target}")


def _generic_configs(
    steps: list[str],
) -> tuple[str, dict[str, dict[str, object]]]:
    defs: dict[str, dict[str, object]] = {}
    for index in range(len(steps)):
        defs[f"check-{index + 1}"] = {
            "step": index,
            "normal": (
                f"check-{index + 2}"
                if index + 1 < len(steps)
                else "complete"
            ),
            "abnormal": "finding",
            "unknown": "verify",
        }
    return "check-1", defs


def build_tree(case: Mapping) -> WizardTree | None:
    """从案例检查项和可选高频分支生成决策树。"""
    case_id = str(case.get("id", ""))
    steps = build_plan(case)
    if not steps:
        return None
    route = WIZARD_ROUTES.get(case_id)
    raw_ids: set[str] = set()
    raw_defs: dict[str, dict[str, object]]
    start_id: str
    if isinstance(route, Mapping) and isinstance(route.get("nodes"), Mapping):
        candidate = {
            str(node_id): dict(config)
            for node_id, config in route["nodes"].items()
            if isinstance(config, Mapping)
        }
        candidate_start = str(route.get("start", ""))
        compatible = (
            candidate_start in candidate
            and str(route.get("content_digest", ""))
            == route_content_digest(case)
            and all(
                isinstance(config.get("step"), int)
                and 0 <= int(config["step"]) < len(steps)
                for config in candidate.values()
            )
        )
        if compatible:
            raw_defs = candidate
            raw_ids = set(candidate)
            start_id = candidate_start
        else:
            start_id, raw_defs = _generic_configs(steps)
            raw_ids = set(raw_defs)
    else:
        start_id, raw_defs = _generic_configs(steps)
        raw_ids = set(raw_defs)

    nodes: dict[str, WizardNode] = {}

    def ensure_special(
        raw_target: object,
        source_id: str,
        source_config: Mapping[str, object],
        instruction: str,
    ) -> None:
        target = str(raw_target)
        if target == "finding":
            special_id = f"{source_id}::finding"
            if special_id in nodes:
                return
            continue_target = _check_target(
                source_config.get("continue", source_config.get("normal")),
                raw_ids,
            )
            causes = _indexed_values(
                case.get("causes", []), source_config.get("causes")
            ) or _focused_values(instruction, case.get("causes", []), 2)
            solutions = _indexed_values(
                case.get("solutions", []), source_config.get("solutions")
            ) or _focused_values(
                instruction, case.get("solutions", []), 2
            )
            commands = _indexed_values(
                case.get("commands", []),
                source_config.get("commands"),
                limit=4,
            ) or _focused_values(instruction, case.get("commands", []), 4)
            nodes[special_id] = WizardNode(
                id=special_id,
                kind="finding",
                heading=(
                    f"聚焦处置分支（检查点 "
                    f"{int(source_config['step']) + 1}）"
                ),
                instruction=(
                    "当前检查发现异常。先核实与本次结果直接相关的可能原因，"
                    "并在验证处置效果后选择去向。"
                ),
                options=(
                    WizardOption(
                        "resolved",
                        "已按建议处置并恢复",
                        RESULT_LABELS["resolved"],
                        "complete",
                    ),
                    WizardOption(
                        "persist",
                        "问题仍在，继续后续排查",
                        RESULT_LABELS["persist"],
                        continue_target,
                    ),
                ),
                causes=causes,
                solutions=solutions,
                commands=commands,
            )
            return
        if target == "verify":
            special_id = f"{source_id}::verify"
            if special_id in nodes:
                return
            normal_target = _check_target(source_config.get("normal"), raw_ids)
            abnormal_raw = source_config.get("abnormal", "finding")
            abnormal_target = _special_target(
                abnormal_raw, source_id, raw_ids
            )
            ensure_special(
                abnormal_raw, source_id, source_config, instruction
            )
            skip_target = _check_target(
                source_config.get("skip", source_config.get("normal")),
                raw_ids,
            )
            commands = _indexed_values(
                case.get("commands", []),
                source_config.get("commands"),
                limit=4,
            ) or _focused_values(instruction, case.get("commands", []), 4)
            nodes[special_id] = WizardNode(
                id=special_id,
                kind="verification",
                heading=(
                    f"补充验证分支（检查点 "
                    f"{int(source_config['step']) + 1}）"
                ),
                instruction=(
                    "当前检查缺少足够证据。使用相关命令、设备日志或旁路对比"
                    "补充验证，再判断应走正常还是异常分支。"
                ),
                options=(
                    WizardOption(
                        "verified_normal",
                        "补充验证结果正常",
                        RESULT_LABELS["verified_normal"],
                        normal_target,
                    ),
                    WizardOption(
                        "verified_abnormal",
                        "补充验证确认异常",
                        RESULT_LABELS["verified_abnormal"],
                        abnormal_target,
                    ),
                    WizardOption(
                        "skip",
                        "暂无法验证，保留疑点继续",
                        RESULT_LABELS["skip"],
                        skip_target,
                    ),
                ),
                commands=commands,
            )

    for node_id, config in raw_defs.items():
        step_index = int(config["step"])
        instruction = steps[step_index]
        normal_target = _check_target(
            config.get("normal", "complete"), raw_ids
        )
        abnormal_raw = config.get("abnormal", "finding")
        abnormal_target = _special_target(
            abnormal_raw, node_id, raw_ids
        )
        ensure_special(
            abnormal_raw, node_id, config, instruction
        )
        unknown_raw = config.get("unknown", "verify")
        unknown_target = _special_target(unknown_raw, node_id, raw_ids)
        ensure_special(unknown_raw, node_id, config, instruction)
        nodes[node_id] = WizardNode(
            id=node_id,
            kind="check",
            heading=f"检查点 {step_index + 1}",
            instruction=instruction,
            options=(
                WizardOption(
                    "normal",
                    "结果正常，按分支继续",
                    RESULT_LABELS["normal"],
                    normal_target,
                ),
                WizardOption(
                    "abnormal",
                    "发现异常，进入对应分支",
                    RESULT_LABELS["abnormal"],
                    abnormal_target,
                ),
                WizardOption(
                    "unknown",
                    "无法验证，补充检查",
                    RESULT_LABELS["unknown"],
                    unknown_target,
                ),
            ),
            step_number=step_index + 1,
        )

    if "complete" in nodes:
        raise ValueError("案例步骤不能占用保留节点 complete")
    nodes["complete"] = WizardNode(
        id="complete",
        kind="complete",
        heading="排障路径完成",
        instruction="当前路径已结束。请结合检查记录、疑点和现网验证确认最终根因。",
    )
    reachable: set[str] = set()
    pending = [start_id]
    while pending:
        node_id = pending.pop()
        if node_id in reachable or node_id not in nodes:
            continue
        reachable.add(node_id)
        pending.extend(option.next_id for option in nodes[node_id].options)
    total_checks = sum(
        1 for node_id in reachable if nodes[node_id].kind == "check"
    )
    return WizardTree(
        case_id=case_id,
        start_id=start_id,
        complete_id="complete",
        nodes=nodes,
        total_checks=total_checks,
    )


def transition(
    tree: WizardTree, node_id: str, action: str
) -> tuple[str, dict[str, object]]:
    """按用户选择推进一个节点，并生成可审计的决策记录。"""
    node = tree.nodes.get(node_id)
    if node is None:
        raise ValueError("向导节点不存在")
    option = next(
        (item for item in node.options if item.action == action), None
    )
    if option is None:
        raise ValueError("当前节点不支持该操作")
    entry = {
        "node_id": node_id,
        "kind": node.kind,
        "heading": node.heading,
        "instruction": node.instruction,
        "action": action,
        "result_label": option.result_label,
        "next_id": option.next_id,
    }
    return option.next_id, entry


def finish_early(
    tree: WizardTree, node_id: str
) -> tuple[str, dict[str, object]]:
    """保留当前证据并提前结束路径。"""
    node = tree.nodes[node_id]
    entry = {
        "node_id": node_id,
        "kind": node.kind,
        "heading": node.heading,
        "instruction": node.instruction,
        "action": "manual_finish",
        "result_label": RESULT_LABELS["manual_finish"],
        "next_id": tree.complete_id,
    }
    return tree.complete_id, entry


def go_back(
    path: Sequence[str], log: Sequence[dict[str, object]]
) -> tuple[list[str], list[dict[str, object]]]:
    """撤回最近一次决策；到达起点时不改变路径。"""
    new_path = list(path)
    new_log = list(log)
    if len(new_path) > 1:
        new_path.pop()
        if new_log:
            new_log.pop()
    return new_path, new_log


def path_is_valid(
    tree: WizardTree,
    path: Sequence[str],
    log: Sequence[dict[str, object]],
) -> bool:
    """检查会话路径是否仍与当前代码和知识库版本一致。"""
    return (
        bool(path)
        and len(path) == len(log) + 1
        and path[0] == tree.start_id
        and all(node_id in tree.nodes for node_id in path)
    )


def render_report(
    query: str,
    case: Mapping,
    tree: WizardTree,
    path: Sequence[str],
    log: Sequence[dict[str, object]],
) -> str:
    """生成包含实际分支路径、聚焦证据和未决疑点的报告。"""
    completed = bool(path) and path[-1] == tree.complete_id
    current = tree.nodes.get(path[-1]) if path else None
    if completed:
        status = "已完成"
    else:
        status = f"进行中（{current.heading if current else '未知节点'}）"
    lines = [
        "# 动态排障向导报告",
        "",
        f"- 初始现象：{query}",
        f"- 匹配案例：{case.get('id')} {case.get('title')}",
        f"- 向导状态：{status}",
        "",
        "## 决策路径",
        "",
    ]
    if log:
        for index, item in enumerate(log, start=1):
            lines.append(
                f"{index}. [{item['heading']}] {item['instruction']} → "
                f"**{item['result_label']}**"
            )
    else:
        lines.append("尚未执行检查。")

    branch_nodes: list[WizardNode] = []
    seen: set[str] = set()
    for node_id in path:
        node = tree.nodes.get(node_id)
        if (
            node is not None
            and node.kind in {"finding", "verification"}
            and node.id not in seen
        ):
            branch_nodes.append(node)
            seen.add(node.id)
    if branch_nodes:
        lines.extend(["", "## 分支证据与处置"])
        for node in branch_nodes:
            lines.extend(["", f"### {node.heading}", "", node.instruction])
            if node.causes:
                lines.extend(["", "**聚焦原因**", ""])
                lines.extend(f"- {item}" for item in node.causes)
            if node.solutions:
                lines.extend(["", "**对应处置**", ""])
                lines.extend(f"- {item}" for item in node.solutions)
            if node.commands:
                lines.extend(
                    ["", "**验证命令**", "", "```text", *node.commands, "```"]
                )

    unresolved = [
        (index, item)
        for index, item in enumerate(log, start=1)
        if item.get("action") in {"skip", "manual_finish"}
    ]
    if unresolved or not completed:
        lines.extend(["", "## 未决项", ""])
        lines.extend(
            f"- 第 {index} 个决策：{item['instruction']}"
            f"（{item['result_label']}）"
            for index, item in unresolved
        )
        if not completed:
            lines.append("- 当前路径尚未完成，请继续验证或保留为现场待办。")

    lines.extend(["", "## 案例参考处置建议", ""])
    lines.extend(f"- {item}" for item in case.get("solutions", []))
    if case.get("commands"):
        lines.extend(
            ["", "## 案例相关命令", "", "```text", *case["commands"], "```"]
        )
    lines.extend(
        ["", "> 请结合现网设备、厂商文档和变更审批验证后再执行配置修改。"]
    )
    return "\n".join(lines) + "\n"
