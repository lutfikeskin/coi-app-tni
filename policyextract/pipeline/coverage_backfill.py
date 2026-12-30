"""Synthesize Coverage entries from flat policy limit fields."""

import re

from policyextract.catalog.types import CoverageFamily
from policyextract.ontology.normalization import coerce_limit_int, parse_slash_limits
from policyextract.registry.capabilities import (
    GL_BACKFILL,
    GL_BACKFILL_FROM_FLAT_LIMITS,
    has_capability,
)

_NON_TRUCKING_CODES = frozenset({"NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"})
_AUTO_LIAB_CODES = (
    frozenset({"AUTO_LIAB_BI", "AUTO_LIAB_CSL", "AUTO_LIAB_PD"}) | _NON_TRUCKING_CODES
)
_UM_CODES = frozenset({"UM_BI", "UM_CSL", "UM_PD", "UIM_BI", "UIM_CSL", "UIM_PD"})
_GL_CODES = frozenset(
    {
        "GL_OCCURRENCE",
        "GL_AGGREGATE",
        "GL_PRODUCTS_COMP_OPS",
        "GL_PERSONAL_ADV_INJURY",
        "GL_DAMAGE_RENTED_PREMISES",
    }
)


def _parse_split_liability(
    value,
    *,
    bi_code: str = "AUTO_LIAB_BI",
    pd_code: str = "AUTO_LIAB_PD",
    source: str = "policy.liability_limit",
) -> list[dict]:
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
        n = coerce_limit_int(part)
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


