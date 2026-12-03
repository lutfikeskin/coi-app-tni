"""Book-of-business overview, policy counts, expiring policies and filtered policy lists."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from core import business_time
from core.application import errors as err
from core.application.agent import contracts as c
from core.application.agent import sizing
from core.application.agent.features.policy import clean_search_text, policy_row
from core.application.dto import policies as dto
from core.application.policy_query import PolicyQueryService
from core.constants import POLICY_TYPES
from core.database import Policy

_SORTS = "relevance,updated_desc,policy_number_asc,insured_name_asc,expiration_asc,expiration_desc,effective_asc,effective_desc,created_asc,created_desc,premium_asc,premium_desc,carrier_asc"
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
PolicySort = Literal[tuple(_SORTS.split(","))]
PolicyType = Literal[tuple(POLICY_TYPES)]
CountGroup = Literal[dto.POLICY_COUNT_GROUPS]

_TEXT_FILTERS = ("carrier", "responsible_agent", "sales_manager")
_DATE_RANGES = tuple(
    (f"{k}_from", f"{k}_to") for k in ("effective", "expiration", "created", "canceled")
)
_CHANGED_STATUSES = frozenset(
    {"canceled", "lapsed", "non_renewed", "replaced", "rescinded", "inactive"}
)
_LIST_ATTRS = "policy_number,insured_name,carrier_name,policy_type,status,effective_date,expiration_date,customer_id"
_GROUP_LIMIT, _EXPIRING_RESULT_LIMIT = 50, 24_576


def _df(desc: str = "") -> Any:
    return Field(None, description=f"YYYY-MM-DD, inclusive. {desc}".strip())


class OverviewInput(c.ToolInput):
    pass


class ExpiringInput(c.ToolInput):
    days: int = Field(30, ge=1, le=365, description="Window from today, inclusive.")
    exclude_renewed: bool = Field(
        False,
        description="Leave out policies whose renewal is already recorded in the application.",
    )
    page: int = Field(1, ge=1, le=50)
    limit: int = Field(20, ge=1, le=40)


class PolicyFilterInput(c.ToolInput):
    """Filters shared by policy_list and policy_counts; omitted ones do not filter."""

    query: str = Field(
        "",
        max_length=200,
        description="Optional search text, matched on the fields policy_search lists. "
        "It never matches policy type: use policy_type.",
    )
    status: PolicyFilter | None = Field(
        None,
        description=f"Lifecycle status, or 'expiring' (active, ends within {dto.EXPIRING_SEGMENT_DAYS} days) "
        "or 'inactive' (anything not active or future).",
    )
    carrier: str | None = Field(None, max_length=120, description="Part of carrier name.")
    policy_type: PolicyType | None = Field(
        None, description="Recorded policy type. 'unknown' also matches policies with no type."
    )
    state: str | None = Field(
        None,
        description="Two-letter state of the insured's address (the policy's recorded "
        "state when the address has none).",
    )
    responsible_agent: str | None = Field(
        None, max_length=120, description="Part of the responsible agent's name."
    )
    sales_manager: str | None = Field(
        None, max_length=120, description="Part of the sales manager's name."
    )
    customer_id: int | None = Field(None, gt=0)
    effective_from: str | None = _df()
    effective_to: str | None = _df()
    expiration_from: str | None = _df()
    expiration_to: str | None = _df()
    created_from: str | None = _df(
        "Day the record was added to this application (US Eastern), not the sale date."
    )
    created_to: str | None = _df()
    canceled_from: str | None = _df(
        "Effective date of a cancellation recorded in this application; canceled policies only."
    )
    canceled_to: str | None = _df()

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
        "relevance",
        description="'relevance': best match for the query, else most recently updated. "
        "'updated_desc': most recently updated, even with a query. Premium sorts list "
        "policies without a stored USD amount last.",
    )
    page: int = Field(1, ge=1, le=50)
    limit: int = Field(20, ge=1, le=40)


class PolicyCountsInput(PolicyFilterInput):
    group_by: CountGroup | None = Field(
        None, description="Also count per value of this field. Omit for totals only."
    )


def _search_query(
    call: c.ToolCall, args: PolicyFilterInput, *, sort="relevance", page=1, page_size=25
) -> dto.PolicySearchQuery:
    tid = call.context.tenant_id if (args.canceled_from or args.canceled_to) else None
    if (args.canceled_from or args.canceled_to) and (tid is None or int(tid) < 1):
        msg = "Cancellation dates are not available here."
        raise err.ApplicationValidationError(
            msg, error_code="policy.cancellation_dates_unavailable"
        )
    tkw = {k: getattr(args, k) or "" for k in ("policy_type", "state", *_TEXT_FILTERS)}
    dkw = {
        k: date.fromisoformat(v) if (v := getattr(args, k)) else None
        for p in _DATE_RANGES
        for k in p
    }
    tid_i = int(tid) if tid else None
    flts = dto.PolicyFilters(**tkw, **dkw, customer_id=args.customer_id, tenant_id=tid_i)
    return dto.PolicySearchQuery(args.query, args.status or "", sort, page, page_size, flts)


def _filter_limitations(args: PolicyFilterInput, *, grouped_by_status: bool = False) -> list[str]:
    notes = []
    if args.policy_type:
        notes.append(
            "policy_type matches the recorded type only: cover written on another type of policy (for example cargo on a commercial_auto policy) is not included."
        )
    if args.created_from or args.created_to:
        notes.append(
            "created_from/created_to are the days records were added to this application, not when policies were sold; use effective_from/effective_to for policies that started in a period."
        )
    if args.canceled_from or args.canceled_to:
        notes.append(
            "canceled_from/canceled_to match cancellations recorded in this application. A policy whose status is canceled without a recorded cancellation (for example an import) has no cancellation date and is not included."
        )
    elif args.status in _CHANGED_STATUSES or grouped_by_status:
        notes.append(
            "Only cancellations recorded in this application are dated (canceled_from/canceled_to); other status changes have no recorded date."
        )
    return notes


def business_overview(call: c.ToolCall, args: OverviewInput) -> c.ToolResult:
    qs = PolicyQueryService(call.session)
    seg, active = qs.count_policy_segments(""), dto.PolicySearchQuery(status="active")
    by_t = qs.count_policies_grouped(active, "policy_type")
    by_c = qs.count_policies_grouped(active, "carrier")
    distinct_vins, without_vin = qs.count_active_vehicles()
    recent = qs.get_recent_policies(5)
    exp_key = f"active_expiring_within_{dto.EXPIRING_SEGMENT_DAYS}_days"
    pol_b = {
        "total_all_statuses": seg.all,
        **sizing.pick(seg, "active,future,inactive,canceled"),
        "active_expiring_within_30_days": qs.count_expiring_policies(30),
        exp_key: seg.expiring,
        "active_needing_customer_assignment": qs.count_needs_customer_assignment(),
    }
    cust_b = {
        "with_an_active_policy": qs.count_customers_with_active_policies(),
        "with_any_policy": qs.count_customers(None, orphan_filter="active"),
    }
    top_c = [
        {"carrier": g.value or "not recorded", "policies": g.policies} for g in by_c.groups[:10]
    ]
    prem = {
        "usd_sum": by_t.premium_usd_sum,
        "policies_with_usd_amount": by_t.policies_with_usd_premium,
    }
    data = {
        "as_of": business_time.today(),
        "policies": pol_b,
        "customers": cust_b,
        "active_vehicles": {"distinct_vins": distinct_vins, "without_vin": without_vin},
        "active_premium": prem,
        "active_policy_types": {(g.value or "not recorded"): g.policies for g in by_t.groups},
        "active_top_carriers": top_c,
        "active_carriers_total": len(by_c.groups),
        "active_expirations_by_month": qs.get_expiration_timeline(months=6, active_only=True),
        "recently_updated": [policy_row(p) for p in recent],
    }
    no_amt = seg.active - by_t.policies_with_usd_premium
    lims = [
        "Fields named active_* count active policies only; total_all_statuses counts every policy. Use policy_counts for other statuses or filters.",
        f"active_premium.usd_sum adds the stored USD premium amount of active policies; {no_amt} active policies have no usable amount and are left out. It differs from the Dashboard's premium total, which adds the premium text of every policy.",
        "Dates use today's US Eastern date.",
    ]
    return c.ToolResult(data, [c.Evidence("policy", p.id) for p in recent], limitations=lims)


def policies_expiring(call: c.ToolCall, args: ExpiringInput) -> c.ToolResult:
    qs = PolicyQueryService(call.session)
    base = qs._expiring_policies_query(args.days)
    renewed_total = base.filter(qs._has_successor_clause()).count()
    if args.exclude_renewed:
        base = base.filter(~qs._has_successor_clause())
    total = base.count()
    ordered = base.order_by(Policy.expiration_date.asc(), Policy.id.asc())
    rows = ordered.offset((args.page - 1) * args.limit).limit(args.limit).all()
    links, today = qs.renewal_links(p.id for p in rows), business_time.today()
    items = [
        {
            **policy_row(p),
            "days_until_expiration": (p.expiration_date - today).days,
            "responsible_agent": p.bitrix_responsible_agent_name,
            "customer_name": p.customer.full_name if p.customer else None,
            "renewal_recorded": links[p.id][1] is not None,
            "renewed_by_policy_id": links[p.id][1],
            "prior_policy_id": links[p.id][0],
        }
        for p in rows
    ]
    lims = [
        "Active policies whose expiration date is from today through the window.",
        "renewal_recorded is true only when the renewal was linked in this application; a renewal may still be in progress in Bitrix or with the carrier. Compare a renewal with policy_compare on renewed_by_policy_id.",
    ]
    bd = {
        "window_days": args.days,
        "as_of": today,
        "total": total,
        "renewal_recorded_total": renewed_total,
    }
    h = "narrow the window (days or exclude_renewed=true) or use a lower limit{cap} to read the rest without skipping."

    def ev_fn(kept):
        return [c.Evidence("policy", i["policy_id"]) for i in kept]

    more, wh = args.page * args.limit < total, ("policies on this page", h)
    return sizing.fit_paged_result(
        items, "policies", bd, lims, _EXPIRING_RESULT_LIMIT, ev_fn, more, wh, args.page
    )


def policy_list(call: c.ToolCall, args: PolicyListInput) -> c.ToolResult:
    q = _search_query(call, args, sort=args.sort, page=args.page, page_size=args.limit)
    res = PolicyQueryService(call.session).list_policy_summaries(q)
    items = [
        {
            "policy_id": i.id,
            **sizing.pick(i, _LIST_ATTRS),
            "customer": i.servicing_name,
            "premium_as_recorded": i.premium,
            "responsible_agent": i.responsible_agent or None,
            **({"matched_on": list(i.matched_on)} if args.query else {}),
        }
        for i in res.items
    ]
    ev = [c.Evidence("policy", i.id) for i in res.items]
    data, more = (
        {"total": res.total_items, "policies": items},
        args.page * args.limit < res.total_items,
    )
    return c.ToolResult(
        data, ev, has_more=more, page=args.page, limitations=_filter_limitations(args)
    )


def policy_counts(call: c.ToolCall, args: PolicyCountsInput) -> c.ToolResult:
    q = _search_query(call, args)
    counts = PolicyQueryService(call.session).count_policies_grouped(q, args.group_by)
    dumped = args.model_dump(include=set(PolicyFilterInput.model_fields))
    applied = {k: v for k, v in dumped.items() if v not in (None, "")}
    p_nums = sizing.pick(counts, "total,premium_usd_sum,policies_with_usd_premium")
    data: dict = {"as_of": business_time.today(), "filters_applied": applied, **p_nums}
    lims = [
        "premium_usd_sum adds the stored USD premium amount; policies without a usable amount (older records, other currencies) are left out, so compare policies_with_usd_premium with the policy count.",
        *_filter_limitations(args, grouped_by_status=args.group_by == "status"),
    ]
    if args.group_by:
        gk = "policies,premium_usd_sum,policies_with_usd_premium"
        groups = [
            {"value": g.value or "not recorded", **sizing.pick(g, gk)}
            for g in counts.groups[:_GROUP_LIMIT]
        ]
        data.update(group_by=args.group_by, groups_total=len(counts.groups), groups=groups)
        if len(counts.groups) > _GROUP_LIMIT:
            order = "earliest" if args.group_by.endswith("_month") else "largest"
            lims.append(
                f"Only the {_GROUP_LIMIT} {order} groups are listed; groups_total counts all."
            )
        if args.group_by in _TEXT_FILTERS:
            lims.append(
                "Groups use the names exactly as recorded; spelling variants are separate groups."
            )
    return c.ToolResult(data, limitations=lims)


INSTRUCTIONS = """\
Business: quote totals from the tools; do not add up pages yourself unless every
page was retrieved. For "how many" or "how much" questions use policy_counts."""
_DO = (
    "Portfolio snapshot: policies by status, and for active policies the types, carriers, "
    "vehicles, premium, upcoming expirations; recent updates."
)
_DC = (
    "Count policies and sum their USD premium, optionally grouped by status, carrier, "
    "policy type, state, agent, sales manager or month. Takes the same filters as policy_list."
)
_DE = (
    "Active policies expiring from today through the next N days (up to 365), soonest first, "
    "each with any recorded renewal."
)
_DL = (
    "List policies filtered by search text, status, carrier, policy type, state, agent, "
    "sales manager, customer or date ranges, with a sort."
)
_TOOLS = (
    (
        "business_overview",
        "Checked the book of business",
        _DO,
        OverviewInput,
        business_overview,
        16_384,
    ),
    (
        "policy_counts",
        "Counted policies",
        _DC,
        PolicyCountsInput,
        policy_counts,
        _EXPIRING_RESULT_LIMIT,
    ),
    (
        "policies_expiring",
        "Listed expiring policies",
        _DE,
        ExpiringInput,
        policies_expiring,
        _EXPIRING_RESULT_LIMIT,
    ),
    ("policy_list", "Listed policies", _DL, PolicyListInput, policy_list, _EXPIRING_RESULT_LIMIT),
)
FEATURE = c.FeatureSpec(
    "business_read",
    tuple(
        sizing.tool(name, label, desc, model, handler, result_byte_limit=limit)
        for name, label, desc, model, handler, limit in _TOOLS
    ),
    INSTRUCTIONS,
)
