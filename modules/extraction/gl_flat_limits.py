"""Repair explicit CGL section limits from local PDF text into flat policy fields."""

from __future__ import annotations

from typing import Any

from core.coverage_normalization import parse_slash_limits

from .coverage_text_candidates import _money_value, _page_lines


def _money_display(amount: int | None) -> str | None:
    if amount is None:
        return None
    return f"${amount:,}"


def extract_general_liability_flat_limits(processor, policy_type: str) -> dict[str, Any]:
    """Extract explicit CGL section limits as flat policy repair fields."""
    if policy_type not in {"commercial_auto", "general_liability", "bop", "commercial_package"}:
        return {}

    out: dict[str, Any] = {}
    audit: list[dict[str, Any]] = []
    for page_index, lines in _page_lines(processor):
        in_gl_section = False
        for line in lines:
            lower = line.lower()
            if (
                "commercial general liability coverage part" in lower
                or "limited general liability" in lower
            ):
                in_gl_section = True
                occurrence, aggregate = parse_slash_limits(line)
                if occurrence and "gl_occurrence_limit" not in out:
                    out["gl_occurrence_limit"] = _money_display(occurrence)
                    audit.append({
                        "field": "gl_occurrence_limit",
                        "page_index": page_index,
                        "matched_text": line[:240],
                    })
                if aggregate and "gl_general_aggregate" not in out:
                    out["gl_general_aggregate"] = _money_display(aggregate)
                    audit.append({
                        "field": "gl_general_aggregate",
                        "page_index": page_index,
                        "matched_text": line[:240],
                    })
                continue
            if not in_gl_section:
                continue
            if "subtotal policy premium" in lower or lower.startswith("rated drivers"):
                in_gl_section = False
                continue

            amount = _money_value(line)
            if not amount:
                continue
            if (
                "each occurrence" in lower
                and "gl_occurrence_limit" not in out
            ):
                out["gl_occurrence_limit"] = _money_display(amount)
                audit.append({
                    "field": "gl_occurrence_limit",
                    "page_index": page_index,
                    "matched_text": line[:240],
                })
            elif (
                "general aggregate" in lower
                and "gl_general_aggregate" not in out
            ):
                out["gl_general_aggregate"] = _money_display(amount)
                audit.append({
                    "field": "gl_general_aggregate",
                    "page_index": page_index,
                    "matched_text": line[:240],
                })
            elif (
                "products" in lower
                and "completed operations" in lower
                and "aggregate" in lower
                and "gl_products_completed_operations_aggregate" not in out
            ):
                out["gl_products_completed_operations_aggregate"] = _money_display(amount)
                audit.append({
                    "field": "gl_products_completed_operations_aggregate",
                    "page_index": page_index,
                    "matched_text": line[:240],
                })
    if audit:
        out["_audit"] = audit
    return out
