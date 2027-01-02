"""Resolve ACORD rows from authorized policy records without merging policies."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import combinations

from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from core import business_time
from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.coi_physical_damage import has_physical_damage_schedule
from core.application.coi_slots import (
    SLOT_LABELS,
    SLOT_ORDER,
    allocate_insurer_letters,
    evaluate_policy_coi_eligibility,
    insured_key,
    line_codes,
    normalized,
)
from core.application.errors import ApplicationValidationError, ConflictError
from core.coi_payload import COIService
from core.database import Policy
from policyextract._util.vehicle import normalize_vin
from policyextract.ontology.display import format_limit_for_pdf
from policyextract.ontology.limits import _is_vehicle_scoped_coverage, coverage_to_dict
from policyextract.ontology.registry import NON_TRUCKING_CODES


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    policy: Policy
    data: dict
    warning: str
    active: bool


@dataclass(frozen=True)
class SlotChoices:
    options: dict[str, list[Source]]
    exclusions: tuple[str, ...]
    recorded_gl: bool = False
    primary_conflicts: frozenset[str] = frozenset()
    primary_missing_limits: str = ""

    def defaults(self, primary, *, lienholder=False):
        selected = {}
        for slot, sources in self.options.items():
            own = next((s for s in sources if s.policy.id == primary.id), None)
            active = [s for s in sources if s.active]
            if own:
                selected[slot] = own
            elif len(active) == 1:
                selected[slot] = active[0]
        # Physical damage needs an explicit vehicle selection. Cargo shares that row.
        selected.pop("cargo" if lienholder else "physical_damage", None)
        return selected

    def resolve(self, keys):
        selected = {}
        for slot, key in keys.items():
            for source in self.options.get(slot, ()):
                if key == source.key:
                    selected[slot] = source
                    break
            else:
                raise ApplicationValidationError(
                    "A source policy changed or is no longer eligible. Reload and select the coverage sources again.",
                    error_code="coi.source_unavailable",
                )
        return selected


def _scope(portfolio, tenant, *conditions):
    query = portfolio.query
    return (
        query.session.query(Policy)
        .filter(
            or_(*conditions),
            query.policy_tenant_clause(tenant),
            or_(
                Policy.customer_id.is_(None),
                Policy.customer.has(query.customer_tenant_clause(tenant)),
            ),
        )
        .options(
            selectinload(Policy.coverages),
            selectinload(Policy.vehicles),
            selectinload(Policy.policy_term),
            selectinload(Policy.policy_master),
        )
        .order_by(Policy.id)
    )


def _limit_values(policy, codes, column):
    return {getattr(c, column) for c in policy.coverages if c.coverage_code in codes} - {None}


def _conflicting(policy, code, *columns):
    return any(len(_limit_values(policy, {code}, column)) > 1 for column in columns)


def _slot_labels(policy, data):
    """A None label means conflicting records. An empty label means no recorded amounts."""
    codes = [c.coverage_code for c in policy.coverages]
    gl_codes = [code for code in codes if code and code.startswith("GL_")]
    duplicate_gl = len(gl_codes) != len(set(gl_codes))
    if data["gl_occurrence_limit"] or duplicate_gl:
        unattached_med_pay = {
            c.per_person
            for c in policy.coverages
            if c.coverage_code == "MED_PAY"
            and c.per_person is not None
            and not _is_vehicle_scoped_coverage(coverage_to_dict(c))
        }
        conflict = duplicate_gl or (data["gl_med_exp_limit"] and len(unattached_med_pay) > 1)
        label = " / ".join(
            filter(None, (data["gl_occurrence_limit"], data["gl_general_aggregate"]))
        )
        yield "gl", None if conflict else label
    if data["has_auto_liability"] and data["liability_limit"]:
        conflict = (
            _conflicting(policy, "AUTO_LIAB_CSL", "combined_single_limit")
            or _conflicting(policy, "AUTO_LIAB_BI", "per_person", "per_accident")
            or _conflicting(policy, "AUTO_LIAB_PD", "per_occurrence")
        )
        yield "auto", None if conflict else data["liability_limit"]
    if data["cargo_limit"]:
        conflict = any(
            _conflicting(policy, code, "per_occurrence", "deductible")
            for code in ("CARGO_LEGAL_LIAB", "CARGO_REEFER")
        )
        yield "cargo", None if conflict else data["cargo_limit"]
    if has_physical_damage_schedule(policy):
        yield "physical_damage", "Vehicle schedule"
    ntl_count = sum(c in NON_TRUCKING_CODES for c in codes)
    if ntl_count > 1:
        yield "ntl", None
    elif ntl_count == 1 and data["non_trucking_liability_limit"]:
        yield "ntl", data["non_trucking_liability_limit"]
    policy_type = normalized(getattr(policy, "policy_type", ""))
    if policy_type in {"umbrella", "excess", "excess_liability"}:
        data["umbrella_type"] = "umbrella" if policy_type == "umbrella" else "excess"
        yield (
            "umbrella",
            _recorded_limits(
                policy,
                data,
                {
                    "umbrella_occurrence": (
                        {"UMBRELLA", "UMBRELLA_OCCURRENCE", "EXCESS", "EXCESS_OCCURRENCE"},
                        "per_occurrence",
                    ),
                    "umbrella_aggregate": (
                        {"UMBRELLA", "UMBRELLA_AGGREGATE", "EXCESS", "EXCESS_AGGREGATE"},
                        "aggregate",
                    ),
                },
            ),
        )
    if policy_type in {"workers_comp", "workers_compensation", "wc"}:
        yield (
            "wc",
            _recorded_limits(
                policy,
                data,
                {
                    "wc_accident": ({"EL_EACH_ACCIDENT", "WC_EACH_ACCIDENT"}, "per_accident"),
                    "wc_employee": (
                        {"EL_DISEASE_EACH_EMPLOYEE", "WC_DISEASE_EACH_EMPLOYEE"},
                        "per_person",
                    ),
                    "wc_policy": ({"EL_DISEASE_POLICY", "WC_DISEASE_POLICY"}, "aggregate"),
                },
            ),
        )


def _recorded_limits(policy, data, specs):
    limits = {}
    for field, (codes, column) in specs.items():
        values = _limit_values(policy, codes, column)
        if len(values) > 1:
            return None
        if values:
            limits[field] = format_limit_for_pdf(values.pop())
    data.update(limits)
    return " / ".join(filter(None, limits.values()))


def _same_insured(left, right):
    return insured_key(left.insured_name) == insured_key(right.insured_name) and not (
        left.business_name
        and right.business_name
        and insured_key(left.business_name) != insured_key(right.business_name)
    )


def customer_policies(portfolio, customer_id, tenant_id):
    """Return a safe starting policy, or choices when any anchor would guess a line."""
    today = business_time.today()
    active = [
        p
        for p in _scope(portfolio, tenant_id, Policy.customer_id == customer_id)
        if evaluate_policy_coi_eligibility(p, today).active
    ]
    if len(active) <= 1 or any(not _same_insured(a, b) for a, b in combinations(active, 2)):
        return active
    lines = {}
    for policy in active:
        labels = _slot_labels(policy, COIService.build_generation_payload(policy))
        lines[policy.id] = {slot for slot, label in labels if label}
    ambiguous = {slot for slot in SLOT_ORDER if sum(slot in items for items in lines.values()) > 1}
    for slot in ("auto", *SLOT_ORDER):
        for p in active:
            if slot in lines[p.id] and not ambiguous.intersection(lines[p.id]):
                return [p]
    return active


def source_options(portfolio, primary):
    today = business_time.today()
    options = {}
    exclusions = []
    primary_conflicts = set()
    primary_missing_limits = ""
    recorded_gl = False
    conditions = []
    if getattr(primary, "customer_id", None):
        conditions.append(Policy.customer_id == primary.customer_id)
    if getattr(primary, "account_id", None):
        conditions.append(Policy.account_id == primary.account_id)
    if not getattr(primary, "version", None):
        return SlotChoices({}, ())
    policies = [primary]
    if conditions:
        tenant = portfolio.query.get_policy_tenant_id(primary.id)
        policies.extend(_scope(portfolio, tenant, *conditions).filter(Policy.id != primary.id))
    for policy in policies:
        status = evaluate_policy_coi_eligibility(policy, today)
        reason = status.reason
        same_insured = _same_insured(policy, primary)
        if same_insured and (
            normalized(policy.policy_type) == "general_liability"
            or any(
                (c.coverage_code or "").startswith("GL_") or c.family == "general_liability"
                for c in policy.coverages
            )
        ):
            recorded_gl = True
        if policy is not primary:
            if not reason and not same_insured:
                reason = "Different named insured"
            if not reason and not (
                policy.policy_term
                and policy.policy_master
                and policy.effective_date
                and policy.expiration_date
                and (policy.underwriter_name or policy.carrier_name)
            ):
                reason = "Incomplete policy or term"
            if reason:
                exclusions.append(f"{policy.policy_number} · {reason}")
                continue
        if reason:
            continue
        key = f"{primary.id}.{primary.version}.{policy.id}.{policy.version}"
        data = COIService.build_generation_payload(policy)
        title = f"{data['carrier_name']} · {policy.policy_number} · {policy.effective_date} – {policy.expiration_date}"
        for slot, limit in _slot_labels(policy, data):
            if limit is None:
                exclusions.append(
                    f"{policy.policy_number} · Conflicting {SLOT_LABELS[slot]} limits"
                )
                if policy is primary:
                    primary_conflicts.add(slot)
                continue
            if not limit:
                reason = f"Missing {SLOT_LABELS[slot]} limits"
                exclusions.append(f"{policy.policy_number} · {reason}")
                if policy is primary:
                    primary_missing_limits = reason
                continue
            label = f"{title} · {limit}"
            if status.future:
                label += " · Future"
            options.setdefault(slot, []).append(
                Source(key, label, policy, data, status.warning, status.active)
            )
    return SlotChoices(
        options,
        tuple(exclusions),
        recorded_gl=recorded_gl,
        primary_conflicts=frozenset(primary_conflicts),
        primary_missing_limits=primary_missing_limits,
    )


def selected_sources(portfolio, primary, keys):
    status = evaluate_policy_coi_eligibility(primary, business_time.today())
    if status.reason:
        raise ApplicationValidationError(status.reason)
    return source_options(portfolio, primary).resolve(keys) if keys else {}


def vehicle_policy(primary, sources):
    for slot in ("physical_damage", "auto", "ntl"):
        if slot in sources:
            return sources[slot].policy
    return primary


def resolve_coverage(portfolio, primary, coverage, coi_type):
    status = evaluate_policy_coi_eligibility(primary, business_time.today())
    if status.reason:
        raise ApplicationValidationError(status.reason)
    choices = source_options(portfolio, primary)
    lienholder = coi_type == "Lienholder"
    if coverage is None:
        sources = choices.defaults(primary, lienholder=lienholder)
        coverage = CoiCoverageFormInput(
            slot_sources={k: s.key for k, s in sources.items()}, slot_mode=True
        )
    else:
        sources = choices.resolve(coverage.source_keys)
    # Legacy forms express selection with booleans.
    for slot, enabled in (
        ("gl", coverage.has_general_liability),
        ("auto", coverage.has_auto_liability),
        ("cargo", coverage.has_cargo and not lienholder),
        ("physical_damage", coverage.include_physical_damage or lienholder),
        ("ntl", not coverage.slot_mode and coverage.has_non_trucking_liability is not False),
    ):
        if not enabled or slot in sources:
            continue
        if slot in choices.primary_conflicts:
            raise ApplicationValidationError(
                f"Conflicting {SLOT_LABELS[slot]} limits. Correct the policy before issuing a COI."
            )
        own = next((s for s in choices.options.get(slot, ()) if s.policy is primary), None)
        if own:
            sources[slot] = own
        elif slot == "physical_damage" and choices.options.get(slot):
            raise ApplicationValidationError(
                "Choose a physical damage policy for the selected vehicles."
            )
        elif slot == "gl" and (choices.recorded_gl or choices.options.get(slot)):
            raise ApplicationValidationError(
                "Choose a recorded General Liability policy or correct its limits."
            )
    if not sources and choices.primary_missing_limits:
        raise ApplicationValidationError(choices.primary_missing_limits)
    if "physical_damage" in sources:
        coverage = replace(coverage, include_physical_damage=True)
    if "cargo" in sources and (coverage.include_physical_damage or lienholder):
        allocate_insurer_letters({slot: source.data for slot, source in sources.items()})
        raise ApplicationValidationError(
            "Cargo and physical damage share a certificate row. Choose one."
        )
    return coverage, sources


def preparation_changed():
    return ConflictError(
        "The certificate details changed after it was prepared. Reload and prepare it again.",
        error_code="coi.preparation_changed",
    )


def _check_ntl_schedule(policy, listed):
    scheduled = policy.vehicles
    ntl = next(c for c in policy.coverages if c.coverage_code in NON_TRUCKING_CODES)
    if ntl.vehicle_id is not None:
        scheduled = [v for v in scheduled if v.id == ntl.vehicle_id]
        if not scheduled:
            raise ApplicationValidationError("Check the Non-Trucking Liability vehicle assignment.")
    if scheduled:
        allowed = {normalize_vin(v.vin) for v in scheduled}
        if not listed or any(
            not normalize_vin(v.vin) or normalize_vin(v.vin) not in allowed for v in listed
        ):
            raise ApplicationValidationError(
                "The Non-Trucking Liability schedule does not cover every selected vehicle."
            )


_LINE_FIELDS = {
    "gl": (
        "gl_occurrence_limit",
        "gl_fire_damage_limit",
        "gl_med_exp_limit",
        "gl_personal_adv_limit",
        "gl_general_aggregate",
        "gl_products_aggregate",
        "general_liability_limit",
        "gl_trigger",
        "gl_aggregate_per",
        "gl_aggregate_other",
        "gl_waiver",
    ),
    "auto": ("liability_limit", "auto_split", "auto_symbols"),
    "cargo": ("cargo_limit", "cargo_deductible", "has_reefer", "reefer_limit", "reefer_deductible"),
    "ntl": ("non_trucking_liability_limit", "non_trucking_liability_label"),
    "umbrella": ("umbrella_type", "umbrella_occurrence", "umbrella_aggregate"),
    "wc": ("wc_accident", "wc_employee", "wc_policy"),
    "physical_damage": ("comp_deductible", "coll_deductible"),
}
_FLAGS = {
    "gl": "has_general_liability",
    "auto": "has_auto_liability",
    "cargo": "has_cargo",
    "ntl": "has_non_trucking_liability",
}


def apply_sources(primary, sources, vehicles, payload, coverage):
    """Project only each row's own fields. Keep flat values for workflow validation."""
    combined = any(source.policy.id != primary.id for source in sources.values())
    if combined:
        original = COIService.build_generation_payload(primary)
        if insured_key(original["insured_name"]) != insured_key(payload["insured_name"]) or any(
            normalized(original[k]) != normalized(payload[k])
            for k in ("carrier_name", "naic_number")
        ):
            raise ApplicationValidationError(
                "Keep the recorded insured and insurer identity when combining policies."
            )
    if "ntl" not in sources:
        payload["has_non_trucking_liability"] = False
    lines = {}
    versions = {}
    warnings = []
    for slot in SLOT_ORDER:
        source = sources.get(slot)
        if source is None:
            if slot == "physical_damage":
                if not (coverage.include_physical_damage or payload["coi_type"] == "Lienholder"):
                    continue
            elif slot not in _FLAGS or not payload.get(_FLAGS[slot]):
                continue
        data = source.data if source else payload
        policy = source.policy if source else primary
        if source and source.warning:
            warnings.append(source.warning)
        if slot == "ntl" and source:
            _check_ntl_schedule(policy, vehicles or primary.vehicles)
        if slot == "gl" and source:
            payload.update(gl_policy_backed=True, gl_limits_preset="")
        if slot in _FLAGS:
            payload[_FLAGS[slot]] = True
        if slot == "physical_damage":
            data = {
                **data,
                "comp_deductible": coverage.comp_deductible,
                "coll_deductible": coverage.coll_deductible,
            }
        values = {key: data.get(key, "") for key in _LINE_FIELDS[slot]}
        payload.update(values)
        addl, waiver = line_codes(slot, data, payload["coi_type"], coverage.line_overrides)
        # Combined certificates keep each policy's own insurer identity.
        insurer = data if combined else payload
        lines[slot] = {
            "carrier_name": insurer["carrier_name"],
            "naic_number": insurer["naic_number"],
            "policy_number": data["policy_number"],
            "effective_date": data["effective_date"],
            "expiration_date": data["expiration_date"],
            **values,
            "addl_insd": addl,
            "subr_wvd": waiver,
        }
        versions[slot] = [policy.id, policy.version]
    allocate_insurer_letters(lines)
    if "cargo" in lines and "physical_damage" in lines:
        raise ApplicationValidationError(
            "Cargo and physical damage share a certificate row. Choose one."
        )
    payload.update(
        line_sources=lines, slot_versions=versions, policy_warnings=list(dict.fromkeys(warnings))
    )
