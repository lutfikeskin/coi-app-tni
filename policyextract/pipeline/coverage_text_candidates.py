"""Deterministic coverage candidates from visible PDF text.

These helpers are intentionally conservative. They repair only explicit,
ontology-valid coverage rows from local PDF text and record all decisions in
`extraction_audit.coverage_text_candidates`.
"""

from __future__ import annotations

import re
from typing import Any

from policyextract._util.vehicle import VIN_PATTERN, normalize_vin
from policyextract.ontology.normalization import (
    coerce_limit_int,
    enrich_coverage_from_registry,
    is_amountless_statutory_row,
)
from policyextract.ontology.registry import (
    is_coverage_allowed_for_policy_type,
    validate_coverage,
)
from policyextract.ontology.vocabulary import candidate_patterns_for_code
from policyextract.registry.capabilities import VEHICLE_SCHEDULE, has_capability

_MONEY_RE = re.compile(r"\$?\s*([0-9][0-9,]*(?:\.\d{2})?)")


def _clean_lines(text: str) -> list[str]:
    return [
        re.sub(r"\s+", " ", line).strip()
        for line in (text or "").splitlines()
        if line and line.strip()
    ]


def _page_lines(processor) -> list[tuple[int, list[str]]]:
    try:
        page_count = processor.get_page_count()
    except Exception:
        page_count = 0
    pages: list[tuple[int, list[str]]] = []
    for page_index in range(max(page_count, 0)):
        try:
            text = processor.extract_text([page_index])
        except Exception:
            text = ""
        if not isinstance(text, str):
            text = ""
        lines = _clean_lines(text)
        if lines:
            pages.append((page_index, lines))
    return pages


def _money_value(text: str) -> int | None:
    match = _MONEY_RE.search(text or "")
    if not match:
        return None
    return coerce_limit_int(match.group(1))


def _money_display(amount: int | None) -> str | None:
    if amount is None:
        return None
    return f"${amount:,}"


