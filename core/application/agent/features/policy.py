"""Policy lookup, current detail and recorded history."""

from __future__ import annotations

import re
from dataclasses import asdict
from typing import Any, Literal

from pydantic import Field, field_validator
from sqlalchemy.orm import selectinload

from core.application.agent.contracts import (
    Evidence,
    FeatureSpec,
    ToolCall,
    ToolInput,
    ToolResult,
    ToolSpec,
)
from core.application.agent.masking import MASK, mask_email, mask_fields, mask_phone, mask_vin
from core.application.errors import ApplicationValidationError, ResourceNotFoundError
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.database import Policy

Section = Literal["summary", "coverages", "vehicles", "drivers", "additional_interests", "contacts"]

# What the free-text policy search matches (PolicyQueryService.database_policy_search_clause).
SEARCH_FIELDS = (
    "policy number (dashes and spaces ignored), insured and business name, insured street, "
    "city and ZIP, a whole two-letter state, carrier, underwriter, VIN, driver name, "
    "additional interest name or type, servicing customer name and email, Bitrix contact "
    "email, sales manager, responsible agent, and an exact phone number or email of the "
    "servicing customer. It does not match policy type, DOT or MC numbers"
)
_DOT_OR_MC = re.compile(r"\b(?:us\s*)?(?:dot|mc)\b", re.IGNORECASE)


def clean_search_text(value: str) -> str:
    """Collapse spaces. A masked VIN ("…LH1234") searches by its visible characters."""
    return " ".join(value.replace(MASK, " ").split())


class PolicySearchInput(ToolInput):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="Search text; partial text is allowed.",
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=25)

    @field_validator("query")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = clean_search_text(value)
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned


class PolicyGetInput(ToolInput):
    policy_id: int = Field(gt=0, description="Application policy id from policy_search.")
    sections: list[Section] = Field(
        default_factory=lambda: ["summary"],
        min_length=1,
        max_length=5,
        description="Which parts to read. Omitted sections are not retrieved.",
    )
    page: int = Field(default=1, ge=1, le=50, description="Page for list sections.")
    limit: int = Field(default=15, ge=1, le=40, description="Rows per list section.")


class PolicyHistoryInput(ToolInput):
    policy_id: int = Field(gt=0)
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=25)


def policy_row(policy: Policy) -> dict:
    return {
        "policy_id": policy.id,
        "policy_number": policy.policy_number,
        "insured_name": policy.insured_name,
        "business_name": policy.business_name,
        "carrier_name": policy.carrier_name,
        "policy_type": policy.policy_type,
        "status": resolve_policy_status(policy),
        "effective_date": policy.effective_date,
        "expiration_date": policy.expiration_date,
        "customer_id": policy.customer_id,
    }


