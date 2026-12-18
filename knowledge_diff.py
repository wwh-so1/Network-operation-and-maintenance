# -*- coding: utf-8 -*-
"""知识库文档字段级差异计算。"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping


def parse_document(content: bytes) -> dict:
    payload = json.loads(content.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("知识库顶层必须是 JSON 对象")
    return payload


def serialize_document(payload: Mapping) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def update_case(
    payload: Mapping, case: Mapping, original_id: str | None = None
) -> dict:
    """向文档副本新增、替换或重编号单个案例。"""
    updated = copy.deepcopy(dict(payload))
    faults = list(updated.get("faults", []))
    target_id = str(case.get("id", "")).strip()
    if original_id is not None:
        matches = [index for index, item in enumerate(faults) if item.get("id") == original_id]
        if not matches:
            raise ValueError("要编辑的案例不存在")
        if target_id != original_id and any(item.get("id") == target_id for item in faults):
            raise ValueError("新案例编号已存在")
        faults[matches[0]] = copy.deepcopy(dict(case))
    else:
        if any(item.get("id") == target_id for item in faults):
            raise ValueError("案例编号已存在")
        faults.append(copy.deepcopy(dict(case)))
    updated["faults"] = faults
    return updated


def deactivate_case(payload: Mapping, case_id: str) -> dict:
    """通过从新草稿中移除案例实现停用，原发布版本仍可回滚。"""
    updated = copy.deepcopy(dict(payload))
    faults = [item for item in updated.get("faults", []) if item.get("id") != case_id]
    if len(faults) == len(updated.get("faults", [])):
        raise ValueError("要停用的案例不存在")
    if not faults:
        raise ValueError("知识库至少需要保留一个案例")
    updated["faults"] = faults
    return updated


def diff_documents(before: Mapping, after: Mapping) -> dict:
    """返回新增、删除、修改案例以及修改字段列表。"""
    old_cases = {str(case["id"]): case for case in before.get("faults", [])}
    new_cases = {str(case["id"]): case for case in after.get("faults", [])}
    added = sorted(set(new_cases) - set(old_cases))
    removed = sorted(set(old_cases) - set(new_cases))
    shared_ids = set(old_cases) & set(new_cases)
    modified: list[dict[str, object]] = []
    for case_id in sorted(shared_ids):
        old = old_cases[case_id]
        new = new_cases[case_id]
        fields = sorted(
            key
            for key in set(old) | set(new)
            if old.get(key) != new.get(key)
        )
        if fields:
            modified.append({"id": case_id, "fields": fields})
    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "unchanged": len(shared_ids) - len(modified),
    }
