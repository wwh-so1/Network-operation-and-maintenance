# -*- coding: utf-8 -*-
"""构建知识库：校验案例数据，生成 JSON 与 CSV 数据文件。

用法：
    python scripts/build_kb.py

数据源：
    scripts/kb_categories.py  分类定义
    scripts/kb_part1.py       案例（终端、VLAN、STP、ARP、DHCP）
    scripts/kb_part2.py       案例（DNS、路由、无线、防火墙与VPN）
    scripts/kb_part3.py       案例（链路、出口、设备、服务器、办公、安全）

输出：
    data/fault_knowledge_base.json
    data/fault_knowledge_base.csv
"""

import csv
import json
import sys
from datetime import date
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
# 把 scripts 目录加入模块搜索路径，以便直接 import 同目录下的 kb_* 数据模块
sys.path.insert(0, str(SCRIPT_DIR))

import kb_categories  # noqa: E402
import kb_part1  # noqa: E402
import kb_part2  # noqa: E402
import kb_part3  # noqa: E402

DATA_DIR = PROJECT_DIR / "data"
JSON_PATH = DATA_DIR / "fault_knowledge_base.json"
CSV_PATH = DATA_DIR / "fault_knowledge_base.csv"

# 每条案例必须包含的字段，缺任何一个即校验失败
REQUIRED_FIELDS = [
    "id", "category", "title", "phenomenon", "symptoms", "causes",
    "troubleshooting", "solutions", "commands", "severity", "frequency", "tags",
]
# 必须为“非空字符串列表”的字段（commands 允许为空列表，但元素不能是空串）
LIST_FIELDS = ["symptoms", "causes", "troubleshooting", "solutions", "commands", "tags"]
# 严重程度与发生频率仅允许三个枚举值
SEVERITY_VALUES = {"高", "中", "低"}
FREQUENCY_VALUES = {"高", "中", "低"}

# CSV 中文表头；多值字段合并为一格，以“；”分隔（见 build() 中的写入逻辑）
CSV_HEADERS = [
    "编号", "分类", "分类名称", "故障标题", "故障现象", "常见描述",
    "可能原因", "排查思路", "解决方案", "相关命令", "严重程度", "发生频率", "标签",
]


def validate(categories, cases):
    """校验知识库结构与内容完整性，发现问题抛出 ValueError。"""
    # 一次性收集全部问题再统一报错，避免“改一处跑一次”
    errors = []

    # 分类定义：id 全局唯一，五个字段齐全且 focus 为非空列表
    category_ids = [c["id"] for c in categories]
    if len(category_ids) != len(set(category_ids)):
        errors.append("分类 id 存在重复")

    for category in categories:
        for field in ("id", "code", "name", "intro", "focus"):
            if not category.get(field):
                errors.append(f"分类 {category.get('id', '?')} 缺少字段：{field}")
        if not isinstance(category.get("focus"), list) or not category.get("focus"):
            errors.append(f"分类 {category.get('id', '?')} 的 focus 必须为非空列表")

    # 案例逐条校验：必填字段、编号唯一、分类引用、文本非空、列表合法、枚举取值
    seen_ids = set()
    for index, case in enumerate(cases, start=1):
        label = case.get("id") or f"第 {index} 条"
        for field in REQUIRED_FIELDS:
            if field not in case:
                errors.append(f"{label} 缺少字段：{field}")
        if case.get("id") in seen_ids:
            errors.append(f"案例编号重复：{case.get('id')}")
        seen_ids.add(case.get("id"))
        if case.get("category") not in category_ids:
            errors.append(f"{label} 引用了不存在的分类：{case.get('category')}")
        for field in ("title", "phenomenon"):
            if not str(case.get(field, "")).strip():
                errors.append(f"{label} 的 {field} 不能为空")
        for field in LIST_FIELDS:
            value = case.get(field)
            if not isinstance(value, list) or not all(str(item).strip() for item in value):
                errors.append(f"{label} 的 {field} 必须为非空字符串列表")
        if case.get("severity") not in SEVERITY_VALUES:
            errors.append(f"{label} 的严重程度取值非法：{case.get('severity')}")
        if case.get("frequency") not in FREQUENCY_VALUES:
            errors.append(f"{label} 的发生频率取值非法：{case.get('frequency')}")

    if errors:
        raise ValueError("知识库校验失败：\n- " + "\n- ".join(errors))


def build():
    # 汇总分类定义与三批案例，先整体校验再生成文件（校验失败不落盘）
    categories = kb_categories.CATEGORIES
    cases = kb_part1.CASES + kb_part2.CASES + kb_part3.CASES
    validate(categories, cases)

    # JSON 结构：metadata（版本、统计与字段说明）+ categories + faults
    payload = {
        "metadata": {
            "name": "企业组网故障知识库",
            "version": "1.0.0",
            "updated": date.today().isoformat(),
            "case_count": len(cases),
            "category_count": len(categories),
            "description": "面向企业组网与运维场景的结构化故障知识库，覆盖终端接入、VLAN、STP、ARP、"
                           "DHCP、DNS、路由、无线、防火墙与VPN、链路质量、出口、设备、服务器、"
                           "办公终端与安全运维等常见故障类型。",
            "fields": {
                "id": "案例编号，格式为 分类代码-序号",
                "category": "分类 id，与 categories 对应",
                "title": "故障标题",
                "phenomenon": "故障现象描述",
                "symptoms": "用户常见描述，用于辅助文本匹配",
                "causes": "可能原因列表",
                "troubleshooting": "排查思路（有序步骤）",
                "solutions": "解决方案列表",
                "commands": "相关排查命令（可为空列表）",
                "severity": "严重程度：高/中/低",
                "frequency": "发生频率：高/中/低",
                "tags": "检索标签",
            },
        },
        "categories": categories,
        "faults": cases,
    }

    # 写 JSON 主数据：ensure_ascii=False 保留中文原文，缩进 2 格便于人工比对
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with JSON_PATH.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    # 写 CSV 等价导出：utf-8-sig 带 BOM，Excel 双击打开不乱码；
    # 列表字段用“；”拼接为一格，并额外补充“分类名称”列方便阅读
    category_name = {c["id"]: c["name"] for c in categories}
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADERS)
        for case in cases:
            writer.writerow([
                case["id"],
                category_name[case["category"]],
                case["category"],
                case["title"],
                case["phenomenon"],
                "；".join(case["symptoms"]),
                "；".join(case["causes"]),
                "；".join(case["troubleshooting"]),
                "；".join(case["solutions"]),
                "；".join(case["commands"]),
                case["severity"],
                case["frequency"],
                "；".join(case["tags"]),
            ])

    # 构建结果摘要：总数 + 按分类统计案例数
    print(f"知识库构建完成：{len(cases)} 个案例，{len(categories)} 个分类")
    print(f"  JSON: {JSON_PATH}")
    print(f"  CSV : {CSV_PATH}")
    for category in categories:
        count = sum(1 for case in cases if case["category"] == category["id"])
        print(f"  - {category['code']:<6} {category['name']}：{count} 个案例")
    return payload


if __name__ == "__main__":
    build()
