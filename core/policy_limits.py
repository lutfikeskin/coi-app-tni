"""Policy limit helpers that read or write ORM policy objects.

The database-free limit resolution lives in policyextract.ontology.limits. Its
names are re-exported here for compatibility.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

from typing import Any

from policyextract.ontology.limits import (
    COVERAGE_FLAG_POLICY_KEYS,
    FLAT_LIMIT_POLICY_KEYS,
    GL_FLAT_REPAIR_FIELDS,
    LimitSlot,
    PolicyLimitView,
    _flat_limit_text,
    apply_derived_limit_display,
    coverage_to_dict,
    coverages_to_dict_list,
    derive_legacy_gl_flat_fields,
    derive_limit_fields_for_diff,
    derive_policy_limit_display,
    format_policy_limits,
    has_general_liability_from_flat,
    numeric_limit_amount,
    resolve_limits_from_coverages,
    resolve_policy_limits,
)
from policyextract.ontology.normalization import coerce_limit_int

__all__ = [
    "COI_ROW_FLAT_LIMIT_KEYS",
    "COVERAGE_FLAG_POLICY_KEYS",
    "FLAT_LIMIT_POLICY_KEYS",
    "GL_FLAT_REPAIR_FIELDS",
    "LimitSlot",
    "PolicyLimitView",
    "apply_derived_limit_display",
    "build_limit_field_diff_changes",
    "coverage_to_dict",
    "coverages_to_dict_list",
    "derive_coverage_flags",
    "derive_legacy_gl_flat_fields",
    "derive_limit_fields_for_diff",
    "derive_policy_limit_display",
    "format_policy_limits",
    "has_general_liability_from_flat",
    "numeric_limit_amount",
    "overlay_coi_policy_row",
    "resolve_limits_from_coverages",
    "resolve_policy_limits",
]


COI_ROW_FLAT_LIMIT_KEYS = (
    "liability_limit",
    "general_liability_limit",
    *GL_FLAT_REPAIR_FIELDS,
    "cargo_limit",
    "cargo_deductible",
    "reefer_limit",
    "reefer_deductible",
    "um_uim_limit",
    "med_pay_limit",
    "pip_limit",
    "comp_deductible",
    "coll_deductible",
)


def overlay_coi_policy_row(base_policy: dict, row: dict) -> dict:
    """Merge a COI summary policy row and its limits into a review policy dict."""
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    merged = {
        **base_policy,
        "carrier_name": row.get("carrier_name"),
        "underwriter_name": row.get("underwriter_name"),
        "naic_number": row.get("naic_number"),
        "policy_number": row.get("policy_number"),
        "effective_date": row.get("effective_date"),
        "expiration_date": row.get("expiration_date"),
    }
    for key in COI_ROW_FLAT_LIMIT_KEYS:
        if limits.get(key):
            merged[key] = limits.get(key)
    return merged


def derive_coverage_flags(policy) -> None:
    """Set policy has_* booleans from coverage families (single source of truth)."""
    view = resolve_policy_limits(policy)
    policy.has_auto_liability = view.has_auto_liability
    policy.has_general_liability = view.has_general_liability
    policy.has_full_collision = view.has_full_collision


def _normalize_limit_value_for_diff(value: Any) -> str:
    """Normalize a limit display string for equality checks."""
    text = _flat_limit_text(value)
    if not text:
        return ""
    amount = coerce_limit_int(text)
    if amount is not None:
        return str(amount)
    lowered = text.lower()
    if lowered in {"none", "null", "nan"}:
        return ""
    return lowered


def build_limit_field_diff_changes(existing_policy: Any, normalized_new_data: dict) -> list[dict]:
    """Build scalar diff entries for derived flat limit fields on both sides."""
    old_limits = derive_limit_fields_for_diff(coverages_to_dict_list(existing_policy))
    new_limits = derive_limit_fields_for_diff(normalized_new_data.get("coverages") or [])
    changes: list[dict] = []
    for key in FLAT_LIMIT_POLICY_KEYS:
        old_display = old_limits.get(key, "")
        new_display = new_limits.get(key, "")
        if _normalize_limit_value_for_diff(old_display) == _normalize_limit_value_for_diff(
            new_display
        ):
            continue
        changes.append(
            {
                "field": key,
                "old_value": old_display or "—",
                "new_value": new_display or "—",
            }
        )
    return changes
