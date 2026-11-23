"""Resolve policy limits from structured coverage rows (single source of truth)."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from core.coverage_normalization import coerce_limit_int, enrich_coverage_from_registry
from core.coverage_ontology import (
    NON_TRUCKING_CODES,
    CoverageFamily,
    summarize_auto_liability,
    summarize_cargo,
    summarize_general_liability,
    summarize_med_pay,
    summarize_non_trucking_liability,
    summarize_physical_damage,
    summarize_pip,
    summarize_reefer,
    summarize_um_uim,
)
from core.coverage_persistence import coverage_to_dict
from core.display_format import (
    format_currency,
    format_deductible,
    format_liability_summary,
    format_med_pay_display,
    format_um_uim_summary,
)

GL_FLAT_REPAIR_FIELDS = (
    "gl_occurrence_limit",
    "gl_general_aggregate",
    "gl_products_completed_operations_aggregate",
)

FLAT_LIMIT_POLICY_KEYS = (
    "liability_limit",
    "non_trucking_liability_limit",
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

COVERAGE_FLAG_POLICY_KEYS = (
    "has_auto_liability",
    "has_non_trucking_liability",
    "has_general_liability",
    "has_cargo",
    "has_reefer",
    "has_full_collision",
)


def _flat_limit_text(value: Any) -> str:
    return str(value or "").strip()


def derive_legacy_gl_flat_fields(policy: dict) -> None:
    """Copy canonical gl_* flat fields into legacy keys when absent."""
    gl_occurrence = _flat_limit_text(policy.get("gl_occurrence_limit"))
    if gl_occurrence and not _flat_limit_text(policy.get("general_liability_limit")):
        policy["general_liability_limit"] = gl_occurrence
    gl_aggregate = _flat_limit_text(policy.get("gl_general_aggregate"))
    if gl_aggregate and not _flat_limit_text(policy.get("general_liability_aggregate")):
        policy["general_liability_aggregate"] = gl_aggregate


def has_general_liability_from_flat(policy: dict) -> bool:
    """True when flat GL limit strings are present on a policy dict."""
    if _flat_limit_text(policy.get("general_liability_limit")):
        return True
    return any(_flat_limit_text(policy.get(key)) for key in GL_FLAT_REPAIR_FIELDS)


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


@dataclass
class LimitSlot:
    """Resolved limit value with optional non-numeric descriptor."""

    amount: int | None = None
    deductible: int | None = None
    descriptor: str | None = None
    structured: dict | None = None

    def has_value(self) -> bool:
        return self.amount is not None or self.deductible is not None or bool(self.descriptor)


@dataclass
class PolicyLimitView:
    auto_liability: LimitSlot = field(default_factory=LimitSlot)
    non_trucking_liability: LimitSlot = field(default_factory=LimitSlot)
    cargo: LimitSlot = field(default_factory=LimitSlot)
    cargo_deductible: LimitSlot = field(default_factory=LimitSlot)
    reefer: LimitSlot = field(default_factory=LimitSlot)
    reefer_deductible: LimitSlot = field(default_factory=LimitSlot)
    general_liability: LimitSlot = field(default_factory=LimitSlot)
    gl_general_aggregate: LimitSlot = field(default_factory=LimitSlot)
    gl_products_completed_operations: LimitSlot = field(default_factory=LimitSlot)
    um_uim: LimitSlot = field(default_factory=LimitSlot)
    med_pay: LimitSlot = field(default_factory=LimitSlot)
    pip: LimitSlot = field(default_factory=LimitSlot)
    comp_deductible: LimitSlot = field(default_factory=LimitSlot)
    coll_deductible: LimitSlot = field(default_factory=LimitSlot)
    has_auto_liability: bool = False
    has_non_trucking_liability: bool = False
    has_general_liability: bool = False
    has_cargo: bool = False
    has_reefer: bool = False
    has_full_collision: bool = False


def _is_non_trucking_coverage(coverage: dict) -> bool:
    return (
        coverage.get("family") == CoverageFamily.NON_TRUCKING_LIABILITY
        or coverage.get("coverage_code") in NON_TRUCKING_CODES
    )


def coverages_to_dict_list(policy: Any) -> list[dict]:
    rows = getattr(policy, "coverages", None) or []
    # limit_structure is not a relational column. Rehydrate static registry metadata
    # before deriving display limits so ORM and incoming extraction rows compare alike.
    return [enrich_coverage_from_registry(coverage_to_dict(c)) for c in rows]


def resolve_limits_from_coverages(coverages: list) -> PolicyLimitView:
    """Resolve limits from an in-memory coverages list (extraction review JSON)."""
    return resolve_policy_limits(SimpleNamespace(coverages=coverages or []))


def resolve_policy_limits(policy: Any) -> PolicyLimitView:
    """Build a PolicyLimitView from ORM or dict coverages."""
    covs = coverages_to_dict_list(policy)
    view = PolicyLimitView()

    view.has_non_trucking_liability = any(_is_non_trucking_coverage(c) for c in covs)
    view.has_auto_liability = any(
        c.get("family") == CoverageFamily.AUTO_LIABILITY and not _is_non_trucking_coverage(c)
        for c in covs
    )
    view.has_general_liability = any(
        c.get("family") == CoverageFamily.GENERAL_LIABILITY for c in covs
    )
    view.has_cargo = any(c.get("coverage_code") == "CARGO_LEGAL_LIAB" for c in covs)
    view.has_reefer = any(c.get("coverage_code") == "CARGO_REEFER" for c in covs)
    view.has_full_collision = any(c.get("family") == CoverageFamily.PHYSICAL_DAMAGE for c in covs)

    auto_struct = summarize_auto_liability(covs)
    if auto_struct:
        view.auto_liability = LimitSlot(
            amount=auto_struct.get("value")
            if auto_struct.get("type") in ("csl", "per_occurrence")
            else None,
            structured=auto_struct,
        )

    ntl_struct = summarize_non_trucking_liability(covs)
    if ntl_struct:
        view.non_trucking_liability = LimitSlot(
            amount=ntl_struct.get("value"),
            descriptor=ntl_struct.get("display_name"),
            structured=ntl_struct,
        )
        view.has_non_trucking_liability = True

    gl_struct = summarize_general_liability(covs)
    if gl_struct:
        view.general_liability = LimitSlot(
            amount=gl_struct.get("value"),
            structured=gl_struct,
        )
    gl_aggregate = _best_coverage_limit(covs, "GL_AGGREGATE", "aggregate")
    if gl_aggregate is not None:
        view.gl_general_aggregate = LimitSlot(amount=gl_aggregate)
    products_aggregate = _best_coverage_limit(covs, "GL_PRODUCTS_COMP_OPS", "aggregate")
    if products_aggregate is not None:
        view.gl_products_completed_operations = LimitSlot(amount=products_aggregate)

    cargo_struct = summarize_cargo(covs)
    if cargo_struct:
        view.cargo = LimitSlot(amount=cargo_struct.get("value"))
        view.cargo_deductible = LimitSlot(
            deductible=coerce_limit_int(cargo_struct.get("deductible"))
        )
        view.has_cargo = True

    reefer_struct = summarize_reefer(covs)
    if reefer_struct:
        view.reefer = LimitSlot(amount=reefer_struct.get("value"))
        view.reefer_deductible = LimitSlot(
            deductible=coerce_limit_int(reefer_struct.get("deductible"))
        )
        view.has_reefer = True

    um_text = summarize_um_uim(covs)
    if um_text:
        view.um_uim = LimitSlot(descriptor=um_text)

    med_text = summarize_med_pay(covs)
    if med_text:
        if med_text == "Included":
            view.med_pay = LimitSlot(descriptor="Included")
        else:
            view.med_pay = LimitSlot(amount=coerce_limit_int(med_text))

    pip_text = summarize_pip(covs)
    if pip_text:
        view.pip = LimitSlot(amount=coerce_limit_int(pip_text))

    phys = summarize_physical_damage(covs)
    if phys:
        comp = phys.get("comp")
        coll = phys.get("coll")
        if comp and comp != "Exists":
            view.comp_deductible = LimitSlot(amount=coerce_limit_int(comp))
        elif comp == "Exists":
            view.comp_deductible = LimitSlot(descriptor="Exists")
        if coll and coll != "Exists":
            view.coll_deductible = LimitSlot(amount=coerce_limit_int(coll))
        elif coll == "Exists":
            view.coll_deductible = LimitSlot(descriptor="Exists")

    return view


def _best_coverage_limit(covs: list[dict], coverage_code: str, limit_key: str) -> int | None:
    values: list[int] = []
    for coverage in covs:
        if coverage.get("coverage_code") != coverage_code:
            continue
        limits = coverage.get("limits") or {}
        amount = coerce_limit_int(limits.get(limit_key))
        if amount is not None:
            values.append(amount)
    return max(values) if values else None


def derive_coverage_flags(policy) -> None:
    """Set policy has_* booleans from coverage families (single source of truth)."""
    view = resolve_policy_limits(policy)
    policy.has_auto_liability = view.has_auto_liability
    policy.has_general_liability = view.has_general_liability
    policy.has_full_collision = view.has_full_collision


def numeric_limit_amount(slot: LimitSlot) -> float:
    """Return a numeric amount for eligibility checks and sorting."""
    if slot.structured:
        structured = slot.structured
        kind = structured.get("type")
        if kind == "csl":
            return float(structured.get("value") or 0)
        if kind == "per_occurrence":
            return float(structured.get("value") or 0)
        if kind == "aggregate":
            return float(structured.get("value") or 0)
        if kind == "split":
            return float(structured.get("bi_accident") or structured.get("bi_person") or 0)
    return float(slot.amount or 0)


def format_policy_limits(view: PolicyLimitView) -> dict[str, str | bool]:
    """Format resolved limits for COI payload and UI display."""
    auto_text = format_liability_summary(view.auto_liability.structured)
    if not auto_text and view.auto_liability.amount is not None:
        auto_text = format_currency(view.auto_liability.amount)

    ntl_text = format_liability_summary(view.non_trucking_liability.structured)
    if not ntl_text and view.non_trucking_liability.amount is not None:
        ntl_text = format_currency(view.non_trucking_liability.amount)
    ntl_label = ""
    if view.non_trucking_liability.structured:
        ntl_label = str(view.non_trucking_liability.structured.get("display_name") or "").strip()
    elif view.non_trucking_liability.descriptor:
        ntl_label = str(view.non_trucking_liability.descriptor).strip()
    elif view.has_non_trucking_liability:
        ntl_label = "Non-Trucking Liability"

    gl_text = format_liability_summary(view.general_liability.structured)
    if not gl_text and view.general_liability.amount is not None:
        gl_text = format_currency(view.general_liability.amount)

    gl_occurrence_text = ""
    if (
        view.general_liability.structured
        and view.general_liability.structured.get("value") is not None
    ):
        gl_occurrence_text = format_currency(view.general_liability.structured["value"])
    elif view.general_liability.amount is not None:
        gl_occurrence_text = format_currency(view.general_liability.amount)
    gl_aggregate_text = (
        format_currency(view.gl_general_aggregate.amount)
        if view.gl_general_aggregate.amount is not None
        else ""
    )
    gl_products_text = (
        format_currency(view.gl_products_completed_operations.amount)
        if view.gl_products_completed_operations.amount is not None
        else ""
    )

    cargo_text = format_currency(view.cargo.amount) if view.cargo.amount is not None else ""
    cargo_ded_text = (
        format_deductible(view.cargo_deductible.deductible)
        if view.cargo_deductible.deductible is not None
        else ""
    )
    if not cargo_ded_text and view.cargo_deductible.amount is not None:
        cargo_ded_text = format_deductible(view.cargo_deductible.amount)

    reefer_text = format_currency(view.reefer.amount) if view.reefer.amount is not None else ""
    reefer_ded_text = (
        format_deductible(view.reefer_deductible.deductible)
        if view.reefer_deductible.deductible is not None
        else ""
    )
    if not reefer_ded_text and view.reefer_deductible.amount is not None:
        reefer_ded_text = format_deductible(view.reefer_deductible.amount)

    um_text = format_um_uim_summary(view.um_uim.descriptor) or ""
    med_text = format_med_pay_display(view.med_pay.amount, view.med_pay.descriptor) or ""
    pip_text = format_currency(view.pip.amount) if view.pip.amount is not None else ""

    comp_text = ""
    if view.comp_deductible.descriptor == "Exists":
        comp_text = "Exists"
    elif view.comp_deductible.amount is not None:
        comp_text = format_deductible(view.comp_deductible.amount)

    coll_text = ""
    if view.coll_deductible.descriptor == "Exists":
        coll_text = "Exists"
    elif view.coll_deductible.amount is not None:
        coll_text = format_deductible(view.coll_deductible.amount)

    return {
        "liability_limit": auto_text or "",
        "non_trucking_liability_limit": ntl_text or "",
        "non_trucking_liability_label": ntl_label,
        "general_liability_limit": gl_text or "",
        "gl_occurrence_limit": gl_occurrence_text or "",
        "gl_general_aggregate": gl_aggregate_text,
        "gl_products_completed_operations_aggregate": gl_products_text,
        "cargo_limit": cargo_text,
        "cargo_deductible": cargo_ded_text,
        "reefer_limit": reefer_text,
        "reefer_deductible": reefer_ded_text,
        "um_uim_limit": um_text,
        "med_pay_limit": med_text,
        "pip_limit": pip_text,
        "comp_deductible": comp_text,
        "coll_deductible": coll_text,
        "has_auto_liability": view.has_auto_liability,
        "has_non_trucking_liability": view.has_non_trucking_liability,
        "has_general_liability": view.has_general_liability,
        "has_cargo": view.has_cargo,
        "has_reefer": view.has_reefer,
        "has_full_collision": view.has_full_collision,
    }


def derive_policy_limit_display(coverages: list) -> dict[str, str | bool]:
    """Return formatted flat limit fields from structured coverage rows."""
    return format_policy_limits(resolve_limits_from_coverages(coverages))


def apply_derived_limit_display(policy: dict, coverages: list) -> None:
    """Overwrite flat limit keys when coverages[] is non-empty."""
    if not coverages:
        return
    derived = derive_policy_limit_display(coverages)
    for key in FLAT_LIMIT_POLICY_KEYS:
        if key not in derived:
            continue
        new_val = derived[key]
        # VIN-scoped physical-damage rows should not blank cargo/reefer/GL flats
        # that were repaired onto the policy dict but are not yet coverage rows.
        if not new_val and _flat_limit_text(policy.get(key)):
            continue
        policy[key] = new_val
    for key in COVERAGE_FLAG_POLICY_KEYS:
        if key not in derived:
            continue
        new_flag = derived[key]
        if not new_flag and policy.get(key):
            continue
        policy[key] = new_flag
    if derived.get("non_trucking_liability_label"):
        policy["non_trucking_liability_label"] = derived["non_trucking_liability_label"]
    # NTL/Bobtail/Unladen-only policies must never retain a flat Primary Auto Liability
    # limit or flag that was emitted on declarations or COI summary rows.
    if derived.get("has_non_trucking_liability") and not derived.get("has_auto_liability"):
        policy["has_auto_liability"] = False
        policy["liability_limit"] = ""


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


def derive_limit_fields_for_diff(coverages: list) -> dict[str, str]:
    """Return flat limit field strings derived from structured coverage rows."""
    derived = derive_policy_limit_display(coverages or [])
    return {key: str(derived.get(key) or "").strip() for key in FLAT_LIMIT_POLICY_KEYS}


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
