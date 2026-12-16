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
SCALAR_TEXT_LIMITS = {
    "id": 100,
    "category": 100,
    "title": 200,
    "phenomenon": 10_000,
    "severity": 10,
    "frequency": 10,
}
CATEGORY_TEXT_LIMITS = {"id": 100, "code": 50, "name": 200, "intro": 5_000}
MAX_KNOWLEDGE_BASE_BYTES = 2_000_000
MAX_CASES = 1_000
MAX_CATEGORIES = 100
MAX_LIST_ITEMS = 50
MAX_LIST_ITEM_CHARS = 4_000
ALLOWED_LEVELS = {"高", "中", "低"}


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


def _validate_text(value: object, field: str, limit: int, label: str) -> None:
    if not isinstance(value, str):
        raise KnowledgeBaseError(f"{label} 的 {field} 必须是字符串")
    if not value.strip():
        raise KnowledgeBaseError(f"{label} 的 {field} 不能为空")
    if len(value) > limit:
        raise KnowledgeBaseError(f"{label} 的 {field} 超过 {limit} 个字符")


def _validate_payload(payload: object, source: Path | str) -> None:
    if not isinstance(payload, dict):
        raise KnowledgeBaseError(f"知识库 {source} 顶层必须是 JSON 对象")
    if "metadata" in payload and not isinstance(payload["metadata"], dict):
        raise KnowledgeBaseError(f"知识库 {source} 的 metadata 必须是对象")
    categories = payload.get("categories")
    faults = payload.get("faults")
    if not isinstance(categories, list) or not categories:
        raise KnowledgeBaseError(f"知识库 {source} 缺少 categories 列表")
    if not isinstance(faults, list) or not faults:
        raise KnowledgeBaseError(f"知识库 {source} 缺少 faults 列表")
    if len(categories) > MAX_CATEGORIES:
        raise KnowledgeBaseError(f"知识库分类不能超过 {MAX_CATEGORIES} 个")
    if len(faults) > MAX_CASES:
        raise KnowledgeBaseError(f"知识库案例不能超过 {MAX_CASES} 个")

    category_ids: set[str] = set()
    category_codes: set[str] = set()
    category_names: set[str] = set()
    for index, category in enumerate(categories, start=1):
        label = f"第 {index} 个分类"
        if not isinstance(category, dict):
            raise KnowledgeBaseError(f"{label}必须是对象")
        for field, limit in CATEGORY_TEXT_LIMITS.items():
            _validate_text(category.get(field), field, limit, label)
        for field, seen in (
            ("id", category_ids),
            ("code", category_codes),
            ("name", category_names),
        ):
            value = category[field]
            if value in seen:
                raise KnowledgeBaseError(f"分类 {field} 重复：{value}")
            seen.add(value)
        focus = category.get("focus")
        if not isinstance(focus, list) or not focus:
            raise KnowledgeBaseError(f"{label} 的 focus 必须是非空字符串列表")
        if len(focus) > MAX_LIST_ITEMS:
            raise KnowledgeBaseError(f"{label} 的 focus 不能超过 {MAX_LIST_ITEMS} 项")
        for focus_index, item in enumerate(focus, start=1):
            _validate_text(item, f"focus[{focus_index}]", MAX_LIST_ITEM_CHARS, label)

    seen_ids: set[str] = set()
    for index, case in enumerate(faults, start=1):
        label = f"第 {index} 条案例"
        if not isinstance(case, dict):
            raise KnowledgeBaseError(f"{label}必须是对象")
        for field in REQUIRED_CASE_FIELDS:
            if field not in case:
                raise KnowledgeBaseError(f"{label} 缺少字段：{field}")
        for field, limit in SCALAR_TEXT_LIMITS.items():
            _validate_text(case[field], field, limit, label)
        label = f"案例 {case['id']}"
        if case["id"] in seen_ids:
            raise KnowledgeBaseError(f"案例编号重复：{case['id']}")
        seen_ids.add(case["id"])
        if case["category"] not in category_ids:
            raise KnowledgeBaseError(f"{label} 引用了不存在的分类：{case['category']}")
        if case["severity"] not in ALLOWED_LEVELS:
            raise KnowledgeBaseError(f"{label} 的严重程度只能是高、中、低")
        if case["frequency"] not in ALLOWED_LEVELS:
            raise KnowledgeBaseError(f"{label} 的发生频率只能是高、中、低")
        for field in LIST_FIELDS:
            value = case[field]
            if not isinstance(value, list):
                raise KnowledgeBaseError(f"{label} 的 {field} 必须是列表")
            if len(value) > MAX_LIST_ITEMS:
                raise KnowledgeBaseError(
                    f"{label} 的 {field} 不能超过 {MAX_LIST_ITEMS} 项"
                )
            for item_index, item in enumerate(value, start=1):
                _validate_text(
                    item,
                    f"{field}[{item_index}]",
                    MAX_LIST_ITEM_CHARS,
                    label,
                )


def _build_knowledge_base(payload: object, source: Path | str) -> KnowledgeBase:
    _validate_payload(payload, source)
    assert isinstance(payload, dict)
    return KnowledgeBase(
        metadata=payload.get("metadata", {}),
        categories=payload["categories"],
        faults=payload["faults"],
    )


def load_knowledge_base_bytes(
    content: bytes,
    source: str = "自定义知识库",
) -> KnowledgeBase:
    """从内存字节加载知识库，避免为上传文件创建临时副本。"""
    if not isinstance(content, bytes):
        raise KnowledgeBaseError("知识库内容必须是字节数据")
    if len(content) > MAX_KNOWLEDGE_BASE_BYTES:
        raise KnowledgeBaseError(
            f"知识库文件不能超过 {MAX_KNOWLEDGE_BASE_BYTES // 1_000_000} MB"
        )
    try:
        payload = json.loads(content.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise KnowledgeBaseError("知识库文件必须使用 UTF-8 编码") from exc
    except json.JSONDecodeError as exc:
        raise KnowledgeBaseError(f"知识库 JSON 解析失败：{exc.msg}") from exc
    return _build_knowledge_base(payload, source)


def load_knowledge_base(path: Optional[str | Path] = None) -> KnowledgeBase:
    """加载并校验知识库 JSON 文件。"""
    kb_path = Path(path) if path else DEFAULT_KB_PATH
    if not kb_path.exists():
        raise KnowledgeBaseError(
            f"知识库文件不存在：{kb_path}\n"
            "请先运行 python scripts/build_kb.py 生成知识库。"
        )
    if kb_path.stat().st_size > MAX_KNOWLEDGE_BASE_BYTES:
        raise KnowledgeBaseError(
            f"知识库文件不能超过 {MAX_KNOWLEDGE_BASE_BYTES // 1_000_000} MB"
        )
    try:
        with kb_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except UnicodeDecodeError as exc:
        raise KnowledgeBaseError("知识库文件必须使用 UTF-8 编码") from exc
    except json.JSONDecodeError as exc:
        raise KnowledgeBaseError(f"知识库 JSON 解析失败：{exc}") from exc

    return _build_knowledge_base(payload, kb_path)
