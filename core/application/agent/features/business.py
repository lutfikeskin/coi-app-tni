"""Book-of-business overview, expiring policies and filtered policy lists.

Every figure comes from the same queries the Dashboard and Database pages use,
so the assistant and the pages agree.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Literal

from pydantic import Field
from sqlalchemy import func

from core.application.agent.contracts import (
    Evidence,
    FeatureSpec,
    ToolCall,
    ToolInput,
    ToolResult,
    ToolSpec,
)
from core.application.agent.features.policy import policy_row
from core.application.dto.policies import PolicySearchQuery
from core.application.policy_query import PolicyQueryService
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
    "updated_desc",
    "policy_number_asc",
    "insured_name_asc",
    "expiration_asc",
    "expiration_desc",
    "carrier_asc",
]


class OverviewInput(ToolInput):
    pass


class ExpiringInput(ToolInput):
    days: int = Field(default=30, ge=1, le=180, description="Window from today, inclusive.")
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=20, ge=1, le=40)


class PolicyListInput(ToolInput):
    query: str = Field(default="", max_length=200, description="Optional search text.")
    status: PolicyFilter | None = Field(
        default=None,
        description="Lifecycle status, or 'expiring' (active, ends within 60 days) or "
        "'inactive' (anything not active or future).",
    )
    sort: PolicySort = "updated_desc"
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=20, ge=1, le=40)


def business_overview(call: ToolCall, args: OverviewInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    total, vehicles, premium_total, active, needs_assignment = queries.get_dashboard_metrics()
    segments = queries.count_policy_segments("")
    types = (
        call.session.query(Policy.policy_type, func.count(Policy.id))
        .group_by(Policy.policy_type)
        .all()
    )
    carriers = list(queries.get_carrier_distribution().items())
    recent = queries.get_recent_policies(5)
    data = {
        "as_of": date.today(),
        "policies": {
            "total": total,
            "active": active,
            "expiring_within_30_days": queries.count_expiring_policies(30),
            "by_segment": asdict(segments),
            "needing_customer_assignment": needs_assignment,
        },
        "customers_with_policies": queries.count_customers(None, orphan_filter="active"),
        "vehicles": vehicles,
        "premium_total_estimate": round(premium_total, 2),
        "policy_types": {
            (name or "not recorded"): int(count)
            for name, count in sorted(types, key=lambda item: -item[1])
        },
        "top_carriers": [{"carrier": name, "policies": count} for name, count in carriers[:10]],
        "carriers_total": len(carriers),
        "expirations_next_6_months": queries.get_expiration_timeline(months=6),
        "recently_updated": [policy_row(policy) for policy in recent],
    }
    return ToolResult(
        data=data,
        evidence=[Evidence("policy", policy.id) for policy in recent],
        limitations=[
            "premium_total_estimate adds the recorded premium text of every policy and is "
            "approximate; it ignores currency and status.",
            "Expiring counts use today's server date and include active policies only.",
        ],
    )


def policies_expiring(call: ToolCall, args: ExpiringInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    base = queries._expiring_policies_query(args.days)
    total = base.count()
    rows = (
        base.order_by(Policy.expiration_date.asc(), Policy.id.asc())
        .offset((args.page - 1) * args.limit)
        .limit(args.limit)
        .all()
    )
    today = date.today()
    items = []
    for policy in rows:
        item = policy_row(policy)
        item["days_until_expiration"] = (policy.expiration_date - today).days
        item["responsible_agent"] = policy.bitrix_responsible_agent_name
        item["customer_name"] = policy.customer.full_name if policy.customer else None
        items.append(item)
    return ToolResult(
        data={"window_days": args.days, "as_of": today, "total": total, "policies": items},
        evidence=[Evidence("policy", policy.id) for policy in rows],
        has_more=args.page * args.limit < total,
        page=args.page,
        limitations=["Active policies whose expiration date is from today through the window."],
    )


def policy_list(call: ToolCall, args: PolicyListInput) -> ToolResult:
    result = PolicyQueryService(call.session).list_policy_summaries(
        PolicySearchQuery(
            query=args.query,
            status=args.status or "",
            sort=args.sort,
            page=args.page,
            page_size=args.limit,
        )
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
            "customer": item.servicing_name,
            "premium_as_recorded": item.premium,
            "responsible_agent": item.responsible_agent or None,
        }
        for item in result.items
    ]
    return ToolResult(
        data={"total": result.total_items, "policies": items},
        evidence=[Evidence("policy", item.id) for item in result.items],
        has_more=args.page * args.limit < result.total_items,
        page=args.page,
    )


INSTRUCTIONS = """\
Business: business_overview answers portfolio questions (counts, carriers, policy types,
upcoming expirations). policies_expiring lists active policies ending within N days.
policy_list filters and sorts the policy list like the Database page. Quote totals from
the tools; do not add up pages yourself unless every page was retrieved."""

FEATURE = FeatureSpec(
    name="business_read",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="business_overview",
            label="Checked the book of business",
            description="Portfolio totals: policies by status, carriers, policy types, "
            "vehicles, upcoming expirations and recent updates.",
            input_model=OverviewInput,
            handler=business_overview,
        ),
        ToolSpec(
            name="policies_expiring",
            label="Listed expiring policies",
            description="Active policies expiring from today through the next N days, "
            "soonest first.",
            input_model=ExpiringInput,
            handler=policies_expiring,
            result_byte_limit=24_576,
        ),
        ToolSpec(
            name="policy_list",
            label="Listed policies",
            description="List policies with optional search text, status filter and sort.",
            input_model=PolicyListInput,
            handler=policy_list,
            result_byte_limit=24_576,
        ),
    ),
)
