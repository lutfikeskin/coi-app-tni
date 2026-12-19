"""Conservative no-token source evidence for reviewed extraction fields."""

from __future__ import annotations

import re
from typing import Any

TRACKED_EVIDENCE_FIELDS = (
    "carrier_name",
    "underwriter_name",
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "naic_number",
    "premium",
)


def _normal(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _snippet(text: str, start: int, end: int) -> str:
    left, right = max(0, start - 72), min(len(text), end + 96)
    return re.sub(r"\s+", " ", text[left:right]).strip()[:220]


def _repair_evidence(extraction_audit: dict) -> dict[str, list[dict[str, Any]]]:
    evidence: dict[str, list[dict[str, Any]]] = {}
    for key in (
        "general_liability_text_limits",
        "memo_cargo_reefer",
        "memo_physical_damage",
        "coverage_text_candidates",
    ):
        for row in extraction_audit.get(key) or []:
            if not isinstance(row, dict) or row.get("page_index") is None:
                continue
            field = row.get("field") or row.get("coverage_code")
            if not field:
                continue
            evidence.setdefault(str(field), []).append(
                {
                    "page_number": int(row["page_index"]) + 1,
                    "source": key,
                    "matched_text": str(row.get("matched_text") or "")[:220],
                }
            )
    return evidence


def build_field_evidence(processor, result: dict) -> dict[str, list[dict[str, Any]]]:
    """Return page evidence only for exact, unambiguous local-text matches.

    A missing evidence item means the local text could not safely prove the
    location. It does not lower the model confidence or alter extracted data.
    """
    policy = result.get("policy") if isinstance(result.get("policy"), dict) else {}
    pages: list[tuple[int, str]] = []
    try:
        page_count = processor.get_page_count()
    except Exception:
        page_count = 0
    for page_index in range(max(0, page_count)):
        text = processor.extract_text([page_index])
        if isinstance(text, str) and text.strip():
            pages.append((page_index, text))

    evidence = _repair_evidence(result.get("extraction_audit") or {})
    for field in TRACKED_EVIDENCE_FIELDS:
        value = policy.get(field)
        needle = _normal(value)
        if not needle or len(needle) < 3:
            continue
        matches: list[tuple[int, int, int, str]] = []
        for page_index, text in pages:
            start = _normal(text).find(needle)
            if start >= 0:
                # Locate the original-text occurrence for a reviewer-facing snippet.
                original_start = text.casefold().find(str(value).casefold())
                if original_start >= 0:
                    matches.append(
                        (page_index, original_start, original_start + len(str(value)), text)
                    )
        if len(matches) == 1:
            page_index, start, end, text = matches[0]
            evidence.setdefault(field, []).append(
                {
                    "page_number": page_index + 1,
                    "source": "local_exact_match",
                    "matched_text": _snippet(text, start, end),
                }
            )
    return evidence
