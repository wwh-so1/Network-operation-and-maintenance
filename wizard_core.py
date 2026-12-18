# -*- coding: utf-8 -*-
"""不依赖外部模型的交互式排障向导核心逻辑。"""

from __future__ import annotations

from collections.abc import Mapping


def build_plan(case: Mapping) -> list[str]:
    """优先采用排查步骤，缺失时用可能原因生成检查项。"""
    steps = [str(item).strip() for item in case.get("troubleshooting", []) if str(item).strip()]
    if not steps:
        steps = [f"核对是否存在：{item}" for item in case.get("causes", []) if str(item).strip()]
    return steps[:12]


def next_state(
    case_key: str,
    steps: list[str],
    step_index: int,
    log: list[dict],
    observation: str,
) -> tuple[int, list[dict], str]:
    """返回下一步索引、新日志和向导状态。异常时暂停等待用户确认。"""
    if observation not in {"normal", "abnormal", "unknown"}:
        raise ValueError("无效的检查结果")
    new_log = [*log, {"step": step_index + 1, "instruction": steps[step_index], "result": observation}]
    if observation == "abnormal":
        return step_index, new_log, "anomaly"
    next_index = step_index + 1
    return next_index, new_log, "complete" if next_index >= len(steps) else "active"


def resume_after_anomaly(step_index: int, total: int) -> tuple[int, str]:
    next_index = step_index + 1
    return next_index, "complete" if next_index >= total else "active"


def render_report(query: str, case: Mapping, steps: list[str], log: list[dict]) -> str:
    lines = [
        "# 排障向导报告", "",
        f"- 初始现象：{query}",
        f"- 匹配案例：{case.get('id')} {case.get('title')}", "",
        "## 检查记录", "",
    ]
    labels = {"normal": "正常", "abnormal": "发现异常", "unknown": "无法验证"}
    if log:
        for item in log:
            lines.append(f"{item['step']}. {item['instruction']}：{labels[item['result']]}")
    else:
        lines.append("尚未完成检查。")
    lines.extend(["", "## 参考处置建议", ""])
    lines.extend(f"- {item}" for item in case.get("solutions", []))
    if case.get("commands"):
        lines.extend(["", "## 相关命令", "", "```text", *case["commands"], "```"])
    lines.extend(["", "> 请结合现网设备、厂商文档和变更审批验证后再执行配置修改。"])
    return "\n".join(lines) + "\n"
