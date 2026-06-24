"""Resolve policy limits from structured coverage rows (single source of truth)."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from core.coverage_ontology import (
    CoverageFamily,
    summarize_auto_liability,
    summarize_cargo,
    summarize_general_liability,
    summarize_med_pay,
    summarize_physical_damage,
    summarize_pip,
    summarize_um_uim,
)
from core.display_format import (
    format_currency,
    format_deductible,
    format_liability_summary,
    format_med_pay_display,
    format_um_uim_summary,
)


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
    cargo: LimitSlot = field(default_factory=LimitSlot)
    cargo_deductible: LimitSlot = field(default_factory=LimitSlot)
    general_liability: LimitSlot = field(default_factory=LimitSlot)
    um_uim: LimitSlot = field(default_factory=LimitSlot)
    med_pay: LimitSlot = field(default_factory=LimitSlot)
    pip: LimitSlot = field(default_factory=LimitSlot)
    comp_deductible: LimitSlot = field(default_factory=LimitSlot)
    coll_deductible: LimitSlot = field(default_factory=LimitSlot)
    has_auto_liability: bool = False
    has_general_liability: bool = False
    has_cargo: bool = False
    has_full_collision: bool = False


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def coverage_to_dict(coverage: Any) -> dict:
    if isinstance(coverage, dict):
        return coverage
    limits = {
        "per_person": getattr(coverage, "per_person", None),
        "per_accident": getattr(coverage, "per_accident", None),
        "per_occurrence": getattr(coverage, "per_occurrence", None),
        "combined_single_limit": getattr(coverage, "combined_single_limit", None),
        "aggregate": getattr(coverage, "aggregate", None),
    }
    return {
        "coverage_code": getattr(coverage, "coverage_code", None),
        "family": getattr(coverage, "family", None),
        "limit_structure": getattr(coverage, "limit_structure", None),
        "limits": limits,
        "deductible": getattr(coverage, "deductible", None),
        "limit_descriptor": getattr(coverage, "limit_descriptor", None),
    }


def coverages_to_dict_list(policy: Any) -> list[dict]:
    rows = getattr(policy, "coverages", None) or []
    return [coverage_to_dict(c) for c in rows]


def resolve_limits_from_coverages(coverages: list) -> PolicyLimitView:
    """Resolve limits from an in-memory coverages list (extraction review JSON)."""
    return resolve_policy_limits(SimpleNamespace(coverages=coverages or []))


def resolve_policy_limits(policy: Any) -> PolicyLimitView:
    """Build a PolicyLimitView from ORM coverages, with legacy policy-column fallback."""
    covs = coverages_to_dict_list(policy)
    view = PolicyLimitView()

    view.has_auto_liability = any(c.get("family") == CoverageFamily.AUTO_LIABILITY for c in covs)
    view.has_general_liability = any(c.get("family") == CoverageFamily.GENERAL_LIABILITY for c in covs)
    view.has_cargo = any(c.get("family") == CoverageFamily.CARGO for c in covs)
    view.has_full_collision = any(c.get("family") == CoverageFamily.PHYSICAL_DAMAGE for c in covs)

    auto_struct = summarize_auto_liability(covs)
    if auto_struct:
        view.auto_liability = LimitSlot(
            amount=auto_struct.get("value")
            if auto_struct.get("type") in ("csl", "per_occurrence")
            else None,
            structured=auto_struct,
        )

    gl_struct = summarize_general_liability(covs)
    if gl_struct:
        view.general_liability = LimitSlot(
            amount=gl_struct.get("value"),
            structured=gl_struct,
        )

    cargo_struct = summarize_cargo(covs)
    if cargo_struct:
        view.cargo = LimitSlot(amount=cargo_struct.get("value"))
        view.cargo_deductible = LimitSlot(deductible=_coerce_int(cargo_struct.get("deductible")))
        view.has_cargo = True

    um_text = summarize_um_uim(covs)
    if um_text:
        view.um_uim = LimitSlot(descriptor=um_text)

    med_text = summarize_med_pay(covs)
    if med_text:
        if med_text == "Included":
            view.med_pay = LimitSlot(descriptor="Included")
        else:
            from core.coverage_normalization import _to_int

            view.med_pay = LimitSlot(amount=_to_int(med_text))

    pip_text = summarize_pip(covs)
    if pip_text:
        from core.coverage_normalization import _to_int

        view.pip = LimitSlot(amount=_to_int(pip_text))

    phys = summarize_physical_damage(covs)
    if phys:
        comp = phys.get("comp")
        coll = phys.get("coll")
        if comp and comp != "Exists":
            from core.coverage_normalization import _to_int

            view.comp_deductible = LimitSlot(amount=_to_int(comp))
        elif comp == "Exists":
            view.comp_deductible = LimitSlot(descriptor="Exists")
        if coll and coll != "Exists":
            from core.coverage_normalization import _to_int

            view.coll_deductible = LimitSlot(amount=_to_int(coll))
        elif coll == "Exists":
            view.coll_deductible = LimitSlot(descriptor="Exists")

    return view


def numeric_limit_amount(slot: LimitSlot) -> float:
    """Return a numeric amount for eligibility checks and sorting."""
    if slot.structured:
        structured = slot.structured
        kind = structured.get("type")
        if kind == "csl":
            return float(structured.get("value") or 0)
        if kind == "per_occurrence":
            return float(structured.get("value") or 0)
        if kind == "split":
            return float(structured.get("bi_accident") or structured.get("bi_person") or 0)
    return float(slot.amount or 0)


def format_policy_limits(view: PolicyLimitView) -> dict[str, str]:
    """Format resolved limits for COI payload and UI display."""
    auto_text = format_liability_summary(view.auto_liability.structured)
    if not auto_text and view.auto_liability.amount is not None:
        auto_text = format_currency(view.auto_liability.amount)

    gl_text = format_liability_summary(view.general_liability.structured)
    if not gl_text and view.general_liability.amount is not None:
        gl_text = format_currency(view.general_liability.amount)

    cargo_text = format_currency(view.cargo.amount) if view.cargo.amount is not None else ""
    cargo_ded_text = format_deductible(view.cargo_deductible.deductible) if view.cargo_deductible.deductible is not None else ""
    if not cargo_ded_text and view.cargo_deductible.amount is not None:
        cargo_ded_text = format_deductible(view.cargo_deductible.amount)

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
        "general_liability_limit": gl_text or "",
        "gl_occurrence_limit": gl_text or "",
        "cargo_limit": cargo_text,
        "cargo_deductible": cargo_ded_text or "$1,000",
        "um_uim_limit": um_text,
        "med_pay_limit": med_text,
        "pip_limit": pip_text,
        "comp_deductible": comp_text,
        "coll_deductible": coll_text,
        "has_auto_liability": view.has_auto_liability,
        "has_general_liability": view.has_general_liability,
        "has_cargo": view.has_cargo,
        "has_full_collision": view.has_full_collision,
    }
