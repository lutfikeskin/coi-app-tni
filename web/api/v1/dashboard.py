"""Capability-protected read endpoints for the React dashboard."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query, Request

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import DashboardPolicySummary, PolicySearchQuery, PolicySummary
from web.api.v1.schemas.dashboard import (
    DashboardActivityData,
    DashboardActivityResponse,
    DashboardAnalyticsData,
    DashboardAnalyticsResponse,
    DashboardBreakdownItem,
    DashboardExpirationGroup,
    DashboardExpirationsData,
    DashboardExpirationsResponse,
    DashboardMetricsData,
    DashboardMetricsResponse,
    DashboardPolicyItem,
    DashboardPolicyLookupData,
    DashboardPolicyLookupResponse,
)
from web.security.authorization import require_http_capability


router = APIRouter(prefix="/dashboard", tags=["api-v1-dashboard"])


def _policy_item(item: DashboardPolicySummary | PolicySummary) -> DashboardPolicyItem:
    expiration = item.expiration_date
    days = getattr(item, "days_until_expiration", None)
    if days is None and expiration is not None:
        days = (expiration - date.today()).days
    return DashboardPolicyItem(
        id=item.id,
        policy_number=item.policy_number,
        insured_name=item.insured_name,
        carrier_name=item.carrier_name,
        expiration_date=expiration,
        status=item.status,
        updated_at=item.updated_at,
        days_until_expiration=days,
    )


@router.get("/metrics", response_model=DashboardMetricsResponse)
def get_dashboard_metrics(
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DashboardMetricsResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        metrics = request.app.state.runtime.portfolio(uow.session).dashboard_metrics()
    return DashboardMetricsResponse(data=DashboardMetricsData.model_validate(metrics, from_attributes=True))


@router.get("/expirations", response_model=DashboardExpirationsResponse)
def get_dashboard_expirations(
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DashboardExpirationsResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        expirations = request.app.state.runtime.portfolio(uow.session).dashboard_expirations()
    return DashboardExpirationsResponse(
        data=DashboardExpirationsData(
            within_30_days=DashboardExpirationGroup(
                total_items=expirations.expiring_soon_count,
                items=[_policy_item(item) for item in expirations.expiring_soon],
            ),
            days_31_to_60=DashboardExpirationGroup(
                total_items=expirations.expiring_later_count,
                items=[_policy_item(item) for item in expirations.expiring_later],
            ),
        )
    )


@router.get("/analytics", response_model=DashboardAnalyticsResponse)
def get_dashboard_analytics(
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DashboardAnalyticsResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        analytics = request.app.state.runtime.portfolio(uow.session).dashboard_analytics()
    return DashboardAnalyticsResponse(
        data=DashboardAnalyticsData(
            carrier_distribution=[
                DashboardBreakdownItem(label=label, count=count)
                for label, count in list(analytics.carrier_distribution.items())[:8]
            ],
            expiration_timeline=[
                DashboardBreakdownItem(label=label, count=count)
                for label, count in analytics.expiration_timeline.items()
            ],
        )
    )


@router.get("/activity", response_model=DashboardActivityResponse)
def get_dashboard_activity(
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DashboardActivityResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        activity = request.app.state.runtime.portfolio(uow.session).dashboard_activity()
    return DashboardActivityResponse(
        data=DashboardActivityData(items=[_policy_item(item) for item in activity.recent_policies])
    )


@router.get("/policy-lookup", response_model=DashboardPolicyLookupResponse)
def get_dashboard_policy_lookup(
    request: Request,
    query: str = Query(default="", max_length=200),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
) -> DashboardPolicyLookupResponse:
    lookup_query = query.strip()
    if not lookup_query:
        return DashboardPolicyLookupResponse(
            data=DashboardPolicyLookupData(query="", total_items=0, items=[])
        )
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.portfolio(uow.session).list_policy_summaries(
            PolicySearchQuery(query=lookup_query, page=1, page_size=10)
        )
    return DashboardPolicyLookupResponse(
        data=DashboardPolicyLookupData(
            query=lookup_query,
            total_items=result.total_items,
            items=[_policy_item(item) for item in result.items],
        )
    )
