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


EVIDENCE_FIELDS = (
        "title",
        "phenomenon",
        "symptoms",
        "causes",
        "troubleshooting",
        "solutions",
        "commands",
        "tags",
)


def _case_evidence_units(case: Mapping[str, object]) -> list[str]:
    units: list[str] = []
    for key in EVIDENCE_FIELDS:
        value = case.get(key, "")
        if isinstance(value, Sequence) and not isinstance(value, str):
            units.extend(
                str(item).strip()
                for item in value
                if str(item).strip()
            )
        else:
            text = str(value).strip()
            if text:
                units.append(text)
    return [item for item in units if _normalized(item)]


def _best_claim_evidence(
    sentence_tokens: set[str],
    units: Sequence[str],
) -> tuple[float, list[int]]:
    """选择最多两条最相关证据单元，减少长案例带来的噪声稀释。"""
    ranked: list[tuple[int, int]] = []
    for index, unit in enumerate(units):
        overlap = len(sentence_tokens & _evidence_tokens(unit))
        if overlap:
            ranked.append((overlap, index))
    if not ranked:
        return 0.0, []
    ranked.sort(reverse=True)
    strongest = ranked[0][0]
    chosen = [index for overlap, index in ranked[:2] if overlap >= max(1, strongest // 2)]
    evidence_tokens: set[str] = set()
    for index in chosen:
        evidence_tokens.update(_evidence_tokens(units[index]))
    return len(sentence_tokens & evidence_tokens) / max(1, len(sentence_tokens)), chosen


def _strength(score: float, threshold: float) -> str:
    if score >= max(0.18, threshold * 2):
        return "strong"
    if score >= threshold:
        return "medium"
    return "weak"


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
    *,
    min_score: float = MIN_GROUNDING_SCORE,
) -> dict[str, object]:
    """检查引用是否存在，以及带引用的实质陈述是否与对应案例有证据重合。"""
    threshold = max(0.0, float(min_score))
    reference_list = [str(item) for item in references]
    citation_check = validate_case_citations(answer, reference_list)
    case_map = {
        str(case.get("id", "")).casefold(): case
        for case in candidates
        if str(case.get("id", "")).strip()
    }
    unsupported: list[dict[str, object]] = []
    matched: list[dict[str, object]] = []
    sentence_scores: list[float] = []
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
            units = _case_evidence_units(case)
            ratio, chosen_units = _best_claim_evidence(
                sentence_tokens,
                units,
            )
            sentence_scores.append(ratio)
            item = {
                "case_id": cited_id,
                "overlap": round(ratio, 4),
                "strength": _strength(ratio, threshold),
                "evidence_units": [
                    units[index][:160]
                    for index in chosen_units
                ],
                "statement": sentence[:180],
            }
            if ratio < threshold:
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
    average_score = (
        sum(sentence_scores) / len(sentence_scores)
        if sentence_scores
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
        "grounding_score": round(average_score, 4),
        "confidence": (
            "strong"
            if average_score >= max(0.18, threshold * 2)
            else "medium"
            if average_score >= threshold
            else "weak"
            if sentence_scores
            else "none"
        ),
        "threshold": threshold,
    }
