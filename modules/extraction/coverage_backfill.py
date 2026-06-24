"""Synthesize Coverage entries from flat policy limit fields.

Belt-and-braces for the LLM: when the structured `coverages[]` array is
under-reported but `policy.{liability_limit, cargo_limit, ...}` flat fields
are populated, derive the missing rows so review screen, DB, and COI
generation see the same data.
"""

import re

from core.coverage_normalization import _to_int

_AUTO_LIAB_CODES = frozenset({"AUTO_LIAB_BI", "AUTO_LIAB_CSL", "AUTO_LIAB_PD"})
_UM_CODES = frozenset({"UM_BI", "UM_CSL", "UM_PD", "UIM_BI", "UIM_CSL", "UIM_PD"})


def _parse_split_liability(value, *, bi_code: str = "AUTO_LIAB_BI", pd_code: str = "AUTO_LIAB_PD", source: str = "policy.liability_limit") -> list[dict]:
    """Parse split limits like 250/500/100 into BI + optional PD rows."""
    if value is None:
        return []
    text = str(value).strip()
    if not text or "csl" in text.lower():
        return []
    parts = re.split(r"[/\s]+", text.replace("$", "").replace(",", "").strip())
    nums = []
    for part in parts:
        part = part.strip()
        if not part or not re.search(r"\d", part):
            continue
        n = _to_int(part)
        if n is None:
            continue
        if n < 1000:
            n *= 1000
        nums.append(n)
    if len(nums) < 2:
        return []
    family = "uninsured_motorist" if bi_code.startswith("UM") else "auto_liability"
    out = [
        {
            "coverage_code": bi_code,
            "family": family,
            "limits": {"per_person": nums[0], "per_accident": nums[1]},
            "limit_structure": "split",
            "_backfill_source": source,
        }
    ]
    if len(nums) >= 3:
        out.append(
            {
                "coverage_code": pd_code,
                "family": family,
                "limits": {"per_occurrence": nums[2]},
                "limit_structure": "per_occurrence",
                "_backfill_source": source,
            }
        )
    return out


def _merge_backfill_row(existing: list[dict], row: dict) -> list[dict]:
    """Update or append a single backfill row by coverage_code."""
    code = row.get("coverage_code")
    if not code:
        return list(existing or [])
    merged = [dict(c) for c in (existing or []) if isinstance(c, dict)]
    row = {k: v for k, v in row.items() if k != "_backfill_source"}
    for idx, cov in enumerate(merged):
        if cov.get("coverage_code") == code:
            updated = dict(cov)
            if row.get("limits"):
                updated["limits"] = dict(row["limits"])
            for key in ("deductible", "limit_descriptor", "limit_structure", "family"):
                if key in row and row[key] is not None:
                    updated[key] = row[key]
            merged[idx] = updated
            return merged
    merged.append(row)
    return merged


def upsert_coverages_from_flat_limits(existing: list, flat: dict, policy_type: str) -> list:
    """Merge flat policy limit strings into an existing coverages list."""
    targets = backfill_coverages_from_flat_limits(
        existing or [], flat, policy_type, ignore_existing=True
    )
    merged = [dict(c) for c in (existing or []) if isinstance(c, dict)]
    for row in targets:
        merged = _merge_backfill_row(merged, row)
    return merged


