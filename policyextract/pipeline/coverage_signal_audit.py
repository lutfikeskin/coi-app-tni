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

    all_audit_patterns = tuple(
        pattern for entry in vocabulary.values() for pattern in (entry.get("audit_patterns") or [])
    )
    signals: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for page_index, text in _page_texts(processor):
        for code, entry in vocabulary.items():
            key = (code, page_index)
            if key in seen:
                continue
            chosen_match: re.Match[str] | None = None
            chosen_declined = True
            chosen_rank = -1
            max_rank = 3 if code in {"UM_CSL", "UIM_CSL"} else 1
            for pattern in entry.get("audit_patterns") or []:
                for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                    um_bi_only = code == "AUTO_LIAB_BI" and _match_is_um_uim_bodily_injury(
                        text, match.start(), match.end()
                    )
                    clause = _extract_signal_clause(
                        text,
                        match.start(),
                        match.end(),
                        boundary_patterns=all_audit_patterns,
                    )
                    declined = _clause_indicates_declined(clause)
                    rank = _signal_match_rank(
                        code,
                        clause,
                        declined=declined,
                        um_bi_only=um_bi_only,
                    )
                    if chosen_match is None or rank > chosen_rank:
                        chosen_match = match
                        chosen_declined = declined
                        chosen_rank = rank
                        if chosen_rank >= max_rank:
                            break
                if chosen_rank >= max_rank:
                    break
            if chosen_match is None:
                continue
            seen.add(key)
            signals.append(
                {
                    "signal_id": f"{code.lower()}:{page_index}:{len(signals)}",
                    "expected_codes": [code],
                    "label": code,
                    "matched_text": _compact_match_text(
                        text, chosen_match.start(), chosen_match.end()
                    ),
                    "declined_in_source": chosen_declined,
                    "page_index": page_index,
                    "confidence": "medium",
                    "requires_limit": bool(entry.get("requires_limit")),
                }
            )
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


