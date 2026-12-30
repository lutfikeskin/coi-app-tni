"""Resolve policy limits from structured coverage rows (single source of truth)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from policyextract.ontology.display import (
    format_currency,
    format_deductible,
    format_liability_summary,
    format_med_pay_display,
    format_um_uim_summary,
)
from policyextract.ontology.normalization import coerce_limit_int, enrich_coverage_from_registry
from policyextract.ontology.registry import (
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
from policyextract.registry.capabilities import (
    COI_AUTO_LINE,
    COI_GENERAL_LIABILITY_LINE,
    has_capability,
)

GL_FLAT_REPAIR_FIELDS = (
    "gl_occurrence_limit",
    "gl_general_aggregate",
    "gl_products_completed_operations_aggregate",
    "gl_personal_adv_limit",
    "gl_fire_damage_limit",
    "gl_med_exp_limit",
)

_OPTIONAL_GL_SUBLIMIT_FLAT_KEYS = frozenset(
    {
        "gl_personal_adv_limit",
        "gl_fire_damage_limit",
        "gl_med_exp_limit",
    }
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
    gl_personal_adv: LimitSlot = field(default_factory=LimitSlot)
    gl_fire_damage: LimitSlot = field(default_factory=LimitSlot)
    gl_med_exp: LimitSlot = field(default_factory=LimitSlot)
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


def _is_vehicle_scoped_coverage(coverage: Mapping[str, Any]) -> bool:
    if coverage.get("vehicle_id") is not None:
        return True
    vin = str(coverage.get("vehicle_vin") or "").strip()
    return bool(vin)


def _summarize_gl_med_exp(covs: list[dict]) -> LimitSlot:
    unattached_med_pay = [
        c
        for c in covs
        if c.get("coverage_code") == "MED_PAY" and not _is_vehicle_scoped_coverage(c)
    ]
    if not unattached_med_pay:
        return LimitSlot()
    med_text = summarize_med_pay(unattached_med_pay)
    if med_text:
        if med_text == "Included":
            return LimitSlot(descriptor="Included")
        return LimitSlot(amount=coerce_limit_int(med_text))
    descriptor = _first_coverage_descriptor(unattached_med_pay, "MED_PAY")
    return LimitSlot(descriptor=descriptor) if descriptor else LimitSlot()


def coverage_to_dict(coverage: Any) -> dict:
    if isinstance(coverage, dict):
        return {
            **coverage,
            "limits": {
                **(coverage.get("limits") or {}),
                **{
                    key: coverage[key]
                    for key in (
                        "per_person",
                        "per_accident",
                        "per_occurrence",
                        "combined_single_limit",
                        "aggregate",
                    )
                    if coverage.get(key) is not None
                },
            },
        }
    limits = {
        "per_person": getattr(coverage, "per_person", None),
        "per_accident": getattr(coverage, "per_accident", None),
        "per_occurrence": getattr(coverage, "per_occurrence", None),
        "combined_single_limit": getattr(coverage, "combined_single_limit", None),
        "aggregate": getattr(coverage, "aggregate", None),
    }
    out = {
        "coverage_code": getattr(coverage, "coverage_code", None),
        "family": getattr(coverage, "family", None),
        "type": getattr(coverage, "type", None),
        "display_name": getattr(coverage, "type", None),
        "limit_structure": getattr(coverage, "limit_structure", None),
        "limits": limits,
        "deductible": getattr(coverage, "deductible", None),
        "limit_descriptor": getattr(coverage, "limit_descriptor", None),
        "limit_per_person": getattr(coverage, "limit_per_person", None),
        "limit_per_accident": getattr(coverage, "limit_per_accident", None),
        "limit_property_damage": getattr(coverage, "limit_property_damage", None),
    }
    vehicle_id = getattr(coverage, "vehicle_id", None)
    if vehicle_id is not None:
        out["vehicle_id"] = vehicle_id
    vehicle_vin = getattr(coverage, "vehicle_vin", None)
    if vehicle_vin:
        out["vehicle_vin"] = vehicle_vin
    return out


def coverages_to_dict_list(policy: Any) -> list[dict]:
    rows = getattr(policy, "coverages", None) or []
    # limit_structure is not a relational column. Rehydrate static registry metadata
    # before deriving display limits so ORM and incoming extraction rows compare alike.
    return [enrich_coverage_from_registry(coverage_to_dict(c)) for c in rows]


def resolve_limits_from_coverages(
    coverages: list, *, policy_type: str | None = None
) -> PolicyLimitView:
    """Resolve limits from an in-memory coverages list (extraction review JSON)."""
    return resolve_policy_limits(
        SimpleNamespace(coverages=coverages or [], policy_type=policy_type)
    )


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
    elif products_descriptor := _first_coverage_descriptor(covs, "GL_PRODUCTS_COMP_OPS"):
        view.gl_products_completed_operations = LimitSlot(descriptor=products_descriptor)
    gl_personal_adv = _best_coverage_limit(covs, "GL_PERSONAL_ADV_INJURY", "per_occurrence")
    if gl_personal_adv is not None:
        view.gl_personal_adv = LimitSlot(amount=gl_personal_adv)
    elif personal_adv_descriptor := _first_coverage_descriptor(covs, "GL_PERSONAL_ADV_INJURY"):
        view.gl_personal_adv = LimitSlot(descriptor=personal_adv_descriptor)
    gl_fire_damage = _best_coverage_limit(covs, "GL_DAMAGE_RENTED_PREMISES", "per_occurrence")
    if gl_fire_damage is not None:
        view.gl_fire_damage = LimitSlot(amount=gl_fire_damage)
    elif fire_damage_descriptor := _first_coverage_descriptor(covs, "GL_DAMAGE_RENTED_PREMISES"):
        view.gl_fire_damage = LimitSlot(descriptor=fire_damage_descriptor)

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

    # Resolve GL Medical Expense ONLY when MED_PAY is positively attributable to
    # GL (standalone GL or unambiguous GL-only coverages with no auto coverages
    # and no vehicle-scoped rows). On mixed Auto+GL policies, fail closed so
    # Auto MED_PAY never leaks into or overwrites GL Medical Expense.
    policy_type = str(getattr(policy, "policy_type", None) or "").strip().lower()
    is_standalone_gl_policy = has_capability(policy_type, COI_GENERAL_LIABILITY_LINE)
    is_auto_policy = bool(policy_type) and has_capability(policy_type, COI_AUTO_LINE)
    has_auto_coverages = (
        view.has_auto_liability
        or view.has_non_trucking_liability
        or view.has_full_collision
        or view.um_uim.has_value()
        or view.pip.has_value()
        or any(_is_vehicle_scoped_coverage(c) for c in covs)
    )
    if (
        not is_auto_policy
        and not has_auto_coverages
        and (is_standalone_gl_policy or (not policy_type and view.has_general_liability))
    ):
        view.gl_med_exp = _summarize_gl_med_exp(covs)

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


def _first_coverage_descriptor(covs: list[dict], coverage_code: str) -> str | None:
    for coverage in covs:
        if coverage.get("coverage_code") != coverage_code:
            continue
        descriptor = str(coverage.get("limit_descriptor") or "").strip()
        if descriptor:
            return descriptor
    return None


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
        else (view.gl_products_completed_operations.descriptor or "")
    )
    gl_personal_adv_text = (
        format_currency(view.gl_personal_adv.amount)
        if view.gl_personal_adv.amount is not None
        else (view.gl_personal_adv.descriptor or "")
    )
    gl_fire_damage_text = (
        format_currency(view.gl_fire_damage.amount)
        if view.gl_fire_damage.amount is not None
        else (view.gl_fire_damage.descriptor or "")
    )
    gl_med_exp_text = format_med_pay_display(
        view.gl_med_exp.amount, view.gl_med_exp.descriptor
    ) or (view.gl_med_exp.descriptor or "")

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
        "gl_personal_adv_limit": gl_personal_adv_text,
        "gl_fire_damage_limit": gl_fire_damage_text,
        "gl_med_exp_limit": gl_med_exp_text,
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


def derive_policy_limit_display(
    coverages: list, *, policy_type: str | None = None
) -> dict[str, str | bool]:
    """Return formatted flat limit fields from structured coverage rows."""
    return format_policy_limits(resolve_limits_from_coverages(coverages, policy_type=policy_type))


def apply_derived_limit_display(
    policy: dict, coverages: list, *, policy_type: str | None = None
) -> None:
    """Overwrite flat limit keys when coverages[] is non-empty."""
    if not coverages:
        return
    resolved_policy_type = policy_type if policy_type is not None else policy.get("policy_type")
    derived = derive_policy_limit_display(coverages, policy_type=resolved_policy_type)
    for key in FLAT_LIMIT_POLICY_KEYS:
        if key not in derived:
            continue
        new_val = derived[key]
        # Keep non-GL policies clean of optional empty GL sub-limit flat keys.
        if (
            key in _OPTIONAL_GL_SUBLIMIT_FLAT_KEYS
            and not new_val
            and not derived.get("has_general_liability")
            and key not in policy
        ):
            continue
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


def derive_limit_fields_for_diff(coverages: list) -> dict[str, str]:
    """Return flat limit field strings derived from structured coverage rows."""
    derived = derive_policy_limit_display(coverages or [])
    return {key: str(derived.get(key) or "").strip() for key in FLAT_LIMIT_POLICY_KEYS}
