"""Book-of-business overview, policy counts, expiring policies and filtered policy lists.

Every figure comes from the same queries the Dashboard and Database pages use,
so the assistant and the pages agree. The overview's breakdowns count active
policies only; ``policy_counts`` counts any filtered set.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, field_validator, model_validator

from core import business_time
from core.application.agent.contracts import (
    Evidence,
    FeatureSpec,
    ToolCall,
    ToolInput,
    ToolResult,
    ToolSpec,
)
from core.application.agent.features.policy import clean_search_text, policy_row
from core.application.dto.policies import (
    EXPIRING_SEGMENT_DAYS,
    POLICY_COUNT_GROUPS,
    PolicyFilters,
    PolicySearchQuery,
)
from core.application.errors import ApplicationValidationError
from core.application.policy_query import PolicyQueryService
from core.constants import POLICY_TYPES
from core.database import Policy

PolicyFilter = Literal[
    "active",
    "expired",
    "future",
    "canceled",
    "lapsed",
    "non_renewed",
    "replaced",
    "rescinded",
    "expiring",
    "inactive",
]
PolicySort = Literal[
    "relevance",
    "updated_desc",
    "policy_number_asc",
    "insured_name_asc",
    "expiration_asc",
    "expiration_desc",
    "effective_asc",
    "effective_desc",
    "created_asc",
    "created_desc",
    "premium_asc",
    "premium_desc",
    "carrier_asc",
]
PolicyType = Literal[tuple(POLICY_TYPES)]
CountGroup = Literal[POLICY_COUNT_GROUPS]

_TEXT_FILTERS = ("carrier", "responsible_agent", "sales_manager")
_DATE_RANGES = (
    ("effective_from", "effective_to"),
    ("expiration_from", "expiration_to"),
    ("created_from", "created_to"),
    ("canceled_from", "canceled_to"),
)
# Statuses a policy moves into; only cancellations recorded in the app are dated.
_CHANGED_STATUSES = frozenset(
    {"canceled", "lapsed", "non_renewed", "replaced", "rescinded", "inactive"}
)
_GROUP_LIMIT = 50


def _date_field(description: str):
    return Field(default=None, description=f"YYYY-MM-DD, inclusive. {description}".strip())


class OverviewInput(ToolInput):
    pass


class ExpiringInput(ToolInput):
    days: int = Field(default=30, ge=1, le=365, description="Window from today, inclusive.")
    exclude_renewed: bool = Field(
        default=False,
        description="Leave out policies whose renewal is already recorded in the application.",
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=20, ge=1, le=40)


class PolicyFilterInput(ToolInput):
    """Filters shared by policy_list and policy_counts; omitted ones do not filter."""

    query: str = Field(
        default="",
        max_length=200,
        description="Optional search text, matched on the fields policy_search lists. "
        "It never matches policy type: use policy_type.",
    )
    status: PolicyFilter | None = Field(
        default=None,
        description="Lifecycle status, or 'expiring' (active, ends within "
        f"{EXPIRING_SEGMENT_DAYS} days) or 'inactive' (anything not active or future).",
    )
    carrier: str | None = Field(default=None, max_length=120, description="Part of carrier name.")
    policy_type: PolicyType | None = Field(
        default=None,
        description="Recorded policy type. 'unknown' also matches policies with no type.",
    )
    state: str | None = Field(
        default=None,
        description="Two-letter state of the insured's address (the policy's recorded "
        "state when the address has none).",
    )
    responsible_agent: str | None = Field(
        default=None, max_length=120, description="Part of the responsible agent's name."
    )
    sales_manager: str | None = Field(
        default=None, max_length=120, description="Part of the sales manager's name."
    )
    customer_id: int | None = Field(default=None, gt=0)
    effective_from: str | None = _date_field("")
    effective_to: str | None = _date_field("")
    expiration_from: str | None = _date_field("")
    expiration_to: str | None = _date_field("")
    created_from: str | None = _date_field(
        "Day the record was added to this application (US Eastern), not the sale date."
    )
    created_to: str | None = _date_field("")
    canceled_from: str | None = _date_field(
        "Effective date of a cancellation recorded in this application; canceled policies only."
    )
    canceled_to: str | None = _date_field("")

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        return clean_search_text(value)

    @field_validator(*_TEXT_FILTERS)
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return " ".join(value.split()) or None

    @field_validator("state")
    @classmethod
    def _state_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        code = value.strip().upper()
        if len(code) != 2 or not code.isalpha():
            raise ValueError("state must be a two-letter code")
        return code

    @field_validator(*(name for pair in _DATE_RANGES for name in pair))
    @classmethod
    def _iso_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def _ordered_ranges(self) -> PolicyFilterInput:
        for start, end in _DATE_RANGES:
            low, high = getattr(self, start), getattr(self, end)
            if low and high and low > high:
                raise ValueError(f"{start} must not be after {end}")
        return self


class PolicyListInput(PolicyFilterInput):
    sort: PolicySort = Field(
        default="relevance",
        description="'relevance': best match for the query, else most recently updated. "
        "'updated_desc': most recently updated, even with a query. Premium sorts list "
        "policies without a stored USD amount last.",
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=20, ge=1, le=40)


class PolicyCountsInput(PolicyFilterInput):
    group_by: CountGroup | None = Field(
        default=None,
        description="Also count per value of this field. Omit for totals only.",
    )


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _search_query(
    call: ToolCall, args: PolicyFilterInput, *, sort: str = "relevance", page=1, page_size=25
) -> PolicySearchQuery:
    tenant_id = None
    if args.canceled_from or args.canceled_to:
        tenant_id = call.context.tenant_id
        if tenant_id is None or int(tenant_id) < 1:
            raise ApplicationValidationError(
                "Cancellation dates are not available here.",
                error_code="policy.cancellation_dates_unavailable",
            )
    return PolicySearchQuery(
        query=args.query,
        status=args.status or "",
        sort=sort,
        page=page,
        page_size=page_size,
        filters=PolicyFilters(
            carrier=args.carrier or "",
            policy_type=args.policy_type or "",
            state=args.state or "",
            responsible_agent=args.responsible_agent or "",
            sales_manager=args.sales_manager or "",
            customer_id=args.customer_id,
            effective_from=_day(args.effective_from),
            effective_to=_day(args.effective_to),
            expiration_from=_day(args.expiration_from),
            expiration_to=_day(args.expiration_to),
            created_from=_day(args.created_from),
            created_to=_day(args.created_to),
            canceled_from=_day(args.canceled_from),
            canceled_to=_day(args.canceled_to),
            tenant_id=int(tenant_id) if tenant_id is not None else None,
        ),
    )


def _filters_applied(args: PolicyFilterInput) -> dict:
    return {
        name: value
        for name, value in args.model_dump(include=set(PolicyFilterInput.model_fields)).items()
        if value not in (None, "")
    }


def _filter_limitations(args: PolicyFilterInput, *, grouped_by_status: bool = False) -> list[str]:
    notes = []
    if args.policy_type:
        notes.append(
            "policy_type matches the recorded type only: cover written on another type of "
            "policy (for example cargo on a commercial_auto policy) is not included."
        )
    if args.created_from or args.created_to:
        notes.append(
            "created_from/created_to are the days records were added to this application, "
            "not when policies were sold; use effective_from/effective_to for policies that "
            "started in a period."
        )
    if args.canceled_from or args.canceled_to:
        notes.append(
            "canceled_from/canceled_to match cancellations recorded in this application. A "
            "policy whose status is canceled without a recorded cancellation (for example "
            "an import) has no cancellation date and is not included."
        )
    elif args.status in _CHANGED_STATUSES or grouped_by_status:
        notes.append(
            "Only cancellations recorded in this application are dated "
            "(canceled_from/canceled_to); other status changes have no recorded date."
        )
    return notes


def business_overview(call: ToolCall, args: OverviewInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    segments = queries.count_policy_segments("")
    active_only = PolicySearchQuery(status="active")
    by_type = queries.count_policies_grouped(active_only, "policy_type")
    by_carrier = queries.count_policies_grouped(active_only, "carrier")
    distinct_vins, without_vin = queries.count_active_vehicles()
    recent = queries.get_recent_policies(5)
    data = {
        "as_of": business_time.today(),
        "policies": {
            "total_all_statuses": segments.all,
            "active": segments.active,
            "future": segments.future,
            "inactive": segments.inactive,
            "canceled": segments.canceled,
            "active_expiring_within_30_days": queries.count_expiring_policies(30),
            f"active_expiring_within_{EXPIRING_SEGMENT_DAYS}_days": segments.expiring,
            "active_needing_customer_assignment": queries.count_needs_customer_assignment(),
        },
        "customers": {
            "with_an_active_policy": queries.count_customers_with_active_policies(),
            "with_any_policy": queries.count_customers(None, orphan_filter="active"),
        },
        "active_vehicles": {"distinct_vins": distinct_vins, "without_vin": without_vin},
        "active_premium": {
            "usd_sum": by_type.premium_usd_sum,
            "policies_with_usd_amount": by_type.policies_with_usd_premium,
        },
        "active_policy_types": {
            (group.value or "not recorded"): group.policies for group in by_type.groups
        },
        "active_top_carriers": [
            {"carrier": group.value or "not recorded", "policies": group.policies}
            for group in by_carrier.groups[:10]
        ],
        "active_carriers_total": len(by_carrier.groups),
        "active_expirations_by_month": queries.get_expiration_timeline(months=6, active_only=True),
        "recently_updated": [policy_row(policy) for policy in recent],
    }
    return ToolResult(
        data=data,
        evidence=[Evidence("policy", policy.id) for policy in recent],
        limitations=[
            "Fields named active_* count active policies only; total_all_statuses counts "
            "every policy. Use policy_counts for other statuses or filters.",
            "active_premium.usd_sum adds the stored USD premium amount of active policies; "
            f"{segments.active - by_type.policies_with_usd_premium} active policies have no "
            "usable amount and are left out. It differs from the Dashboard's premium total, "
            "which adds the premium text of every policy.",
            "Dates use today's US Eastern date.",
        ],
    )


def policies_expiring(call: ToolCall, args: ExpiringInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    base = queries._expiring_policies_query(args.days)
    renewed_total = base.filter(queries._has_successor_clause()).count()
    if args.exclude_renewed:
        base = base.filter(~queries._has_successor_clause())
    total = base.count()
    rows = (
        base.order_by(Policy.expiration_date.asc(), Policy.id.asc())
        .offset((args.page - 1) * args.limit)
        .limit(args.limit)
        .all()
    )
    links = queries.renewal_links(policy.id for policy in rows)
    today = business_time.today()
    items = []
    for policy in rows:
        prior_id, successor_id = links[policy.id]
        item = policy_row(policy)
        item["days_until_expiration"] = (policy.expiration_date - today).days
        item["responsible_agent"] = policy.bitrix_responsible_agent_name
        item["customer_name"] = policy.customer.full_name if policy.customer else None
        item["renewal_recorded"] = successor_id is not None
        item["renewed_by_policy_id"] = successor_id
        item["prior_policy_id"] = prior_id
        items.append(item)
    return ToolResult(
        data={
            "window_days": args.days,
            "as_of": today,
            "total": total,
            "renewal_recorded_total": renewed_total,
            "policies": items,
        },
        evidence=[Evidence("policy", policy.id) for policy in rows],
        has_more=args.page * args.limit < total,
        page=args.page,
        limitations=[
            "Active policies whose expiration date is from today through the window.",
            "renewal_recorded is true only when the renewal was linked in this application; "
            "a renewal may still be in progress in Bitrix or with the carrier. Compare a "
            "renewal with policy_compare on renewed_by_policy_id.",
        ],
    )


def policy_list(call: ToolCall, args: PolicyListInput) -> ToolResult:
    result = PolicyQueryService(call.session).list_policy_summaries(
        _search_query(call, args, sort=args.sort, page=args.page, page_size=args.limit)
    )
    items = [
        {
            "policy_id": item.id,
            "policy_number": item.policy_number,
            "insured_name": item.insured_name,
            "carrier_name": item.carrier_name,
            "policy_type": item.policy_type,
            "status": item.status,
            "effective_date": item.effective_date,
            "expiration_date": item.expiration_date,
            "customer_id": item.customer_id,
            "customer": item.servicing_name,
            "premium_as_recorded": item.premium,
            "responsible_agent": item.responsible_agent or None,
            **({"matched_on": list(item.matched_on)} if args.query else {}),
        }
        for item in result.items
    ]
    return ToolResult(
        data={"total": result.total_items, "policies": items},
        evidence=[Evidence("policy", item.id) for item in result.items],
        has_more=args.page * args.limit < result.total_items,
        page=args.page,
        limitations=_filter_limitations(args),
    )


def policy_counts(call: ToolCall, args: PolicyCountsInput) -> ToolResult:
    counts = PolicyQueryService(call.session).count_policies_grouped(
        _search_query(call, args), args.group_by
    )
    data: dict = {
        "as_of": business_time.today(),
        "filters_applied": _filters_applied(args),
        "total": counts.total,
        "premium_usd_sum": counts.premium_usd_sum,
        "policies_with_usd_premium": counts.policies_with_usd_premium,
    }
    limitations = [
        "premium_usd_sum adds the stored USD premium amount; policies without a usable "
        "amount (older records, other currencies) are left out, so compare "
        "policies_with_usd_premium with the policy count.",
        *_filter_limitations(args, grouped_by_status=args.group_by == "status"),
    ]
    if args.group_by:
        data["group_by"] = args.group_by
        data["groups_total"] = len(counts.groups)
        data["groups"] = [
            {
                "value": group.value or "not recorded",
                "policies": group.policies,
                "premium_usd_sum": group.premium_usd_sum,
                "policies_with_usd_premium": group.policies_with_usd_premium,
            }
            for group in counts.groups[:_GROUP_LIMIT]
        ]
        if len(counts.groups) > _GROUP_LIMIT:
            order = "earliest" if args.group_by.endswith("_month") else "largest"
            limitations.append(
                f"Only the {_GROUP_LIMIT} {order} groups are listed; groups_total counts all."
            )
        if args.group_by in ("carrier", "responsible_agent", "sales_manager"):
            limitations.append(
                "Groups use the names exactly as recorded; spelling variants are separate groups."
            )
    return ToolResult(data=data, limitations=limitations)


INSTRUCTIONS = """\
Business: quote totals from the tools; do not add up pages yourself unless every
page was retrieved. For "how many" or "how much" questions use policy_counts."""

FEATURE = FeatureSpec(
    name="business_read",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="business_overview",
            label="Checked the book of business",
            description="Portfolio snapshot: policies by status, and for active policies "
            "the types, carriers, vehicles, premium, upcoming expirations; recent updates.",
            input_model=OverviewInput,
            handler=business_overview,
        ),
        ToolSpec(
            name="policy_counts",
            label="Counted policies",
            description="Count policies and sum their USD premium, optionally grouped by "
            "status, carrier, policy type, state, agent, sales manager or month. Takes the "
            "same filters as policy_list.",
            input_model=PolicyCountsInput,
            handler=policy_counts,
            result_byte_limit=24_576,
        ),
        ToolSpec(
            name="policies_expiring",
            label="Listed expiring policies",
            description="Active policies expiring from today through the next N days "
            "(up to 365), soonest first, each with any recorded renewal.",
            input_model=ExpiringInput,
            handler=policies_expiring,
            result_byte_limit=24_576,
        ),
        ToolSpec(
            name="policy_list",
            label="Listed policies",
            description="List policies filtered by search text, status, carrier, policy "
            "type, state, agent, sales manager, customer or date ranges, with a sort.",
            input_model=PolicyListInput,
            handler=policy_list,
            result_byte_limit=24_576,
        ),
    ),
)