def _derive_flat_targets(
    existing: list, flat: dict, policy_type: str, *, skip_existing_codes: bool
) -> list[dict]:
    have_codes = set()
    if skip_existing_codes:
        have_codes = {
            c.get("coverage_code")
            for c in (existing or [])
            if isinstance(c, dict) and c.get("coverage_code")
        }
    out = []

    if not _AUTO_LIAB_CODES.intersection(have_codes):
        raw_liab = flat.get("liability_limit")
        split_rows = _parse_split_liability(raw_liab)
        if split_rows:
            out.extend(split_rows)
        else:
            amt = coerce_limit_int(raw_liab)
            if amt:
                out.append(
                    {
                        "coverage_code": "AUTO_LIAB_CSL",
                        "family": "auto_liability",
                        "limits": {"combined_single_limit": amt},
                        "limit_structure": "csl",
                        "_backfill_source": "policy.liability_limit",
                    }
                )

    if "CARGO_LEGAL_LIAB" not in have_codes and "CARGO" not in have_codes:
        cargo_amt = coerce_limit_int(flat.get("cargo_limit"))
        cargo_ded = coerce_limit_int(flat.get("cargo_deductible"))
        if cargo_amt or cargo_ded is not None:
            out.append(
                {
                    "coverage_code": "CARGO_LEGAL_LIAB",
                    "family": "cargo",
                    "limits": {"per_occurrence": cargo_amt} if cargo_amt else {},
                    "deductible": cargo_ded,
                    "_backfill_source": "policy.cargo_limit",
                }
            )

    if "CARGO_REEFER" not in have_codes:
        reefer_amt = coerce_limit_int(flat.get("reefer_limit"))
        reefer_ded = coerce_limit_int(flat.get("reefer_deductible"))
        if reefer_amt or reefer_ded is not None:
            out.append(
                {
                    "coverage_code": "CARGO_REEFER",
                    "family": "cargo",
                    "limits": {"per_occurrence": reefer_amt} if reefer_amt else {},
                    "deductible": reefer_ded,
                    "limit_structure": "per_occurrence",
                    "_backfill_source": "policy.reefer_limit",
                }
            )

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
            amt = coerce_limit_int(raw_um)
            if amt:
                out.append(
                    {
                        "coverage_code": "UM_CSL",
                        "family": "uninsured_motorist",
                        "limits": {"combined_single_limit": amt},
                        "limit_structure": "csl",
                        "_backfill_source": "policy.um_uim_limit",
                    }
                )

    if "MED_PAY" not in have_codes:
        use_gl_med_exp = has_capability(policy_type, GL_BACKFILL)
        v = flat.get("med_pay_limit") or (flat.get("gl_med_exp_limit") if use_gl_med_exp else None)
        amt = coerce_limit_int(v)
        v_str = str(v).strip().lower() if v is not None else ""
        if amt or v_str == "included":
            entry = {
                "coverage_code": "MED_PAY",
                "family": "medical_payments",
                "limits": {"per_person": amt} if amt else {},
                "_backfill_source": (
                    "policy.med_pay_limit"
                    if flat.get("med_pay_limit") is not None
                    else "policy.gl_med_exp_limit"
                ),
            }
            if not amt and v_str == "included":
                entry["limit_descriptor"] = "Included"
            out.append(entry)

    if "PIP" not in have_codes:
        amt = coerce_limit_int(flat.get("pip_limit"))
        if amt:
            out.append(
                {
                    "coverage_code": "PIP",
                    "family": "pip",
                    "limits": {"per_person": amt},
                    "_backfill_source": "policy.pip_limit",
                }
            )

    if "COMP" not in have_codes:
        ded = coerce_limit_int(flat.get("comp_deductible"))
        if ded is not None:
            out.append(
                {
                    "coverage_code": "COMP",
                    "family": "physical_damage",
                    "deductible": ded,
                    "limit_structure": "deductible_only",
                    "_backfill_source": "policy.comp_deductible",
                }
            )
    if "COLL" not in have_codes:
        ded = coerce_limit_int(flat.get("coll_deductible"))
        if ded is not None:
            out.append(
                {
                    "coverage_code": "COLL",
                    "family": "physical_damage",
                    "deductible": ded,
                    "limit_structure": "deductible_only",
                    "_backfill_source": "policy.coll_deductible",
                }
            )

    raw_gl_occ = flat.get("gl_occurrence_limit") or flat.get("general_liability_limit")
    slash_occurrence, slash_aggregate = parse_slash_limits(raw_gl_occ)
    raw_gl_aggregate = flat.get("gl_general_aggregate") or flat.get("general_liability_aggregate")
    raw_gl_products = flat.get("gl_products_completed_operations_aggregate")
    raw_gl_personal_adv = flat.get("gl_personal_adv_limit")
    raw_gl_fire_damage = flat.get("gl_fire_damage_limit")
    gl_eligible = (
        has_capability(policy_type, GL_BACKFILL)
        or (
            has_capability(policy_type, GL_BACKFILL_FROM_FLAT_LIMITS)
            and bool(
                raw_gl_occ
                or raw_gl_aggregate
                or raw_gl_products
                or raw_gl_personal_adv
                or raw_gl_fire_damage
            )
        )
        or bool(_GL_CODES.intersection(have_codes))
    )
    if gl_eligible and "GL_OCCURRENCE" not in have_codes:
        amt = slash_occurrence or coerce_limit_int(raw_gl_occ)
        if amt:
            out.append(
                {
                    "coverage_code": "GL_OCCURRENCE",
                    "family": "general_liability",
                    "limits": {"per_occurrence": amt},
                    "limit_structure": "per_occurrence",
                    "_backfill_source": "policy.general_liability_limit",
                }
            )

    if gl_eligible and "GL_AGGREGATE" not in have_codes:
        amt = coerce_limit_int(raw_gl_aggregate) or slash_aggregate
        if amt:
            out.append(
                {
                    "coverage_code": "GL_AGGREGATE",
                    "family": "general_liability",
                    "limits": {"aggregate": amt},
                    "limit_structure": "aggregate",
                    "_backfill_source": "policy.gl_general_aggregate",
                }
            )

    if gl_eligible and "GL_PRODUCTS_COMP_OPS" not in have_codes:
        amt = coerce_limit_int(raw_gl_products)
        if amt:
            out.append(
                {
                    "coverage_code": "GL_PRODUCTS_COMP_OPS",
                    "family": "general_liability",
                    "limits": {"aggregate": amt},
                    "limit_structure": "aggregate",
                    "_backfill_source": "policy.gl_products_completed_operations_aggregate",
                }
            )

    if gl_eligible and "GL_PERSONAL_ADV_INJURY" not in have_codes:
        amt = coerce_limit_int(raw_gl_personal_adv)
        if amt:
            out.append(
                {
                    "coverage_code": "GL_PERSONAL_ADV_INJURY",
                    "family": CoverageFamily.GENERAL_LIABILITY,
                    "limits": {"per_occurrence": amt},
                    "limit_structure": "per_occurrence",
                    "_backfill_source": "policy.gl_personal_adv_limit",
                }
            )

    if gl_eligible and "GL_DAMAGE_RENTED_PREMISES" not in have_codes:
        amt = coerce_limit_int(raw_gl_fire_damage)
        if amt:
            out.append(
                {
                    "coverage_code": "GL_DAMAGE_RENTED_PREMISES",
                    "family": CoverageFamily.GENERAL_LIABILITY,
                    "limits": {"per_occurrence": amt},
                    "limit_structure": "per_occurrence",
                    "_backfill_source": "policy.gl_fire_damage_limit",
                }
            )

    return out


def synthesize_missing_coverages(existing, flat, policy_type) -> list:
    """Return missing Coverage entries derivable from flat policy fields."""
    return _derive_flat_targets(existing, flat, policy_type, skip_existing_codes=True)


def apply_flat_limit_edits(existing: list, flat: dict, policy_type: str) -> list:
    """Merge flat policy limit strings into an existing coverages list."""
    targets = _derive_flat_targets(existing, flat, policy_type, skip_existing_codes=False)
    merged = [dict(c) for c in (existing or []) if isinstance(c, dict)]
    for row in targets:
        row.pop("_backfill_source", None)
        for coverage in merged:
            if coverage.get("coverage_code") == row["coverage_code"]:
                if row.get("limits"):
                    coverage["limits"] = dict(row["limits"])
                for key in ("deductible", "limit_descriptor", "limit_structure", "family"):
                    if row.get(key) is not None:
                        coverage[key] = row[key]
                break
        else:
            merged.append(row)
    return merged
