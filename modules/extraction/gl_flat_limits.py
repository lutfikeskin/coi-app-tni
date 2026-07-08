"""Repair explicit CGL section limits from local PDF text into flat policy fields."""

from __future__ import annotations

import re
from typing import Any

from core.coverage_normalization import parse_slash_limits

from .coverage_text_candidates import _money_value, _page_lines


_SECTION_START_RE = re.compile(
    r"\b("
    r"commercial\s+general\s+liability\s+coverage\s+part|"
    r"limited\s+general\s+liability|"
    r"schedule\s+of\s+commercial\s+general\s+liability|"
    r"motor\s+truck\s+general\s+liability"
    r")\b",
    flags=re.IGNORECASE,
)
_SECTION_END_RE = re.compile(
    r"\b("
    r"cargo\s+coverage|"
    r"active\s+vehicles|"
    r"active\s+drivers|"
    r"subtotal\s+policy\s+premium|"
    r"rated\s+drivers"
    r")\b",
    flags=re.IGNORECASE,
)
_LABEL_PATTERNS = (
    (
        "gl_occurrence_limit",
        re.compile(r"each\s+occurrence(?:\s+limit)?", flags=re.IGNORECASE),
    ),
    (
        "gl_general_aggregate",
        re.compile(r"general\s+aggregate(?:\s+limit)?", flags=re.IGNORECASE),
    ),
    (
        "gl_products_completed_operations_aggregate",
        re.compile(
            r"products?\s*(?:/|-|\s+)\s*completed\s+operations\s+aggregate"
            r"(?:\s+limit)?",
            flags=re.IGNORECASE,
        ),
    ),
)


def _money_display(amount: int | None) -> str | None:
    if amount is None:
        return None
    return f"${amount:,}"


def _snippet(text: str, index: int, width: int = 240) -> str:
    half = width // 2
    start = max(0, index - half)
    end = min(len(text), start + width)
    return text[start:end].strip()


def _section_chunks(lines: list[str]) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    in_section = False

    for line in lines:
        segment = line
        if not in_section:
            start_match = _SECTION_START_RE.search(line)
            if not start_match:
                continue
            segment = line[start_match.start():]
            current = []
            in_section = True

        end_match = _SECTION_END_RE.search(segment)
        if end_match:
            before_end = segment[: end_match.start()]
            if before_end.strip():
                current.append(before_end)
            if current:
                chunks.append(" ".join(current))
            current = []
            in_section = False
            continue

        if segment.strip():
            current.append(segment)

    if current:
        chunks.append(" ".join(current))
    return chunks


def _record_limit(
    out: dict[str, Any],
    audit: list[dict[str, Any]],
    *,
    field: str,
    amount: int | None,
    page_index: int,
    matched_text: str,
) -> None:
    if amount is None or field in out:
        return
    out[field] = _money_display(amount)
    audit.append({
        "field": field,
        "page_index": page_index,
        "matched_text": matched_text[:240],
    })


def _extract_labeled_limits(
    out: dict[str, Any],
    audit: list[dict[str, Any]],
    *,
    text: str,
    page_index: int,
) -> None:
    for field, pattern in _LABEL_PATTERNS:
        if field in out:
            continue
        match = pattern.search(text)
        if not match:
            continue
        amount = _money_value(text[match.end():])
        _record_limit(
            out,
            audit,
            field=field,
            amount=amount,
            page_index=page_index,
            matched_text=_snippet(text, match.start()),
        )


def extract_general_liability_flat_limits(processor, policy_type: str) -> dict[str, Any]:
    """Extract explicit CGL section limits as flat policy repair fields."""
    if policy_type not in {"commercial_auto", "general_liability", "bop", "commercial_package"}:
        return {}

    out: dict[str, Any] = {}
    audit: list[dict[str, Any]] = []
    for page_index, lines in _page_lines(processor):
        for chunk in _section_chunks(lines):
            occurrence, aggregate = parse_slash_limits(chunk)
            _record_limit(
                out,
                audit,
                field="gl_occurrence_limit",
                amount=occurrence,
                page_index=page_index,
                matched_text=chunk,
            )
            _record_limit(
                out,
                audit,
                field="gl_general_aggregate",
                amount=aggregate,
                page_index=page_index,
                matched_text=chunk,
            )
            _extract_labeled_limits(
                out,
                audit,
                text=chunk,
                page_index=page_index,
            )
    if audit:
        out["_audit"] = audit
    return out
