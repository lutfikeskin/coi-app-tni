"""Parse GEICO-style memorandum physical-damage deductible schedules."""

from __future__ import annotations

import re
from typing import Any

from policyextract._util.vehicle import normalize_vin
from policyextract.ontology.normalization import coerce_limit_int
from policyextract.registry.capabilities import MEMO_PHYSICAL_DAMAGE, has_capability

from .coverage_text_candidates import _money_display, _page_lines
from .memo_text import normalize_memo_collapsed_text

_COMP_DED_RE = re.compile(
    r"comprehensive\s+deductible\s*\$?\s*([0-9][0-9,]*)",
    flags=re.IGNORECASE,
)
_COLL_DED_RE = re.compile(
    r"collision\s+deductible\s*\$?\s*([0-9][0-9,]*)",
    flags=re.IGNORECASE,
)

# A VIN the extraction did not list still means the row is not about one vehicle.
_VIN_SHAPE_RE = re.compile(r"[A-HJ-NPR-Z0-9]{17}", flags=re.IGNORECASE)


def _common_amount(values: set[int]) -> str | None:
    """A mixed schedule does not have a single policy deductible."""
    return _money_display(next(iter(values))) if len(values) == 1 else None


def _vin_positions(text: str, known_vins: set[str]) -> list[tuple[int, str]]:
    """Locate known VINs in collapsed text (handles TRANSIT1FDB… glue)."""
    found: list[tuple[int, str]] = []
    upper = text.upper()
    for vin in known_vins:
        start = 0
        while True:
            idx = upper.find(vin, start)
            if idx < 0:
                break
            found.append((idx, vin))
            start = idx + len(vin)
    found.sort(key=lambda item: item[0])
    return found


def extract_memo_physical_damage_schedule(
    processor,
    vehicles: list[dict] | None = None,
) -> dict[str, Any]:
    """Accept a deductible on an explicit VIN row, never fan it out to a list.

    Keep unlabeled amounts as unassigned rows for the operator. Reset at page
    boundaries. A second amount for the same vehicle/code is a disagreement,
    not permission to silently replace the first one.
    """
    known_vins = {
        normalize_vin(v.get("vin"))
        for v in (vehicles or [])
        if isinstance(v, dict) and normalize_vin(v.get("vin"))
    }
    amounts: dict[tuple[str, str | None], set[int]] = {}
    audit = []
    for page_index, lines in _page_lines(processor):
        text = "\n".join(normalize_memo_collapsed_text(line) for line in lines)
        hits = _vin_positions(text, known_vins)
        labels = sorted(
            (match.start(), match.end(), code, coerce_limit_int(match[1]))
            for code, pattern in (("COMP", _COMP_DED_RE), ("COLL", _COLL_DED_RE))
            for match in pattern.finditer(text)
        )
        previous_end = 0
        previous_code = None
        vin = None
        for start, end, code, amount in labels:
            group = [(pos, value) for pos, value in hits if previous_end <= pos < start]
            # One VIN and the deductible on the same printed line.
            between = text[group[0][0] + len(group[0][1]) : start] if group else ""
            explicit = len(group) == 1 and "\n" not in between and not _VIN_SHAPE_RE.search(between)
            if explicit:
                vin = group[0][1]
            elif group or code == previous_code or text[previous_end:start].strip(" -:|/"):
                vin = None
            # Only the adjacent second label of a pair can share the first one's VIN. On
            # the next line it may be a general amount, so it stays unassigned there.
            if amount is not None:
                amounts.setdefault((code, vin), set()).add(amount)
                audit.append(
                    {
                        "page_index": page_index,
                        "coverage_code": code,
                        "status": "vehicle_row" if vin else "assignment_required",
                    }
                )
            if not explicit:
                vin = None
            previous_end, previous_code = end, code

    coverages = []
    for (code, vin), values in amounts.items():
        for amount in sorted(values):
            coverages.append(
                {
                    "coverage_code": code,
                    "family": "physical_damage",
                    "limit_structure": "deductible_only",
                    "limits": {},
                    "deductible": amount,
                    "vehicle_vin": vin if len(values) == 1 else None,
                    "_backfill_source": "memo.physical_damage_schedule",
                }
            )
    out: dict[str, Any] = {"coverages": coverages}
    for code in ("COMP", "COLL"):
        totals = {r["deductible"] for r in coverages if r["coverage_code"] == code}
        out[f"{code.lower()}_deductible"] = _common_amount(totals)
    if audit:
        out["_audit"] = audit
    return out


