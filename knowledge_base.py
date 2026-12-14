# -*- coding: utf-8 -*-
"""知识库加载与访问模块。

职责：
- 从 data/fault_knowledge_base.json 读取结构化知识库
- 校验必要字段，提供分类、案例的只读访问接口
- 为界面与诊断引擎提供统一的案例搜索文本
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_KB_PATH = PROJECT_DIR / "data" / "fault_knowledge_base.json"

REQUIRED_CASE_FIELDS = [
    "id", "category", "title", "phenomenon", "symptoms", "causes",
    "troubleshooting", "solutions", "commands", "severity", "frequency", "tags",
]
LIST_FIELDS = ["symptoms", "causes", "troubleshooting", "solutions", "commands", "tags"]


class KnowledgeBaseError(ValueError):
    """知识库文件格式或内容错误。"""


class KnowledgeBase:
    """只读知识库对象。"""

    def __init__(self, metadata: Dict, categories: List[Dict], faults: List[Dict]):
        self.metadata = metadata
        self.categories = categories
        self.faults = faults
        self._category_map = {category["id"]: category for category in categories}
        self._fault_map = {case["id"]: case for case in faults}

    # ---------- 基础访问 ----------
    @property
    def case_count(self) -> int:
        return len(self.faults)

    @property
    def category_count(self) -> int:
        return len(self.categories)

    def get_category(self, category_id: str) -> Optional[Dict]:
        return self._category_map.get(category_id)

    def category_name(self, category_id: str) -> str:
        category = self._category_map.get(category_id)
        return category["name"] if category else category_id

    def get_case(self, case_id: str) -> Optional[Dict]:
        return self._fault_map.get(case_id)

    def cases_of(self, category_id: str) -> List[Dict]:
        return [case for case in self.faults if case["category"] == category_id]

    def category_stats(self) -> List[Dict]:
        """按分类顺序返回案例统计数据。"""
        stats = []
        for category in self.categories:
            cases = self.cases_of(category["id"])
            stats.append({
                "id": category["id"],
                "code": category["code"],
                "name": category["name"],
                "count": len(cases),
            })
        return stats

    # ---------- 搜索文本 ----------
    def case_search_text(self, case: Dict) -> str:
        """组装用于文本向量化的案例描述。

        标题、现象与常见描述权重最高；可能原因补充技术术语；
        排查与解决步骤只取前两步，避免长文本稀释特征。
        """
        parts = [
            case["title"],
            case["title"],
            case["phenomenon"],
            " ".join(case.get("symptoms", [])),
            " ".join(case.get("causes", [])),
            " ".join(case.get("troubleshooting", [])[:2]),
            self.category_name(case["category"]),
            " ".join(case.get("tags", [])),
        ]
        return " ".join(part for part in parts if part)

    def iter_cases(self) -> Iterable[Dict]:
        return iter(self.faults)


def _validate_payload(payload: Dict, source: Path) -> None:
    if not isinstance(payload, dict):
        raise KnowledgeBaseError(f"知识库 {source} 顶层必须是 JSON 对象")
    categories = payload.get("categories")
    faults = payload.get("faults")
    if not isinstance(categories, list) or not categories:
        raise KnowledgeBaseError(f"知识库 {source} 缺少 categories 列表")
    if not isinstance(faults, list) or not faults:
        raise KnowledgeBaseError(f"知识库 {source} 缺少 faults 列表")

    category_ids = set()
    for category in categories:
        for field in ("id", "name", "code"):
            if not category.get(field):
                raise KnowledgeBaseError(f"分类缺少字段：{field}")
        category_ids.add(category["id"])

    seen_ids = set()
    for index, case in enumerate(faults, start=1):
        label = case.get("id") or f"第 {index} 条案例"
        for field in REQUIRED_CASE_FIELDS:
            if field not in case:
                raise KnowledgeBaseError(f"{label} 缺少字段：{field}")
        if case["id"] in seen_ids:
            raise KnowledgeBaseError(f"案例编号重复：{case['id']}")
        seen_ids.add(case["id"])
        if case["category"] not in category_ids:
            raise KnowledgeBaseError(f"{label} 引用了不存在的分类：{case['category']}")
        for field in LIST_FIELDS:
            if not isinstance(case[field], list):
                raise KnowledgeBaseError(f"{label} 的 {field} 必须是列表")
        if not str(case["title"]).strip():
            raise KnowledgeBaseError(f"{label} 的标题不能为空")


def load_knowledge_base(path: Optional[str | Path] = None) -> KnowledgeBase:
    """加载并校验知识库 JSON 文件。"""
    kb_path = Path(path) if path else DEFAULT_KB_PATH
    if not kb_path.exists():
        raise KnowledgeBaseError(
            f"知识库文件不存在：{kb_path}\n"
            "请先运行 python scripts/build_kb.py 生成知识库。"
        )
    try:
        with kb_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise KnowledgeBaseError(f"知识库 JSON 解析失败：{exc}") from exc

    _validate_payload(payload, kb_path)
    return KnowledgeBase(
        metadata=payload.get("metadata", {}),
        categories=payload["categories"],
        faults=payload["faults"],
    )