_NON_DECLINE_WAIVER_RE = re.compile(
    r"\b(?:(?:glass|collision|comprehensive)\s+)?deductible(?:\s+(?:is|may\s+be|will\s+be))?\s+waived\b"
    r"|\bwaived\s+(?:for|on|if)\s+[a-z0-9\s-]{1,40}\b"
    r"|\b(?:subrogation|waiting\s+period)\s+waived\b",
    flags=re.IGNORECASE,
)
_DECLINED_SIGNAL_RE = re.compile(
    r"(?<!\bnot\s)\b(?:rejected|declined|waived|excluded)\b"
    r"|\b(?:not\s+covered|no\s+cov(?:erage)?|not\s+selected|not\s+purchased)\b",
    flags=re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(r"[|;\r\n]")
_UM_UIM_BI_PHRASE_RE = re.compile(
    r"\b(?:(?:uninsured|underinsured)\s+motorists?|um/uim)\s+bodily\s+injury\b",
    flags=re.IGNORECASE,
)
_STANDALONE_BI_RE = re.compile(r"\b(?:bodily\s+injury|bi\s+liability)\b", flags=re.IGNORECASE)
_UM_EXPLICIT_CSL_RE = re.compile(
    r"\b(?:(?:uninsured|underinsured)\s+motorists?|um/uim|um|uim)\b(?:\s*[:—–-]\s*|\s+)(?:[a-z0-9/$,.:—–-]+\s+){0,4}(?:combined\s+single\s+limit|csl)\b",
    flags=re.IGNORECASE,
)


def _extract_signal_clause(
    text: str,
    start: int,
    end: int,
    *,
    boundary_patterns: tuple[str, ...] = (),
) -> str:
    """Return the normalized single-line clause belonging to one coverage match.

    Stops before any subsequent coverage label on the same line so multi-column
    rows like ``Comprehensive $500 deductible Collision rejected`` do not let a
    later coverage's status or limit text bleed into an earlier coverage.
    """
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    tail = text[start:line_end]
    clause = _CLAUSE_SPLIT_RE.split(tail, maxsplit=1)[0]
    match_end = end - start
    # Keep "Uninsured/Underinsured Motorist Bodily Injury" intact before looking
    # for the next coverage column on the same line.
    um_bi_match = _UM_UIM_BI_PHRASE_RE.match(clause)
    if um_bi_match and um_bi_match.end() > match_end:
        match_end = um_bi_match.end()
    after_match = clause[match_end:]
    if boundary_patterns and after_match:
        earliest_next = len(after_match)
        for pattern in boundary_patterns:
            next_match = re.search(pattern, after_match, flags=re.IGNORECASE)
            if next_match and next_match.start() < earliest_next:
                earliest_next = next_match.start()
        clause = clause[: match_end + earliest_next]
    return re.sub(r"\s+", " ", clause).strip()


def _clause_indicates_declined(clause: str) -> bool:
    cleaned = _NON_DECLINE_WAIVER_RE.sub(" ", clause)
    return bool(cleaned and _DECLINED_SIGNAL_RE.search(cleaned))


def _signal_match_rank(
    code: str,
    clause: str,
    *,
    declined: bool,
    um_bi_only: bool,
) -> int:
    """Rank occurrences on a page so stricter obligations beat generic headers."""
    if declined or um_bi_only:
        return 0
    if code in {"UM_CSL", "UIM_CSL"}:
        if _UM_EXPLICIT_CSL_RE.search(clause):
            return 3
        lowered = clause.lower()
        if "statutory" in lowered or "state minimum" in lowered:
            return 2
    return 1


def signal_omission_still_unresolved(
    entry: dict[str, Any],
    coverages: list[dict[str, Any]],
) -> bool:
    """Re-check a recorded coverage_signal_audit omission against current coverages.

    Prevents stale pre-verification omissions from forcing REVIEW after targeted
    verification repairs the missing coverage or limit.
    """
    reason = entry.get("reason")
    if reason not in {"missing_coverage", "missing_limit"}:
        return False
    expected_codes = [code for code in entry.get("expected_codes") or [] if isinstance(code, str)]
    if not expected_codes:
        return True
    coverage_rows = [row for row in (coverages or []) if isinstance(row, dict)]
    matching_rows = [
        row
        for row in coverage_rows
        if any(_row_satisfies_expected_code(row, code, entry) for code in expected_codes)
    ]
    if reason == "missing_coverage":
        return not matching_rows
    return not matching_rows or not any(_has_any_limit(row) for row in matching_rows)


def _is_declined_signal(signal: dict[str, Any]) -> bool:
    if "declined_in_source" in signal:
        return bool(signal.get("declined_in_source"))
    matched_text = str(signal.get("matched_text") or "")
    clause = _CLAUSE_SPLIT_RE.split(matched_text, maxsplit=1)[0]
    normalized = re.sub(r"\s+", " ", clause).strip()
    cleaned = _NON_DECLINE_WAIVER_RE.sub(" ", normalized)
    return bool(cleaned and _DECLINED_SIGNAL_RE.search(cleaned))


def _match_is_um_uim_bodily_injury(text: str, start: int, end: int) -> bool:
    """Return True when a Bodily Injury match sits inside a UM/UIM Bodily Injury phrase."""
    window_start = max(0, start - 36)
    window = text[window_start:end]
    rel_start = start - window_start
    rel_end = end - window_start
    return any(
        um.start() <= rel_start and um.end() >= rel_end
        for um in _UM_UIM_BI_PHRASE_RE.finditer(window)
    )


def _is_um_uim_bodily_injury_only(signal: dict[str, Any], expected_codes: list[str]) -> bool:
    """True when an AUTO_LIAB_BI match only came from 'Uninsured/Underinsured Motorist Bodily Injury'."""
    if expected_codes != ["AUTO_LIAB_BI"]:
        return False
    matched_text = str(signal.get("matched_text") or "")
    if not _UM_UIM_BI_PHRASE_RE.search(matched_text):
        return False
    remainder = _UM_UIM_BI_PHRASE_RE.sub(" ", matched_text)
    return not _STANDALONE_BI_RE.search(remainder)


def _row_satisfies_expected_code(
    row: dict,
    expected_code: str,
    signal: dict[str, Any] | None = None,
) -> bool:
    code = row.get("coverage_code")
    if code == expected_code:
        return True
    if expected_code == "AUTO_LIAB_BI" and code == "AUTO_LIAB_CSL":
        return True
    if expected_code in {"UM_CSL", "UIM_CSL"} and code == expected_code.replace("_CSL", "_BI"):
        matched = str((signal or {}).get("matched_text") or "").lower()
        # A statutory UM/UIM row without amounts carries the benefit the text names. A
        # UM_BI/UIM_BI row with amounts still raises the gap when the text says statutory,
        # so amounts taken from law instead of the page keep reaching the statutory verifier check.
        if "statutory" in matched or "state minimum" in matched:
            return is_amountless_statutory_row(row)
        # Explicit CSL wording tied to the UM/UIM phrase requires UM_CSL/UIM_CSL;
        # general UM/UIM Bodily Injury text is legitimately satisfied by UM_BI/UIM_BI.
        return not _UM_EXPLICIT_CSL_RE.search(matched)
    return False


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
        if _is_declined_signal(signal) or _is_um_uim_bodily_injury_only(signal, expected_codes):
            continue
        matching_rows = [
            row
            for row in coverage_rows
            if any(_row_satisfies_expected_code(row, code, signal) for code in expected_codes)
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