def _coi_policy_rows(final: dict) -> list[dict]:
    summary = final.get("coi_summary")
    if not isinstance(summary, dict) or not isinstance(summary.get("policies"), list):
        return []
    return [row for row in summary["policies"] if isinstance(row, dict)]


def _resolve_coi_target_rows(final: dict) -> list[dict]:
    policies = _coi_policy_rows(final)
    if not policies:
        return []
    policy = final.get("policy") or {}
    policy_number = str(policy.get("policy_number") or "").strip().lower()
    if policy_number:
        matched = [
            row
            for row in policies
            if str(row.get("policy_number") or "").strip().lower() == policy_number
        ]
        if len(matched) == 1:
            return matched
        if matched:
            return []
    if len(policies) == 1:
        return [policies[0]]
    return []


def _record_coi_skip(final: dict, reason: str) -> None:
    final.setdefault("extraction_audit", {}).setdefault("memo_physical_damage", []).append(
        {
            "field": "coi_summary_policy_limits",
            "status": "skipped",
            "reason": reason,
            "policy_row_count": len(_coi_policy_rows(final)),
        }
    )


def apply_memo_physical_damage_repairs(
    final: dict,
    processor,
    *,
    policy_data_source: str,
    policy_type: str | None = None,
    document_type: str | None = None,
    target_rows: list[dict] | None = None,
) -> None:
    """Attach memo rows only on the bounded auto/package COI route."""
    if not has_capability(policy_type, MEMO_PHYSICAL_DAMAGE) or (
        document_type,
        policy_data_source,
    ) != ("memorandum", "coi_summary"):
        return

    result = extract_memo_physical_damage_schedule(
        processor,
        final.get("vehicles") or [],
    )
    audit = result.pop("_audit", None)
    if audit:
        final.setdefault("extraction_audit", {})["memo_physical_damage"] = audit

    rows = None
    if policy_data_source == "coi_summary":
        rows = _resolve_coi_target_rows(final) if target_rows is None else target_rows
        if not rows:
            _record_coi_skip(
                final,
                "ambiguous_policy_rows"
                if len(_coi_policy_rows(final)) > 1
                else "missing_policy_target",
            )
            return

    coverages = result.get("coverages") or []
    existing = []
    supported = {
        (r["coverage_code"], r["vehicle_vin"], r["deductible"])
        for r in coverages
        if r["vehicle_vin"]
    }
    # The model may repeat a general deductible on every VIN, even on a
    # scanned memo with no usable local text. Keep all distinct financial
    # facts but require the operator to confirm any unsupported assignment.
    unassigned = []
    for row in final.get("coverages") or ():
        if isinstance(row, dict) and row.get("coverage_code") in {"COMP", "COLL", "APD"}:
            key = (
                row["coverage_code"],
                normalize_vin(row.get("vehicle_vin")),
                coerce_limit_int(row.get("deductible")),
            )
            if key not in supported:
                row = {**row, "vehicle_vin": None}
                if row in unassigned:
                    continue
                unassigned.append(row)
        existing.append(row)

    if coverages:
        existing_keys = {
            (
                c.get("coverage_code"),
                normalize_vin(c.get("vehicle_vin")),
                coerce_limit_int(c.get("deductible")),
            )
            for c in existing
            if isinstance(c, dict)
        }
        for row in coverages:
            key = (row["coverage_code"], row["vehicle_vin"], row["deductible"])
            if key in existing_keys:
                continue
            entry = {k: v for k, v in row.items() if k != "_backfill_source"}
            existing.append(entry)
            existing_keys.add(key)
            final.setdefault("extraction_audit", {}).setdefault("backfilled_coverages", []).append(
                {
                    "coverage_code": entry.get("coverage_code"),
                    "vehicle_vin": entry.get("vehicle_vin"),
                    "source": row.get("_backfill_source"),
                }
            )
    final["coverages"] = existing

    policy = final.setdefault("policy", {})
    if result.get("comp_deductible") and not policy.get("comp_deductible"):
        policy["comp_deductible"] = result["comp_deductible"]
    if result.get("coll_deductible") and not policy.get("coll_deductible"):
        policy["coll_deductible"] = result["coll_deductible"]

    if policy_data_source == "coi_summary":
        for row in rows or []:
            limits = row.get("limits")
            if not isinstance(limits, dict):
                limits = {}
                row["limits"] = limits
            if result.get("comp_deductible") and not limits.get("comp_deductible"):
                limits["comp_deductible"] = result["comp_deductible"]
            if result.get("coll_deductible") and not limits.get("coll_deductible"):
                limits["coll_deductible"] = result["coll_deductible"]
