"""Additional coverage sources for a certificate. Never merge the policies."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import selectinload

from core import business_time
from core.application.errors import ApplicationValidationError
from core.coi_payload import COIService
from core.database import Policy, PolicyTerm
from policyextract._util.vehicle import normalize_vin
from policyextract.ontology.limits import format_policy_limits, resolve_policy_limits
from policyextract.ontology.registry import NON_TRUCKING_CODES


def _name(value):
    return " ".join((value or "").casefold().split())


def _active(policy):
    term = policy.policy_term
    today = business_time.today()
    return (
        term is not None
        and policy.policy_master is not None
        and term.policy_master_id == policy.policy_master_id
        and term.tenant_id == policy.policy_master.tenant_id
        and _name(policy.policy_master.status) == "active"
        and _name(term.term_status) == "active"
        and term.effective_date == policy.effective_date
        and term.expiration_date == policy.expiration_date
        and _name(policy.policy_status) == "active"
        and _name(policy.status) == "active"
        and not policy.replaced_by_policy_id
        and policy.effective_date is not None
        and policy.expiration_date is not None
        and policy.effective_date <= today < policy.expiration_date
        and bool(_name(policy.insured_name))
        and bool(_name(policy.policy_number))
        and bool(_name(policy.underwriter_name) or _name(policy.carrier_name))
    )


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    policy: Policy
    limits: dict


def _choices(portfolio, primary):
    """Use the same eligibility check for selection, preview, issue and preview download."""
    if not getattr(primary, "customer_id", None) or not _active(primary):
        return
    tenant = portfolio.query.get_policy_tenant_id(primary.id)
    related = (
        portfolio.query.session.query(Policy)
        .join(PolicyTerm, PolicyTerm.id == Policy.policy_term_id)
        .filter(
            Policy.customer_id == primary.customer_id,
            Policy.id != primary.id,
            PolicyTerm.tenant_id == tenant,
            portfolio.query.policy_tenant_clause(tenant),
            Policy.customer.has(portfolio.query.customer_tenant_clause(tenant)),
        )
        .options(
            selectinload(Policy.coverages),
            selectinload(Policy.vehicles),
            selectinload(Policy.policy_term),
            selectinload(Policy.policy_master),
        )
        .order_by(Policy.id)
    )
    for other in related:
        if not _active(other) or _name(other.insured_name) != _name(primary.insured_name):
            continue
        if (
            _name(primary.business_name)
            and _name(other.business_name)
            and (_name(primary.business_name) != _name(other.business_name))
        ):
            continue
        if primary.account_id and other.account_id and primary.account_id != other.account_id:
            continue
        key = f"{primary.id}.{primary.version}.{other.id}.{other.version}"
        limits = format_policy_limits(resolve_policy_limits(other))
        title = f"{other.underwriter_name or other.carrier_name} · {other.policy_number} · {other.effective_date} – {other.expiration_date}"
        codes = [c.coverage_code for c in other.coverages]
        if (
            limits["non_trucking_liability_limit"]
            and sum(c in NON_TRUCKING_CODES for c in codes) == 1
            and not any(c.coverage_code in NON_TRUCKING_CODES for c in primary.coverages)
        ):
            label = f"{title} · {limits['non_trucking_liability_label']} {limits['non_trucking_liability_limit']}"
            yield "ntl", Source(key, label, other, limits)
        if (
            limits["gl_occurrence_limit"]
            and limits["gl_general_aggregate"]
            and all(
                codes.count(code) <= 1
                for code in ("GL_OCCURRENCE", "GL_AGGREGATE", "GL_PRODUCTS_COMP_OPS")
            )
        ):
            label = f"{title} · {limits['gl_occurrence_limit']} / {limits['gl_general_aggregate']}"
            yield "gl", Source(key, label, other, limits)


def source_options(portfolio, primary):
    options = {"ntl": [], "gl": []}
    for kind, source in _choices(portfolio, primary):
        options[kind].append((source.key, source.label))
    return {k: tuple(v) for k, v in options.items() if v}


def selected_sources(portfolio, primary, keys):
    if not keys:
        return {}
    found = {
        kind: source
        for kind, source in _choices(portfolio, primary)
        if keys.get(kind) == source.key
    }
    if found.keys() != keys.keys():
        raise ApplicationValidationError(
            "A source policy changed or is no longer eligible. Reload and select the coverage sources again."
        )
    return found


def apply_sources(portfolio, primary, keys, vehicles, payload):
    sources = selected_sources(portfolio, primary, keys)
    if not sources:
        return
    primary_data = COIService.build_generation_payload(primary)
    if any(
        _name(primary_data.get(key)) != _name(payload.get(key))
        for key in ("insured_name", "carrier_name", "naic_number")
    ):
        raise ApplicationValidationError(
            "Keep the recorded insured and insurer identity when combining policies."
        )
    lines = {}
    for kind, source in sources.items():
        data = COIService.build_generation_payload(source.policy)
        lines[kind] = {
            key: data[key]
            for key in (
                "carrier_name",
                "naic_number",
                "policy_number",
                "effective_date",
                "expiration_date",
            )
        }
        if kind == "ntl":
            scheduled = source.policy.vehicles
            ntl = next(c for c in source.policy.coverages if c.coverage_code in NON_TRUCKING_CODES)
            if ntl.vehicle_id is not None:
                scheduled = [v for v in scheduled if v.id == ntl.vehicle_id]
                if not scheduled:
                    raise ApplicationValidationError(
                        "Check the Non-Trucking Liability vehicle assignment."
                    )
            if scheduled:
                allowed = {normalize_vin(v.vin) for v in scheduled}
                listed = vehicles or primary.vehicles
                if not listed or any(
                    not normalize_vin(v.vin) or normalize_vin(v.vin) not in allowed for v in listed
                ):
                    raise ApplicationValidationError(
                        "The Non-Trucking Liability schedule does not cover every selected vehicle."
                    )
            payload.update(
                has_non_trucking_liability=True,
                non_trucking_liability_limit=source.limits["non_trucking_liability_limit"],
                non_trucking_liability_label=source.limits["non_trucking_liability_label"],
            )
        else:
            # No GL preset values may leak into a policy-backed line.
            payload.update(
                has_general_liability=True,
                gl_limits_preset="",
                gl_occurrence_limit=source.limits["gl_occurrence_limit"],
                general_liability_limit=source.limits["gl_occurrence_limit"],
                gl_general_aggregate=source.limits["gl_general_aggregate"],
                gl_products_aggregate=source.limits["gl_products_completed_operations_aggregate"],
                gl_fire_damage_limit="",
                gl_med_exp_limit="",
                gl_personal_adv_limit="",
            )
    payload["line_sources"] = lines