def backfill_coverages_from_flat_limits(existing, flat, policy_type, *, ignore_existing: bool = False):
    """Return Coverage entries derivable from flat policy fields.

    `existing` is the current coverages list (untouched), `flat` is a dict-like
    object exposing `liability_limit`, `cargo_limit`, `um_uim_limit`, etc.
    Each returned entry carries `_backfill_source`; the caller pops it before
    persisting and uses it for the audit trail.

    When `ignore_existing` is True (review-save upsert), derive all flat targets
    even if matching coverage codes are already present.
    """
    have_codes = set()
    if not ignore_existing:
        have_codes = {
            c.get("coverage_code")
            for c in (existing or [])
            if isinstance(c, dict) and c.get("coverage_code")
        }
    out = []

    # liability_limit -> AUTO_LIAB_CSL or split BI/PD
    if not _AUTO_LIAB_CODES.intersection(have_codes):
        raw_liab = flat.get("liability_limit")
        split_rows = _parse_split_liability(raw_liab)
        if split_rows:
            out.extend(split_rows)
        else:
            amt = _to_int(raw_liab)
            if amt:
                out.append({
                    "coverage_code": "AUTO_LIAB_CSL",
                    "family": "auto_liability",
                    "limits": {"combined_single_limit": amt},
                    "limit_structure": "csl",
                    "_backfill_source": "policy.liability_limit",
                })

    # cargo_limit / cargo_deductible -> CARGO_LEGAL_LIAB
    if "CARGO_LEGAL_LIAB" not in have_codes and "CARGO" not in have_codes:
        cargo_amt = _to_int(flat.get("cargo_limit"))
        cargo_ded = _to_int(flat.get("cargo_deductible"))
        if cargo_amt or cargo_ded is not None:
            out.append({
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "limits": {"per_occurrence": cargo_amt} if cargo_amt else {},
                "deductible": cargo_ded,
                "_backfill_source": "policy.cargo_limit",
            })

    # um_uim_limit -> UM_CSL or UM_BI split
    if not _UM_CODES.intersection(have_codes):
        raw_um = flat.get("um_uim_limit")
        um_split = _parse_split_liability(
            raw_um,
            bi_code="UM_BI",
            pd_code="UM_PD",
            source="policy.um_uim_limit",
        )
        if um_split:
            out.extend(um_split)
        else:
            amt = _to_int(raw_um)
            if amt:
                out.append({
                    "coverage_code": "UM_CSL",
                    "family": "uninsured_motorist",
                    "limits": {"combined_single_limit": amt},
                    "limit_structure": "csl",
                    "_backfill_source": "policy.um_uim_limit",
                })

    # med_pay_limit -> MED_PAY (also captures "Included")
    if "MED_PAY" not in have_codes:
        v = flat.get("med_pay_limit")
        amt = _to_int(v)
        v_str = (str(v).strip().lower() if v is not None else "")
        if amt or v_str == "included":
            entry = {
                "coverage_code": "MED_PAY",
                "family": "medical_payments",
                "limits": {"per_person": amt} if amt else {},
                "_backfill_source": "policy.med_pay_limit",
            }
            if not amt and v_str == "included":
                entry["limit_descriptor"] = "Included"
            out.append(entry)

    # pip_limit -> PIP
    if "PIP" not in have_codes:
        amt = _to_int(flat.get("pip_limit"))
        if amt:
            out.append({
                "coverage_code": "PIP",
                "family": "pip",
                "limits": {"per_person": amt},
                "_backfill_source": "policy.pip_limit",
            })

    # comp_deductible -> COMP, coll_deductible -> COLL (deductible-only rows)
    if "COMP" not in have_codes:
        ded = _to_int(flat.get("comp_deductible"))
        if ded is not None:
            out.append({
                "coverage_code": "COMP",
                "family": "physical_damage",
                "deductible": ded,
                "limit_structure": "deductible_only",
                "_backfill_source": "policy.comp_deductible",
            })
    if "COLL" not in have_codes:
        ded = _to_int(flat.get("coll_deductible"))
        if ded is not None:
            out.append({
                "coverage_code": "COLL",
                "family": "physical_damage",
                "deductible": ded,
                "limit_structure": "deductible_only",
                "_backfill_source": "policy.coll_deductible",
            })

    # general_liability_limit -> GL_OCCURRENCE
    gl_eligible = policy_type in ("general_liability", "commercial_package", "bop") or (
        policy_type == "commercial_auto" and flat.get("general_liability_limit")
    )
    if gl_eligible and "GL_OCCURRENCE" not in have_codes:
        amt = _to_int(flat.get("general_liability_limit"))
        if amt:
            out.append({
                "coverage_code": "GL_OCCURRENCE",
                "family": "general_liability",
                "limits": {"per_occurrence": amt},
                "_backfill_source": "policy.general_liability_limit",
            })

    return out
