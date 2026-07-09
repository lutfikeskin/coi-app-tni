"""Parse GEICO-style memorandum physical-damage deductible schedules."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from core.coverage_normalization import coerce_limit_int
from utils.vehicle_utils import normalize_vin

from .coverage_text_candidates import _money_display, _page_lines
from .gl_flat_limits import _normalize_memo_collapsed_text


_COMP_DED_RE = re.compile(
    r"comprehensive\s+deductible\s*\$?\s*([0-9][0-9,]*)",
    flags=re.IGNORECASE,
)
_COLL_DED_RE = re.compile(
    r"collision\s+deductible\s*\$?\s*([0-9][0-9,]*)",
    flags=re.IGNORECASE,
)
_STANZA_RE = re.compile(
    r"comprehensive\s+deductible\s*\$?\s*[0-9][0-9,]*"
    r".{0,40}?"
    r"collision\s+deductible\s*\$?\s*[0-9][0-9,]*",
    flags=re.IGNORECASE | re.DOTALL,
)


def _modal_amount(values: list[int]) -> int | None:
    if not values:
        return None
    return Counter(values).most_common(1)[0][0]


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


def _stanza_deductibles(text: str) -> list[tuple[int, int | None, int | None]]:
    """Return (start_index, comp_ded, coll_ded) for each Comp+Coll stanza."""
    stanzas: list[tuple[int, int | None, int | None]] = []
    for match in _STANZA_RE.finditer(text):
        block = match.group(0)
        comp_match = _COMP_DED_RE.search(block)
        coll_match = _COLL_DED_RE.search(block)
        stanzas.append((
            match.start(),
            coerce_limit_int(comp_match.group(1)) if comp_match else None,
            coerce_limit_int(coll_match.group(1)) if coll_match else None,
        ))
    return stanzas


def extract_memo_physical_damage_schedule(
    processor,
    vehicles: list[dict] | None = None,
) -> dict[str, Any]:
    """Map VINs to Comp/Coll deductibles from ACTIVE VEHICLES schedule text.

    Each deductible stanza applies to VINs that appear after the previous stanza
    and at or before the current stanza start.
    """
    known_vins = {
        normalize_vin(v.get("vin"))
        for v in (vehicles or [])
        if isinstance(v, dict) and normalize_vin(v.get("vin"))
    }
    if not known_vins:
        return {"coverages": [], "comp_deductible": None, "coll_deductible": None}

    vin_comp: dict[str, int] = {}
    vin_coll: dict[str, int] = {}
    audit: list[dict[str, Any]] = []

    for page_index, lines in _page_lines(processor):
        text = _normalize_memo_collapsed_text("\n".join(lines))
        vin_hits = _vin_positions(text, known_vins)
        stanzas = _stanza_deductibles(text)
        if not vin_hits or not stanzas:
            continue

        prev_end = -1
        for stanza_start, comp, coll in stanzas:
            group = [
                vin for pos, vin in vin_hits
                if prev_end < pos < stanza_start
            ]
            # Include VINs that appear immediately before the stanza on the same
            # glued line (pos can equal stanza_start only if mis-ordered; keep <).
            if not group:
                continue
            for vin in group:
                if comp is not None:
                    vin_comp[vin] = comp
                if coll is not None:
                    vin_coll[vin] = coll
            audit.append({
                "page_index": page_index,
                "vins": group,
                "comp_deductible": comp,
                "coll_deductible": coll,
            })
            prev_end = stanza_start

    coverages: list[dict[str, Any]] = []
    for vin in sorted(set(vin_comp) | set(vin_coll)):
        if vin in vin_comp:
            coverages.append({
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": vin_comp[vin],
                "vehicle_vin": vin,
                "_backfill_source": "memo.physical_damage_schedule",
            })
        if vin in vin_coll:
            coverages.append({
                "coverage_code": "COLL",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": vin_coll[vin],
                "vehicle_vin": vin,
                "_backfill_source": "memo.physical_damage_schedule",
            })

    out: dict[str, Any] = {
        "coverages": coverages,
        "comp_deductible": _money_display(_modal_amount(list(vin_comp.values()))),
        "coll_deductible": _money_display(_modal_amount(list(vin_coll.values()))),
    }
    if audit:
        out["_audit"] = audit
    return out


def apply_memo_physical_damage_repairs(
    final: dict,
    processor,
    *,
    policy_data_source: str,
) -> None:
    """Attach VIN-scoped COMP/COLL rows and modal policy deductibles."""
    result = extract_memo_physical_damage_schedule(
        processor,
        final.get("vehicles") or [],
    )
    audit = result.pop("_audit", None)
    if audit:
        final.setdefault("extraction_audit", {})["memo_physical_damage"] = audit

    coverages = result.get("coverages") or []
    if coverages:
        existing = list(final.get("coverages") or [])
        existing_keys = {
            (
                c.get("coverage_code"),
                normalize_vin(c.get("vehicle_vin")),
            )
            for c in existing
            if isinstance(c, dict)
        }
        for row in coverages:
            key = (row.get("coverage_code"), normalize_vin(row.get("vehicle_vin")))
            if key in existing_keys:
                continue
            entry = {k: v for k, v in row.items() if k != "_backfill_source"}
            existing.append(entry)
            final.setdefault("extraction_audit", {}).setdefault(
                "backfilled_coverages", []
            ).append({
                "coverage_code": entry.get("coverage_code"),
                "vehicle_vin": entry.get("vehicle_vin"),
                "source": row.get("_backfill_source"),
            })
        final["coverages"] = existing

    policy = final.setdefault("policy", {})
    if result.get("comp_deductible") and not policy.get("comp_deductible"):
        policy["comp_deductible"] = result["comp_deductible"]
    if result.get("coll_deductible") and not policy.get("coll_deductible"):
        policy["coll_deductible"] = result["coll_deductible"]

    if policy_data_source == "coi_summary":
        summary = final.get("coi_summary")
        if isinstance(summary, dict):
            for row in summary.get("policies") or []:
                if not isinstance(row, dict):
                    continue
                limits = row.get("limits")
                if not isinstance(limits, dict):
                    limits = {}
                    row["limits"] = limits
                if result.get("comp_deductible") and not limits.get("comp_deductible"):
                    limits["comp_deductible"] = result["comp_deductible"]
                if result.get("coll_deductible") and not limits.get("coll_deductible"):
                    limits["coll_deductible"] = result["coll_deductible"]
