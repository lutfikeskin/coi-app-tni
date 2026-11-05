"""Display models for the read-only portfolio dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote_plus

from core import business_time
from core.application.dto.common import PageResult
from core.application.dto.policies import DashboardPolicySummary, PolicySummary
from core.application.portfolio import PortfolioDashboardData


@dataclass(frozen=True)
class DashboardPolicyRow:
    id: int
    policy_number: str
    insured_name: str
    carrier: str
    expiration_label: str
    days_label: str
    detail_href: str
    coi_href: str


@dataclass(frozen=True)
class BreakdownBar:
    label: str
    count: int
    width_percent: float
    href: str


@dataclass(frozen=True)
class TimelineBar:
    label: str
    count: int
    height_percent: float


@dataclass(frozen=True)
class DashboardView:
    total_policies: str
    active_policies: str
    expiring_soon_count: str
    needs_customer_assignment_count: str
    has_needs_customer_assignment: bool
    total_vehicles: str
    total_premium: str
    refreshed_label: str
    expiring_soon: tuple[DashboardPolicyRow, ...]
    expiring_later: tuple[DashboardPolicyRow, ...]
    carrier_bars: tuple[BreakdownBar, ...]
    timeline_bars: tuple[TimelineBar, ...]
    recent_policies: tuple[DashboardPolicyRow, ...]
    lookup_query: str
    lookup_results: tuple[DashboardPolicyRow, ...]


def _row(item: DashboardPolicySummary | PolicySummary) -> DashboardPolicyRow:
    expiration = item.expiration_date
    days = getattr(item, "days_until_expiration", None)
    return DashboardPolicyRow(
        id=item.id,
        policy_number=item.policy_number or "No policy number",
        insured_name=item.insured_name,
        carrier=item.carrier_name or "Carrier not recorded",
        expiration_label=expiration.strftime("%b %d, %Y") if expiration else "No expiration date",
        days_label=(f"{days} days" if days is not None else "Date unavailable"),
        detail_href=f"/database/policies/{item.id}?back=/dashboard",
        coi_href=f"/coi/create?policy_id={item.id}",
    )


def present_dashboard(
    data: PortfolioDashboardData,
    *,
    lookup_query: str = "",
    lookup: PageResult[PolicySummary] | None = None,
) -> DashboardView:
    max_carrier = max(data.carrier_distribution.values(), default=0)
    carriers = tuple(
        BreakdownBar(
            label=label,
            count=count,
            width_percent=(count / max_carrier * 100 if max_carrier else 0),
            href=f"/database/policies?query={quote_plus(label)}",
        )
        for label, count in list(data.carrier_distribution.items())[:8]
    )
    max_month = max(data.expiration_timeline.values(), default=0)
    timeline = tuple(
        TimelineBar(
            label=label,
            count=count,
            height_percent=(count / max_month * 100 if max_month else 0),
        )
        for label, count in data.expiration_timeline.items()
    )
    return DashboardView(
        total_policies=f"{data.total_policies:,}",
        active_policies=f"{data.active_policies:,}",
        expiring_soon_count=f"{data.expiring_soon_count:,}",
        needs_customer_assignment_count=f"{data.needs_customer_assignment_count:,}",
        has_needs_customer_assignment=data.needs_customer_assignment_count > 0,
        total_vehicles=f"{data.total_vehicles:,}",
        total_premium=f"${data.total_premium:,.0f}",
        refreshed_label=business_time.format_datetime(data.refreshed_at),
        expiring_soon=tuple(_row(item) for item in data.expiring_soon),
        expiring_later=tuple(_row(item) for item in data.expiring_later),
        carrier_bars=carriers,
        timeline_bars=timeline,
        recent_policies=tuple(_row(item) for item in data.recent_policies),
        lookup_query=lookup_query,
        lookup_results=tuple(_row(item) for item in lookup.items) if lookup else (),
    )
