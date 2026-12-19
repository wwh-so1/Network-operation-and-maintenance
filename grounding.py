# -*- coding: utf-8 -*-
"""故障研判回答的引用与证据一致性检查。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence

from model_api import validate_case_citations

CITATION_PATTERN = re.compile(r"[\[［]\s*([A-Za-z0-9_-]{2,64})\s*[\]］]")
MIN_GROUNDING_SCORE = 0.06


def _normalized(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(char for char in value if char.isalnum())


def _evidence_tokens(text: str) -> set[str]:
    normalized = _normalized(text)
    tokens = {
        normalized[index:index + 2]
        for index in range(max(0, len(normalized) - 1))
    }
    tokens.update(re.findall(r"[a-z0-9]{3,}", str(text or "").casefold()))
    return tokens


def _case_text(case: Mapping[str, object]) -> str:
    parts: list[str] = []
    for key in (
        "id",
        "title",
        "phenomenon",
        "symptoms",
        "causes",
        "troubleshooting",
        "solutions",
        "commands",
        "tags",
    ):
        value = case.get(key, "")
        if isinstance(value, Sequence) and not isinstance(value, str):
            parts.extend(str(item) for item in value)
        else:
            parts.append(str(value))
    return " ".join(parts)


def _sentence_items(answer: str) -> list[str]:
    return [
        item.strip()
        for item in re.split(r"[\n。！？!?；;]+", str(answer or ""))
        if item.strip()
    ]


def validate_answer_grounding(
    answer: str,
    references: Sequence[str],
    candidates: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """检查引用是否存在，以及带引用的实质陈述是否与对应案例有证据重合。"""
    reference_list = [str(item) for item in references]
    citation_check = validate_case_citations(answer, reference_list)
    case_map = {
        str(case.get("id", "")).casefold(): case
        for case in candidates
        if str(case.get("id", "")).strip()
    }
    unsupported: list[dict[str, object]] = []
    matched: list[dict[str, object]] = []
    cited_supported: set[str] = set()
    for sentence in _sentence_items(answer):
        cited_ids = list(
            dict.fromkeys(
                item.upper()
                for item in CITATION_PATTERN.findall(sentence)
            )
        )
        valid_ids = [
            item
            for item in cited_ids
            if item in {ref.upper() for ref in reference_list}
        ]
        if not valid_ids:
            continue
        without_citations = CITATION_PATTERN.sub("", sentence)
        sentence_tokens = _evidence_tokens(without_citations)
        normalized_length = len(_normalized(without_citations))
        if normalized_length < 8 or not sentence_tokens:
            continue
        for cited_id in valid_ids:
            case = case_map.get(cited_id.casefold())
            if case is None:
                continue
            evidence_tokens = _evidence_tokens(_case_text(case))
            overlap = len(sentence_tokens & evidence_tokens)
            ratio = overlap / max(1, len(sentence_tokens))
            item = {
                "case_id": cited_id,
                "overlap": round(ratio, 4),
                "statement": sentence[:180],
            }
            if ratio < MIN_GROUNDING_SCORE:
                unsupported.append(item)
            else:
                matched.append(item)
                cited_supported.add(cited_id.upper())
    invalid = list(citation_check["invalid"])
    valid = list(citation_check["valid"])
    citation_count = len(valid)
    support_rate = (
        len(cited_supported) / citation_count
        if citation_count
        else 0.0
    )
    if invalid:
        status = "invalid_citations"
    elif not valid:
        status = "missing_citations"
    elif unsupported:
        status = "weak_evidence"
    elif cited_supported:
        status = "supported"
    else:
        status = "citations_present"
    return {
        "status": status,
        "valid": valid,
        "invalid": invalid,
        "supported_citations": sorted(cited_supported),
        "unsupported": unsupported,
        "matches": matched,
        "support_rate": round(support_rate, 4),
        "threshold": MIN_GROUNDING_SCORE,
    }
