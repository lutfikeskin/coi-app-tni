"""Repair explicit CGL section limits from local PDF text into flat policy fields."""

from __future__ import annotations

import re
from typing import Any

from core.coverage_normalization import parse_slash_limits
from core.logger import logger
from core.policy_limits import (
    GL_FLAT_REPAIR_FIELDS,
    derive_legacy_gl_flat_fields,
    has_general_liability_from_flat,
)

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

# GEICO memoranda often collapse headers without whitespace (INCLSchedule, LIABILITYEach).
_COLLAPSED_HEADER_FIXES = (
    (re.compile(r"(?i)incl(?=schedule\b)"), "INCL "),
    (re.compile(r"(?i)aggregate(?=cargo\b)"), "aggregate "),
    (re.compile(r"(?i)limit(?=personal\b)"), "Limit "),
    (re.compile(r"(?i)limit(?=product)"), "Limit "),
    (re.compile(r"(?i)liability(?=each\b)"), "Liability "),
    (re.compile(r"(?i)coverage(?=motor\b)"), "Coverage "),
    (re.compile(r"(?i)refrigeration(?=\$)"), "Refrigeration "),
    (re.compile(r"(?i)deductible(?=\$)"), "deductible "),
    (re.compile(r"(?<=[a-z])(?=[A-Z])"), " "),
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


def _normalize_memo_collapsed_text(line: str) -> str:
    """Insert boundaries so section/label regexes match GEICO collapsed lines."""
    text = str(line or "")
    for pattern, replacement in _COLLAPSED_HEADER_FIXES:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()


def _section_chunks(lines: list[str]) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    in_section = False

    for raw_line in lines:
        line = _normalize_memo_collapsed_text(raw_line)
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
    sections_seen = 0
    for page_index, lines in _page_lines(processor):
        chunks = _section_chunks(lines)
        sections_seen += len(chunks)
        for chunk in chunks:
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
    if sections_seen and not audit:
        audit.append({
            "field": "gl_section",
            "status": "detected_no_limits",
            "page_index": None,
            "matched_text": f"sections={sections_seen}",
        })
    if audit:
        out["_audit"] = audit
    return out


def _clean_policy_number(value) -> str:
    return str(value or "").strip().lower()


def _apply_repairs_to_target(target: dict, repairs: dict) -> bool:
    changed = False
    for key in GL_FLAT_REPAIR_FIELDS:
        value = repairs.get(key)
        if value and not target.get(key):
            target[key] = value
            changed = True
    if changed:
        derive_legacy_gl_flat_fields(target)
    return changed


def _resolve_coi_summary_target_rows(final: dict) -> list[dict]:
    summary = final.get("coi_summary")
    if not isinstance(summary, dict):
        return []
    policies = [row for row in (summary.get("policies") or []) if isinstance(row, dict)]
    if not policies:
        return []

    policy_number = _clean_policy_number(final.get("policy", {}).get("policy_number"))
    if policy_number:
        matched = [
            row
            for row in policies
            if _clean_policy_number(row.get("policy_number")) == policy_number
        ]
        if matched:
            return matched
    if len(policies) == 1:
        return [policies[0]]
    return []


def _record_ambiguous_coi_gl_skip(final: dict, policy_row_count: int) -> None:
    logger.warning(
        "Skipped GL flat repairs for COI summary: ambiguous policy rows (%s)",
        policy_row_count,
    )
    final.setdefault("extraction_audit", {}).setdefault(
        "general_liability_text_limits", []
    ).append({
        "field": "coi_summary_policy_limits",
        "status": "skipped",
        "reason": "ambiguous_policy_rows",
        "policy_row_count": policy_row_count,
    })


def apply_gl_flat_repairs(
    final: dict,
    processor,
    policy_type: str,
    *,
    policy_data_source: str,
) -> None:
    """Extract CGL text limits and apply them to policy and COI summary rows."""
    repairs = extract_general_liability_flat_limits(processor, policy_type)
    gl_audit = repairs.pop("_audit", None)
    if gl_audit:
        final.setdefault("extraction_audit", {})[
            "general_liability_text_limits"
        ] = gl_audit
    if not repairs:
        return

    policy = final.setdefault("policy", {})
    applied = False

    if policy_data_source == "coi_summary":
        summary = final.get("coi_summary")
        policies = []
        if isinstance(summary, dict):
            policies = [
                row for row in (summary.get("policies") or []) if isinstance(row, dict)
            ]
        target_rows = _resolve_coi_summary_target_rows(final)
        if not target_rows:
            if len(policies) > 1:
                _record_ambiguous_coi_gl_skip(final, len(policies))
            return
        for row in target_rows:
            limits = row.get("limits")
            if not isinstance(limits, dict):
                limits = {}
                row["limits"] = limits
            if _apply_repairs_to_target(limits, repairs):
                applied = True
        if _apply_repairs_to_target(policy, repairs):
            applied = True
    else:
        applied = _apply_repairs_to_target(policy, repairs)

    if applied and (
        policy_data_source == "coi_summary"
        or has_general_liability_from_flat(policy)
    ):
        policy["has_general_liability"] = has_general_liability_from_flat(policy)
