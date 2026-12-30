"""Repair explicit CGL section limits from local PDF text into flat policy fields."""

from __future__ import annotations

import re
from typing import Any

from policyextract._logging import logger
from policyextract.ontology.limits import (
    GL_FLAT_REPAIR_FIELDS,
    derive_legacy_gl_flat_fields,
    has_general_liability_from_flat,
)
from policyextract.ontology.normalization import coerce_limit_int
from policyextract.registry.capabilities import GL_FLAT_LIMIT_REPAIR, has_capability

from .coverage_text_candidates import _page_lines
from .memo_text import normalize_memo_collapsed_text

_SECTION_START_RE = re.compile(
    r"\b("
    r"commercial\s+general\s+liability\s+declarations|"
    r"general\s+liability\s+declarations|"
    r"cgl\s+declarations|"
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
    (
        "gl_personal_adv_limit",
        re.compile(
            r"personal\s*(?:&|and)\s*adv(?:ertising)?\s*injury(?:\s+limit)?",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "gl_fire_damage_limit",
        re.compile(
            r"(?:damage\s+to\s+(?:premises\s+)?rented\s+(?:to\s+you|premises)|"
            r"fire\s+(?:damage|legal\s+liability))(?:\s*\([^)]*\))?(?:\s+limit)?",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "gl_med_exp_limit",
        re.compile(
            r"med(?:ical)?\s+exp(?:ense)?(?:\s*\([^)]*\))?(?:\s+limit)?",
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

    for raw_line in lines:
        line = normalize_memo_collapsed_text(raw_line)
        segment = line
        if not in_section:
            start_match = _SECTION_START_RE.search(line)
            if not start_match:
                continue
            segment = line[start_match.start() :]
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
    audit.append(
        {
            "field": field,
            "page_index": page_index,
            "matched_text": matched_text[:240],
        }
    )


# Both labeled limits and slash pairs need a dollar sign, grouped thousands
# or a scale suffix. Bare digits can be dates, form numbers or class codes.
_GL_MONEY_TOKEN = (
    r"(?:"
    r"\$\s*[0-9][0-9,]*(?:\.\d+)?(?:\s*[kmb])?"
    r"|[0-9][0-9,]*(?:\.\d+)?\s*[kmb]"
    r"|[1-9][0-9]{0,2}(?:,[0-9]{3})+(?:\.\d+)?"
    r")"
)
_LIMIT_AMOUNT_RE = re.compile(
    # Collapsed memo columns can place a dollar sign directly after another amount.
    # Accept a bare amount after a slash only as the second half of a money pair.
    rf"(?:(?=\$)|(?<![A-Za-z0-9$/.-]))({_GL_MONEY_TOKEN})"
    rf"(?:\s*/\s*({_GL_MONEY_TOKEN}))?(?![A-Za-z0-9]|[.,]\d)",
    flags=re.IGNORECASE,
)
_EXCLUDED_OR_NON_NUMERIC_RE = re.compile(
    r"^\s*(?:[:\-–—]\s*)?(?:"
    r"excluded|not\s+covered|not\s+applicable|n\s*/\s*a|nil|none|included|incl\.?"
    r")\b",
    flags=re.IGNORECASE,
)
_COLUMN_HEADER_GAP_RE = re.compile(r"^[\s\-–—/|]*$")
_TAIL_STOP_RE = re.compile(
    r"\b("
    r"(?:total|advance|estimated|annual|deposit|minimum|policy|coverage|subtotal)\s+"
    r"(?:advance\s+|annual\s+|policy\s+|deposit\s+|estimated\s+)?premium|"
    r"premium|"
    r"deductible(?:\s+liability)?|"
    r"self[- ]insured\s+retention|"
    r"sir|"
    r"retroactive\s+date|"
    r"schedule\s+of\s+(?:classifications|forms|endorsements|hazards|locations)|"
    r"classifications?\s+schedule|"
    r"class\s+code|"
    r"endorsements?\s+(?:and\s+forms|attached|schedule)|"
    r"forms?\s+and\s+endorsements?|"
    r"policy\s+fee|terrorism|surcharge|taxes?\s+and\s+fees?|"
    r"exposure|payroll|gross\s+sales|receipts"
    r")\b",
    flags=re.IGNORECASE,
)


def _truncate_at_stop(text: str) -> str:
    stop = _TAIL_STOP_RE.search(text or "")
    return (text or "")[: stop.start()] if stop else (text or "")


def _all_limit_amounts(text: str) -> list[int]:
    values: list[int] = []
    for match in _LIMIT_AMOUNT_RE.finditer(text or ""):
        for raw in match.groups():
            amount = coerce_limit_int(raw)
            if amount is not None:
                values.append(amount)
    return values


def _extract_labeled_limits(
    out: dict[str, Any],
    audit: list[dict[str, Any]],
    *,
    text: str,
    page_index: int,
) -> None:
    matches: list[tuple[int, int, str]] = []
    for field, pattern in _LABEL_PATTERNS:
        match = pattern.search(text)
        if match:
            matches.append((match.start(), match.end(), field))
    if not matches:
        return
    matches.sort(key=lambda item: (item[0], -item[1]))

    # Keep non-overlapping label matches in document order.
    ordered: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, field in matches:
        if start < last_end:
            continue
        ordered.append((start, end, field))
        last_end = end

    # Group only adjacent headers separated by pure column punctuation/whitespace
    # (collapsed multi-column schedules like GEICO memorandums). Any explicit
    # non-numeric/excluded marker, limit value, or unrelated stop marker breaks
    # the run so excluded coverages never absorb neighboring limits or premiums.
    resolved: dict[str, tuple[int, int]] = {}
    idx = 0
    while idx < len(ordered):
        run = [ordered[idx]]
        while idx + 1 < len(ordered):
            gap = text[ordered[idx][1] : ordered[idx + 1][0]]
            if not _COLUMN_HEADER_GAP_RE.fullmatch(gap):
                break
            idx += 1
            run.append(ordered[idx])
        next_start = ordered[idx + 1][0] if idx + 1 < len(ordered) else len(text)
        raw_tail = text[run[-1][1] : next_start]
        if _EXCLUDED_OR_NON_NUMERIC_RE.match(raw_tail):
            idx += 1
            continue
        bounded_tail = _truncate_at_stop(raw_tail)
        amounts = _all_limit_amounts(bounded_tail)
        if len(run) == 1:
            if amounts:
                resolved[run[0][2]] = (amounts[0], run[0][0])
        elif len(amounts) == len(run):
            for (start, _end, field), amount in zip(run, amounts, strict=True):
                resolved[field] = (amount, start)
        elif len(amounts) == 1:
            # Earlier header(s) in the run were blank; only assign to the final
            # header when the amount appears directly after it with no intervening
            # unrelated prose.
            first_match = _LIMIT_AMOUNT_RE.search(bounded_tail)
            if first_match and _COLUMN_HEADER_GAP_RE.fullmatch(
                bounded_tail[: first_match.start()].replace(":", " ")
            ):
                resolved[run[-1][2]] = (amounts[0], run[-1][0])
        idx += 1

    # Record in canonical _LABEL_PATTERNS order for deterministic audit output.
    for field, _pattern in _LABEL_PATTERNS:
        if field in out or field not in resolved:
            continue
        amount, start = resolved[field]
        _record_limit(
            out,
            audit,
            field=field,
            amount=amount,
            page_index=page_index,
            matched_text=_snippet(text, start),
        )


_GL_SLASH_LIMIT_RE = re.compile(
    rf"(?<![A-Za-z0-9/.-])({_GL_MONEY_TOKEN})\s*/\s*({_GL_MONEY_TOKEN})(?![A-Za-z0-9/.-])",
    flags=re.IGNORECASE,
)
_MIN_GL_SLASH_LIMIT = 10_000


def _extract_gl_slash_limits(text: str) -> tuple[int | None, int | None]:
    """Parse genuine monetary GL slash limits (e.g. $1,000,000/$2,000,000 or 1M/2M).

    Ignores calendar dates (01/01/2026, 2026/01/01, 01/01/26) and form edition
    codes (04/13) by requiring explicit monetary formatting on both halves and
    rejecting non-limit small integers.
    """
    for match in _GL_SLASH_LIMIT_RE.finditer(text or ""):
        left = coerce_limit_int(match.group(1))
        right = coerce_limit_int(match.group(2))
        if (
            left is not None
            and right is not None
            and left >= _MIN_GL_SLASH_LIMIT
            and right >= _MIN_GL_SLASH_LIMIT
        ):
            return left, right
    return None, None


def extract_general_liability_flat_limits(processor, policy_type: str) -> dict[str, Any]:
    """Extract explicit CGL section limits as flat policy repair fields."""
    if not has_capability(policy_type, GL_FLAT_LIMIT_REPAIR):
        return {}

    out: dict[str, Any] = {}
    audit: list[dict[str, Any]] = []
    sections_seen = 0
    for page_index, lines in _page_lines(processor):
        chunks = _section_chunks(lines)
        sections_seen += len(chunks)
        for chunk in chunks:
            _extract_labeled_limits(
                out,
                audit,
                text=chunk,
                page_index=page_index,
            )
            if "gl_occurrence_limit" not in out or "gl_general_aggregate" not in out:
                occurrence, aggregate = _extract_gl_slash_limits(chunk)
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
    if sections_seen and not audit:
        audit.append(
            {
                "field": "gl_section",
                "status": "detected_no_limits",
                "page_index": None,
                "matched_text": f"sections={sections_seen}",
            }
        )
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
        if len(matched) == 1:
            return matched
        if matched:
            return []
    if len(policies) == 1:
        return [policies[0]]
    return []


def _record_ambiguous_coi_gl_skip(final: dict, policy_row_count: int) -> None:
    logger.warning(
        "Skipped GL flat repairs for COI summary: ambiguous policy rows (%s)",
        policy_row_count,
    )
    final.setdefault("extraction_audit", {}).setdefault("general_liability_text_limits", []).append(
        {
            "field": "coi_summary_policy_limits",
            "status": "skipped",
            "reason": "ambiguous_policy_rows",
            "policy_row_count": policy_row_count,
        }
    )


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
        final.setdefault("extraction_audit", {})["general_liability_text_limits"] = gl_audit
    if not repairs:
        return

    policy = final.setdefault("policy", {})
    applied = False

    if policy_data_source == "coi_summary":
        summary = final.get("coi_summary")
        policies = []
        if isinstance(summary, dict):
            policies = [row for row in (summary.get("policies") or []) if isinstance(row, dict)]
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

    if applied and (policy_data_source == "coi_summary" or has_general_liability_from_flat(policy)):
        policy["has_general_liability"] = has_general_liability_from_flat(policy)