def _candidate(
    *,
    coverage_code: str,
    limits: dict[str, Any] | None = None,
    deductible: int | None = None,
    vehicle_vin: str | None = None,
    confidence: str = "high",
    page_index: int,
    matched_text: str,
    action: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out = {
        "coverage_code": coverage_code,
        "limits": limits or {},
        "deductible": deductible,
        "vehicle_vin": vehicle_vin,
        "confidence": confidence,
        "page_index": page_index,
        "matched_text": matched_text[:240],
        "source": "pdf_text_candidate",
        "action": action,
    }
    if metadata:
        out["metadata"] = metadata
    return out


def _sole_vehicle_vin(vehicles: list[dict]) -> str | None:
    vins = {
        vin
        for vin in (
            normalize_vin((vehicle or {}).get("vin"))
            for vehicle in (vehicles or [])
            if isinstance(vehicle, dict)
        )
        if vin
    }
    if len(vins) == 1:
        return next(iter(vins))
    return None


def _patterns_for_policy_type(policy_type: str) -> dict[str, dict[str, str]]:
    return {
        code: candidate_patterns_for_code(code, policy_type)
        for code in ("UM_CSL", "UIM_CSL", "RENTAL", "COMP", "COLL")
    }


def _matches(pattern: str | None, text: str) -> bool:
    return bool(pattern and re.search(pattern, text or "", flags=re.IGNORECASE))


def _extract_um_uim_candidates(
    page_index: int,
    lines: list[str],
    patterns: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for line in lines:
        amount = _money_value(line)
        if not amount:
            continue
        if _matches(patterns.get("UIM_CSL", {}).get("csl_line"), line):
            candidates.append(
                _candidate(
                    coverage_code="UIM_CSL",
                    limits={"combined_single_limit": amount},
                    page_index=page_index,
                    matched_text=line,
                    action="add_missing",
                )
            )
        elif _matches(patterns.get("UM_CSL", {}).get("csl_line"), line):
            candidates.append(
                _candidate(
                    coverage_code="UM_CSL",
                    limits={"combined_single_limit": amount},
                    page_index=page_index,
                    matched_text=line,
                    action="add_missing",
                )
            )
    return candidates


def _extract_rental_candidates(
    page_index: int,
    lines: list[str],
    patterns: dict[str, dict[str, str]],
    sole_vin: str | None,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    rental_patterns = patterns.get("RENTAL", {})
    per_day_pattern = rental_patterns.get("per_day_limit")
    max_pattern = rental_patterns.get("max_amount")
    for index, line in enumerate(lines):
        if "rental" not in line.lower():
            continue
        # The single-vehicle schedule can put its cap after the premium columns.
        # Never carry a match across the start of another vehicle schedule.
        end = len(lines) if sole_vin else min(len(lines), index + 8)
        for next_index in range(index + 1, end):
            if any(VIN_PATTERN.fullmatch(token) for token in re.split(r"\W+", lines[next_index])):
                end = next_index
                break
        window = " ".join(lines[index:end])
        per_day = (
            re.search(per_day_pattern, window, flags=re.IGNORECASE) if per_day_pattern else None
        )
        if not per_day:
            continue
        amount = coerce_limit_int(per_day.group(1))
        if not amount:
            continue
        max_amount = None
        max_match = re.search(max_pattern, window, flags=re.IGNORECASE) if max_pattern else None
        if max_match:
            max_amount = coerce_limit_int(max_match.group(1))
        candidates.append(
            _candidate(
                coverage_code="RENTAL",
                limits={"per_occurrence": amount},
                vehicle_vin=sole_vin,
                page_index=page_index,
                matched_text=window,
                action="replace_limit" if sole_vin else "suggest_only",
                metadata={"max_amount": max_amount} if max_amount else None,
            )
        )
        break
    return candidates


def _extract_physical_damage_candidates(
    page_index: int,
    lines: list[str],
    sole_vin: str | None,
    patterns: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        for code in ("COMP", "COLL"):
            if not _matches(patterns.get(code, {}).get("schedule_line"), line):
                continue
            window = " ".join(lines[index : min(len(lines), index + 5)])
            # A nearby premium or stated value is not a deductible. Require its
            # label directly before the amount, including split glass schedules.
            match = re.search(
                r"\bdeductible\s*[:\-]?\s*(\$?\s*[0-9][0-9,]*(?:\.00)?)(?=\s|/|$)",
                window,
                re.IGNORECASE,
            )
            amount = _money_value(match[1]) if match else None
            if amount is not None:
                candidates.append(
                    _candidate(
                        coverage_code=code,
                        deductible=amount,
                        vehicle_vin=sole_vin,
                        page_index=page_index,
                        matched_text=window,
                        action="add_missing" if sole_vin else "suggest_only",
                    )
                )
    return candidates


def extract_coverage_text_candidates(
    processor,
    policy_type: str,
    vehicles: list[dict],
) -> list[dict[str, Any]]:
    """Extract conservative coverage repair candidates from local PDF text."""
    if not has_capability(policy_type, VEHICLE_SCHEDULE):
        return []
    sole_vin = _sole_vehicle_vin(vehicles)
    patterns = _patterns_for_policy_type(policy_type)
    candidates: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for page_index, lines in _page_lines(processor):
        for candidate in (
            _extract_um_uim_candidates(page_index, lines, patterns)
            + _extract_rental_candidates(page_index, lines, patterns, sole_vin)
            + _extract_physical_damage_candidates(
                page_index,
                lines,
                sole_vin,
                patterns,
            )
        ):
            key = (
                candidate.get("coverage_code"),
                candidate.get("vehicle_vin"),
                tuple(sorted((candidate.get("limits") or {}).items())),
                candidate.get("deductible"),
                candidate.get("action"),
            )
            if key in seen:
                continue
            seen.add(key)
            candidates.append(candidate)
    return candidates


def _candidate_row(candidate: dict[str, Any]) -> dict[str, Any]:
    row = {
        "coverage_code": candidate.get("coverage_code"),
        "limits": dict(candidate.get("limits") or {}),
        "deductible": candidate.get("deductible"),
        "vehicle_vin": candidate.get("vehicle_vin"),
    }
    return enrich_coverage_from_registry(row)


def _audit_record(
    candidate: dict[str, Any], status: str, reason: str | None = None
) -> dict[str, Any]:
    record = {
        "coverage_code": candidate.get("coverage_code"),
        "action": candidate.get("action"),
        "status": status,
        "source": candidate.get("source"),
        "confidence": candidate.get("confidence"),
        "page_index": candidate.get("page_index"),
        "matched_text": candidate.get("matched_text"),
    }
    if candidate.get("vehicle_vin"):
        record["vehicle_vin"] = candidate.get("vehicle_vin")
    if candidate.get("limits"):
        record["limits"] = candidate.get("limits")
    if candidate.get("deductible") is not None:
        record["deductible"] = candidate.get("deductible")
    if candidate.get("metadata"):
        record["metadata"] = candidate.get("metadata")
    if reason:
        record["reason"] = reason
    return record


def _validate_candidate_row(row: dict[str, Any], policy_type: str) -> tuple[bool, str | None]:
    code = row.get("coverage_code")
    if not code:
        return False, "missing_coverage_code"
    if not is_coverage_allowed_for_policy_type(code, policy_type):
        return False, f"not_allowed_for_policy_type:{policy_type}"
    is_valid, reason = validate_coverage(row)
    return is_valid, reason


def _candidate_vehicle_identity(candidate: dict[str, Any]) -> str | None:
    """Return the normalized vehicle identity used for candidate de-duplication."""
    return normalize_vin(candidate.get("vehicle_vin"))


def _candidate_priority(candidate: dict[str, Any]) -> tuple[int, str, int]:
    """Stable source order for candidates that passed the text parser."""
    return (
        int(candidate.get("page_index") or 0),
        str(candidate.get("matched_text") or "").lower(),
        int(candidate.get("deductible") or 0),
    )


def _candidate_row_key(candidate: dict[str, Any]) -> tuple[str | None, str | None]:
    return (candidate.get("coverage_code"), _candidate_vehicle_identity(candidate))


def _existing_for_candidate(
    coverages: list[dict[str, Any]], candidate: dict[str, Any], single_vehicle: bool = False
) -> list[dict[str, Any]]:
    code = candidate.get("coverage_code")
    if candidate.get("action") == "replace_limit" and code == "RENTAL":
        # Require one existing rental row; never choose between vehicle rows.
        return [
            coverage
            for coverage in coverages
            if isinstance(coverage, dict) and coverage.get("coverage_code") == code
        ]

    vehicle_vin = _candidate_vehicle_identity(candidate)
    # A schedule hint must not duplicate an unassigned row. A sole vehicle
    # narrows the search, but does not establish which vehicle is covered.
    matching_vins = {vehicle_vin, None} if vehicle_vin and single_vehicle else {vehicle_vin}
    return [
        coverage
        for coverage in coverages
        if isinstance(coverage, dict)
        and _is_same_coverage(coverage, code)
        and normalize_vin(coverage.get("vehicle_vin")) in matching_vins
    ]


def _is_same_coverage(coverage: dict[str, Any], candidate_code: str | None) -> bool:
    code = coverage.get("coverage_code")
    if code == candidate_code:
        return True
    # A statutory UM/UIM row recoded from *_CSL to *_BI is still that benefit.
    return (
        candidate_code in {"UM_CSL", "UIM_CSL"}
        and code == candidate_code.replace("_CSL", "_BI")
        and is_amountless_statutory_row(coverage)
    )


def _apply_one_candidate(
    final: dict,
    audit: list[dict[str, Any]],
    coverages: list[dict[str, Any]],
    candidate: dict[str, Any],
    policy_type: str,
    single_vehicle: bool = False,
) -> None:
    action = candidate.get("action")
    row = _candidate_row(candidate)
    is_valid, reason = _validate_candidate_row(row, policy_type)
    if not is_valid:
        audit.append(_audit_record(candidate, "rejected", reason))
        return

    existing = _existing_for_candidate(coverages, candidate, single_vehicle)
    if action == "replace_limit":
        if not existing:
            audit.append(_audit_record(candidate, "suggested", "rental_existing_required"))
            return
        if len(existing) != 1:
            audit.append(_audit_record(candidate, "suggested", "rental_ambiguous_existing"))
            return

        current = existing[0]
        current_vin = normalize_vin(current.get("vehicle_vin"))
        source_vin = _candidate_vehicle_identity(candidate)
        if current_vin and source_vin and current_vin != source_vin:
            audit.append(_audit_record(candidate, "suggested", "rental_ambiguous_existing"))
            return
        candidate_limits = row.get("limits") or {}
        max_amount = coerce_limit_int((candidate.get("metadata") or {}).get("max_amount"))
        current_value = (current.get("limits") or {}).get("per_occurrence")
        current_amount = coerce_limit_int(current_value)
        daily_amount = candidate_limits.get("per_occurrence")
        if current_value not in (None, "") and (
            current_amount is None or current_amount not in (daily_amount, max_amount)
        ):
            audit.append(_audit_record(candidate, "suggested", "rental_limit_conflict"))
            return
        descriptor = f"{_money_display(daily_amount)} per day"
        if max_amount is not None:
            descriptor += f"; maximum {_money_display(max_amount)}"
        if (
            current.get("limits") != candidate_limits
            or current.get("limit_descriptor") != descriptor
        ):
            current["limits"] = candidate_limits
            current["limit_descriptor"] = descriptor
            audit.append(_audit_record(candidate, "applied", "replaced_limit"))
        else:
            audit.append(_audit_record(candidate, "skipped", "already_matching"))
        return

    if not existing:
        if candidate.get("coverage_code") in {"COMP", "COLL"}:
            # The schedule matcher only locates a deductible label. The VIN
            # it searches with is a hint, not a link printed in the document.
            row["vehicle_vin"] = None
        coverages.append(row)
        audit.append(_audit_record(candidate, "applied", "added_missing"))
        return

    audit.append(_audit_record(candidate, "skipped", "coverage_already_present"))


def apply_coverage_text_candidates(
    final: dict,
    candidates: list[dict[str, Any]],
    policy_type: str,
) -> None:
    """Apply at most one applicable candidate per coverage/vehicle identity."""
    if not candidates:
        return
    audit = final.setdefault("extraction_audit", {}).setdefault("coverage_text_candidates", [])
    coverages = final.setdefault("coverages", [])
    vehicles = final.get("vehicles")
    single_vehicle = isinstance(vehicles, list) and len(vehicles) == 1

    grouped: dict[tuple[str | None, str | None], list[dict[str, Any]]] = {}
    for candidate in candidates:
        if candidate.get("action") == "suggest_only":
            audit.append(_audit_record(candidate, "suggested", "ambiguous_candidate"))
            continue
        grouped.setdefault(_candidate_row_key(candidate), []).append(candidate)

    for group in grouped.values():
        ordered = sorted(group, key=_candidate_priority)
        winner = ordered[0]
        for duplicate in ordered[1:]:
            audit.append(_audit_record(duplicate, "skipped", "duplicate_candidate"))
        _apply_one_candidate(final, audit, coverages, winner, policy_type, single_vehicle)