def policy_search(call: ToolCall, args: PolicySearchInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    base = queries._database_policy_query(args.query)
    total = base.count()
    rows = (
        base.options(
            selectinload(Policy.customer),
            selectinload(Policy.vehicles),
            selectinload(Policy.drivers),
            selectinload(Policy.additional_interests),
        )
        .order_by(queries._relevance_rank(args.query), Policy.updated_at.desc(), Policy.id.desc())
        .offset((args.page - 1) * args.limit)
        .limit(args.limit)
        .all()
    )
    compact = PolicyQueryService._compact_policy_number(args.query)
    contact_ids = queries.contact_point_customer_ids(args.query)
    items = []
    for policy in rows:
        item = policy_row(policy)
        item["exact_policy_number_match"] = bool(compact) and (
            PolicyQueryService._compact_policy_number(policy.policy_number or "") == compact
        )
        item["matched_on"] = list(
            PolicyQueryService.policy_search_matches(policy, args.query, contact_ids)
        )
        items.append(item)
    has_more = args.page * args.limit < total
    data: dict = {"total_matches": total, "returned": len(items), "policies": items}
    limitations = []
    exact = (
        base.filter(PolicyQueryService._compact_policy_number_column() == compact)
        .with_entities(Policy.id, Policy.policy_number)
        .limit(2)
        .all()
        if compact and total > 1
        else []
    )
    if len(exact) == 1:
        # One number equals the search exactly; the rest matched on part of a field.
        data["exact_policy_number_match_id"] = exact[0].id
        limitations.append(
            f"Only policy {exact[0].policy_number} (policy_id {exact[0].id}) has exactly this "
            f"number; the other {total - 1} matched on part of a field. Answer about it unless "
            "the person meant another."
        )
    elif total > 1:
        limitations.append("Several records match. Confirm which one the person means.")
    if total == 0 and _DOT_OR_MC.search(args.query):
        limitations.append("DOT and MC numbers are not searchable in this application.")
    return ToolResult(
        data=data,
        evidence=[Evidence("policy", policy.id) for policy in rows],
        has_more=has_more,
        page=args.page,
        limitations=limitations,
    )


def _page(items: tuple, page: int, limit: int) -> tuple[list, dict]:
    start = (page - 1) * limit
    chunk = list(items[start : start + limit])
    return chunk, {
        "total": len(items),
        "returned": len(chunk),
        "page": page,
        "has_more": start + limit < len(items),
    }


def policy_get(call: ToolCall, args: PolicyGetInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    detail = queries.get_policy_detail_dto(args.policy_id)
    if detail is None:
        raise ResourceNotFoundError("Policy not found.")
    policy = call.session.get(Policy, args.policy_id)
    servicing = detail.servicing_contact
    sections = list(dict.fromkeys(args.sections))
    prior_id, successor_id = queries.renewal_links([detail.id])[detail.id]
    data: dict = {
        "policy_id": detail.id,
        "record_version": detail.version,
        "policy_term_id": policy.policy_term_id if policy is not None else None,
        "renewal": {"prior_policy_id": prior_id, "renewed_by_policy_id": successor_id},
        "sections_retrieved": sections,
        "collection_counts": {
            "coverages": len(detail.coverages),
            "vehicles": len(detail.vehicles),
            "drivers": len(detail.drivers),
            "additional_interests": len(detail.additional_interests),
        },
    }
    has_more = False
    limitations = [
        "An empty recorded value means not recorded, not that the coverage is absent.",
    ]
    if "summary" in sections:
        data["summary"] = {
            "policy_number": detail.policy_number,
            "insured_name": detail.insured_name,
            "business_name": detail.business_name,
            "insured_street": detail.insured_address,
            "insured_city": detail.insured_city,
            "insured_state": detail.insured_state_code,
            "insured_zip": detail.insured_zip,
            "policy_state": (policy.state or None) if policy is not None else None,
            "customer_id": servicing.customer_id if servicing is not None else None,
            "customer_name": (servicing.name or None) if servicing is not None else None,
            "carrier_name": detail.carrier_name,
            "underwriter_name": detail.underwriter_name,
            "naic_number": detail.naic_number,
            "policy_type": detail.policy_type,
            "status": detail.status,
            "effective_date": detail.effective_date,
            "expiration_date": detail.expiration_date,
            "premium_as_recorded": detail.premium,
            "premium_currency": policy.premium_currency if policy is not None else None,
            "premium_source": policy.premium_source if policy is not None else None,
            "bitrix_premium": policy.bitrix_premium if policy is not None else None,
            "financial_responsibility_name": detail.financial_responsibility_name,
            "sales_manager": detail.bitrix_sales_manager_name,
            "responsible_agent": detail.bitrix_responsible_agent_name,
        }
        # Name the gaps so the model reports them instead of guessing.
        data["summary_not_recorded"] = sorted(
            key for key, value in data["summary"].items() if value in (None, "")
        )
        if detail.premium:
            limitations.append("premium_as_recorded is shown exactly as stored.")
        if data["summary"]["bitrix_premium"]:
            limitations.append("bitrix_premium is the Bitrix deal's premium at the last sync.")
    if "contacts" in sections:
        # Personal contact details reach the model only when asked for, and masked.
        # Emails come in the order COI email drafts use (policy_contact_email).
        emails, seen = [], set()
        for value, source in (
            (detail.bitrix_contact_email, "bitrix_deal_contact"),
            (servicing.email if servicing is not None else None, "servicing_customer"),
        ):
            key = str(value or "").strip().casefold()
            if key and key not in seen:
                seen.add(key)
                emails.append({"value": mask_email(value), "source": source})
        phone = servicing.phone if servicing is not None else None
        phones = [{"value": mask_phone(phone), "source": "servicing_customer"}] if phone else []
        data["contacts"] = {"emails": emails, "phones": phones}
        if (not emails or not phones) and detail.bitrix_deal_id:
            limitations.append(
                "The linked Bitrix deal may hold more contact details: crm_deal_contacts."
            )
    list_sections = {
        # Coverages carry vehicle_vin: masked like the vehicles section.
        "coverages": lambda: tuple(
            {
                key: value
                for key, value in mask_fields(asdict(item)).items()
                if value not in (None, "")
            }
            for item in detail.coverages
        ),
        # vehicle_id is what coi_prepare takes to list only some vehicles.
        "vehicles": lambda: tuple(
            {
                "vehicle_id": item.id,
                "year": item.year,
                "make": item.make,
                "model": item.model,
                "vin": mask_vin(item.vin),
                "vehicle_type": item.vehicle_type,
                "gvw": item.gvw,
            }
            for item in detail.vehicles
        ),
        # License numbers are omitted on purpose: they are rarely needed and sensitive.
        "drivers": lambda: tuple(
            {"full_name": item.full_name, "is_excluded": item.is_excluded}
            for item in detail.drivers
        ),
        "additional_interests": lambda: tuple(
            mask_fields(asdict(item)) for item in detail.additional_interests
        ),
    }
    for section, build in list_sections.items():
        if section in sections:
            rows, meta = _page(build(), args.page, args.limit)
            data[section] = {"items": rows, **meta}
            has_more = has_more or meta["has_more"]
    return ToolResult(
        data=data,
        evidence=[Evidence("policy", detail.id)],
        has_more=has_more,
        page=args.page,
        limitations=limitations,
    )


# History changes carry whole old and new driver lists. The model sees the same
# driver fields as ``policy_get``; license numbers never reach it. VINs, emails
# and phones are masked like everywhere else, whether a change's field names
# them ("vin", "bitrix_contact_email") or a nested key does ("vehicle_vin").
_HISTORY_DRIVER_FIELDS = ("full_name", "is_excluded")


def _scrub_history_value(field: str, value: Any) -> Any:
    if field == "drivers" and isinstance(value, (dict, list, tuple)):
        if isinstance(value, dict):
            return {key: value.get(key) for key in _HISTORY_DRIVER_FIELDS if key in value}
        return [_scrub_history_value(field, item) for item in value]
    return mask_fields(value, field)


def policy_history(call: ToolCall, args: PolicyHistoryInput) -> ToolResult:
    result = PolicyQueryService(call.session).list_policy_history(
        args.policy_id, page=args.page, page_size=args.limit
    )
    if result is None:
        raise ResourceNotFoundError("Policy not found.")
    entries = []
    for entry in result.items:
        item = asdict(entry)
        item["changes"] = [
            {
                **change,
                "old_value": _scrub_history_value(change["field"], change["old_value"]),
                "new_value": _scrub_history_value(change["field"], change["new_value"]),
            }
            for change in item["changes"]
        ]
        item["authority"] = (
            "canonical_revision" if entry.entry_key.startswith("revision") else "legacy_history"
        )
        entries.append(item)
    has_more = args.page * args.limit < result.total_items
    return ToolResult(
        data={"total_entries": result.total_items, "entries": entries},
        evidence=[Evidence("policy_history", args.policy_id)],
        has_more=has_more,
        page=args.page,
        limitations=[
            "History records what changed and when. It does not establish why.",
            "legacy_history entries predate revision tracking and may be incomplete.",
        ],
    )


class PolicyCompareInput(ToolInput):
    policy_id: int = Field(gt=0, description="The newer policy (for example the renewal).")
    other_policy_id: int | None = Field(
        default=None,
        gt=0,
        description="Policy to compare with. Omit to use the recorded prior term "
        "(renewal, rewrite or replaced policy); refused when policy_id has itself been "
        "renewed, since the renewal is then the newer policy.",
    )


_LIMIT_FIELDS = (
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
    "deductible",
    "descriptor",
)


def _coverage_key(item) -> str:
    return f"{(item.name or '').strip().lower()}|{item.vehicle_vin or ''}"


def policy_compare(call: ToolCall, args: PolicyCompareInput) -> ToolResult:
    """Deterministic difference between two policies; the model only explains it."""

    queries = PolicyQueryService(call.session)
    new = queries.get_policy_detail_dto(args.policy_id)
    if new is None:
        raise ResourceNotFoundError("Policy not found.")
    other_id = args.other_policy_id
    if other_id is None:
        prior_id, successor_id = queries.renewal_links([new.id])[new.id]
        if successor_id is not None:
            # Asked about an expiring term: its renewal is the comparison people mean.
            own_prior = (
                f" To compare it with its own prior term, pass other_policy_id={prior_id}."
                if prior_id is not None
                else ""
            )
            raise ApplicationValidationError(
                f"Policy {new.id} was renewed or replaced by policy {successor_id}. To see "
                f"what changed at that renewal, compare policy_id={successor_id}.{own_prior}",
                error_code="policy.has_successor",
            )
        other_id = prior_id
    if other_id is None:
        raise ApplicationValidationError(
            "No prior term is recorded for this policy. For changes recorded on this "
            "policy use policy_history; to compare with another policy, pass "
            "other_policy_id.",
            error_code="policy.no_prior_term",
        )
    old = queries.get_policy_detail_dto(other_id)
    if old is None:
        raise ResourceNotFoundError("Policy not found.")
    summary_changes = [
        {"field": field, "before": getattr(old, field), "after": getattr(new, field)}
        for field in (
            "policy_number",
            "carrier_name",
            "policy_type",
            "status",
            "effective_date",
            "expiration_date",
            "premium",
            "insured_name",
            "address",
        )
        if getattr(old, field) != getattr(new, field)
    ]
    old_cov = {_coverage_key(item): item for item in old.coverages}
    new_cov = {_coverage_key(item): item for item in new.coverages}
    coverage_changes = []
    for key in sorted(set(old_cov) | set(new_cov)):
        before, after = old_cov.get(key), new_cov.get(key)
        current = after or before
        label = (current.name or "Coverage") + (
            f" (VIN {mask_vin(current.vehicle_vin)})" if current.vehicle_vin else ""
        )
        if before is None or after is None:
            coverage_changes.append(
                {"coverage": label, "change": "added" if before is None else "removed"}
            )
            continue
        diffs = {
            field: {"before": getattr(before, field), "after": getattr(after, field)}
            for field in _LIMIT_FIELDS
            if getattr(before, field) != getattr(after, field)
        }
        if diffs:
            coverage_changes.append({"coverage": label, "change": "changed", "fields": diffs})

    def vehicles(detail) -> dict[str, str]:
        """Vehicles keyed by full VIN (compared exactly), labelled with a masked one."""

        result = {}
        for v in detail.vehicles:
            name = " ".join(str(part) for part in (v.year, v.make, v.model) if part)
            if v.vin:
                result[v.vin] = f"{name or 'Vehicle'} (VIN {mask_vin(v.vin)})"
            else:
                result[f"{v.year} {v.make} {v.model}"] = name or "Vehicle"
        return result

    def driver_set(detail):
        return {d.full_name for d in detail.drivers}

    new_vehicles, old_vehicles = vehicles(new), vehicles(old)
    data = {
        "newer_policy_id": new.id,
        "older_policy_id": old.id,
        "summary_changes": summary_changes,
        "coverage_changes": coverage_changes,
        "vehicles_added": sorted(
            label for key, label in new_vehicles.items() if key not in old_vehicles
        ),
        "vehicles_removed": sorted(
            label for key, label in old_vehicles.items() if key not in new_vehicles
        ),
        "drivers_added": sorted(driver_set(new) - driver_set(old)),
        "drivers_removed": sorted(driver_set(old) - driver_set(new)),
    }
    return ToolResult(
        data=data,
        evidence=[Evidence("policy", new.id), Evidence("policy", old.id)],
        limitations=[
            "Coverages are matched by name and vehicle; a renamed coverage shows as removed "
            "and added.",
            "Values are compared exactly as recorded; the reason for a change is not recorded.",
        ],
    )


INSTRUCTIONS = """\
Policies: history entries are canonical_revision or legacy_history; say which one
an answer relies on."""

FEATURE = FeatureSpec(
    name="policy_read",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="policy_search",
            label="Searched policies",
            description=f"Find policies. Matches {SEARCH_FIELDS}; to filter or count by "
            "type, carrier, state, agent or dates use policy_list or policy_counts. Returns "
            "candidates with total_matches. Search with the full VIN, email or phone the "
            "person typed, or a VIN's last characters.",
            input_model=PolicySearchInput,
            handler=policy_search,
        ),
        ToolSpec(
            name="policy_get",
            label="Read policy",
            description="Read the CURRENT recorded policy, by section, with its recorded "
            "prior and renewal policy ids. VINs show their last 6 characters; contact "
            "emails and phone are masked and name their source.",
            input_model=PolicyGetInput,
            handler=policy_get,
            result_byte_limit=24_576,
        ),
        ToolSpec(
            name="policy_compare",
            label="Compared policies",
            description="Compare a policy with its prior term (renewal) or another policy: "
            "summary fields, coverage limits, vehicles and drivers added or removed.",
            input_model=PolicyCompareInput,
            handler=policy_compare,
            result_byte_limit=24_576,
        ),
        ToolSpec(
            name="policy_history",
            label="Read policy history",
            description="Read recorded changes to a policy with before/after values, "
            "source and time. Does not explain why a change happened.",
            input_model=PolicyHistoryInput,
            handler=policy_history,
            result_byte_limit=24_576,
        ),
    ),
)
