"""Deterministic warning-only audit for coverage text signals."""

from __future__ import annotations

import re
from typing import Any

from policyextract.ontology.normalization import is_amountless_statutory_row
from policyextract.ontology.registry import COVERAGE_REGISTRY
from policyextract.ontology.vocabulary import get_coverage_vocabulary_for_policy_type


def _page_texts(processor) -> list[tuple[int, str]]:
    try:
        page_count = processor.get_page_count()
    except Exception:
        page_count = 0

    texts: list[tuple[int, str]] = []
    for page_index in range(max(page_count, 0)):
        try:
            text = processor.extract_text([page_index])
        except Exception:
            text = ""
        if not isinstance(text, str):
            text = ""
        if text and text.strip():
            texts.append((page_index, text))
    return texts


def _compact_match_text(text: str, start: int, end: int, window: int = 48) -> str:
    left = max(0, start - window)
    right = min(len(text), end + window)
    snippet = re.sub(r"\s+", " ", text[left:right]).strip()
    return snippet[:160]


def collect_coverage_text_signals(processor, policy_type: str) -> list[dict[str, Any]]:
    """Return coverage-like text signals found by local PDF text extraction."""
    vocabulary = get_coverage_vocabulary_for_policy_type(policy_type)
    if not vocabulary:
        return []

    signals: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for page_index, text in _page_texts(processor):
        for code, entry in vocabulary.items():
            for pattern in entry.get("audit_patterns") or []:
                match = re.search(pattern, text, flags=re.IGNORECASE)
                if not match:
                    continue
                key = (code, page_index)
                if key in seen:
                    continue
                seen.add(key)
                signals.append(
                    {
                        "signal_id": f"{code.lower()}:{page_index}:{len(signals)}",
                        "expected_codes": [code],
                        "label": code,
                        "matched_text": _compact_match_text(text, match.start(), match.end()),
                        "page_index": page_index,
                        "confidence": "medium",
                        "requires_limit": bool(entry.get("requires_limit")),
                    }
                )
                break
    return signals


def _has_any_limit(row: dict) -> bool:
    code = row.get("coverage_code")
    allowed = COVERAGE_REGISTRY.get(code, {}).get("allowed_limits", [])
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    if any(limits.get(field) is not None for field in allowed):
        return True
    if row.get("deductible") is not None:
        return True
    descriptor = row.get("limit_descriptor")
    return bool(descriptor and str(descriptor).strip().lower() not in {"null", "none"})


def _row_satisfies_expected_code(row: dict, expected_code: str) -> bool:
    code = row.get("coverage_code")
    if code == expected_code:
        return True
    if expected_code == "AUTO_LIAB_BI" and code == "AUTO_LIAB_CSL":
        return True
    # A statutory UM/UIM row without amounts carries the benefit the text names. A
    # UM_BI/UIM_BI row with amounts still raises the gap, so amounts taken from law
    # instead of the page keep reaching the statutory verifier check.
    return (
        expected_code in {"UM_CSL", "UIM_CSL"}
        and code == expected_code.replace("_CSL", "_BI")
        and is_amountless_statutory_row(row)
    )


def audit_coverage_signal_gaps(
    signals: list[dict[str, Any]],
    coverages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare local text signals to structured coverages without mutating data."""
    if not signals:
        return []

    coverage_rows = [row for row in (coverages or []) if isinstance(row, dict)]
    warnings: list[dict[str, Any]] = []
    for signal in signals:
        expected_codes = [
            code for code in signal.get("expected_codes") or [] if isinstance(code, str)
        ]
        matching_rows = [
            row
            for row in coverage_rows
            if any(_row_satisfies_expected_code(row, code) for code in expected_codes)
        ]
        if not matching_rows:
            warnings.append(
                {
                    "severity": "warning",
                    "reason": "missing_coverage",
                    "signal_id": signal.get("signal_id"),
                    "label": signal.get("label"),
                    "expected_codes": expected_codes,
                    "matched_text": signal.get("matched_text"),
                    "page_index": signal.get("page_index"),
                    "confidence": signal.get("confidence"),
                }
            )
            continue
        if signal.get("requires_limit") and not any(_has_any_limit(row) for row in matching_rows):
            warnings.append(
                {
                    "severity": "warning",
                    "reason": "missing_limit",
                    "signal_id": signal.get("signal_id"),
                    "label": signal.get("label"),
                    "expected_codes": expected_codes,
                    "matched_text": signal.get("matched_text"),
                    "page_index": signal.get("page_index"),
                    "confidence": signal.get("confidence"),
                }
            )
    return warnings
