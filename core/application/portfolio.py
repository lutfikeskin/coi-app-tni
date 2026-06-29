"""Framework-neutral portfolio dashboard use cases."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from core.application.policy_query import PolicyQueryService
from core.application.usage_service import UsageService
from core.audit import AuditActor
from core.database import Policy


@dataclass(frozen=True)
class PortfolioDashboardData:
    total_policies: int
    total_vehicles: int
    total_premium: float
    daily_spend: float
    expiring_soon: list[Policy]
    expiring_later: list[Policy]
    carrier_distribution: dict[str, int]
    expiration_timeline: dict[str, int]
    recent_policies: list[Policy]


class PortfolioService:
    """Application service for portfolio dashboard metrics."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.query = PolicyQueryService(session, actor=actor)
        self.usage = UsageService(session)

    def dashboard(
        self,
        *,
        days_soon: int = 30,
        days_later: int = 60,
        recent_limit: int = 5,
        timeline_months: int = 6,
    ) -> PortfolioDashboardData:
        total_policies, total_vehicles, total_premium = self.query.get_dashboard_metrics()
        expiring_soon = list(self.query.get_expiring_policies(days=days_soon))
        expiring_later_all = list(self.query.get_expiring_policies(days=days_later))
        soon_ids = {policy.id for policy in expiring_soon}
        expiring_later = [policy for policy in expiring_later_all if policy.id not in soon_ids]
        return PortfolioDashboardData(
            total_policies=total_policies,
            total_vehicles=total_vehicles,
            total_premium=total_premium,
            daily_spend=self.usage.get_daily_usage(),
            expiring_soon=expiring_soon,
            expiring_later=expiring_later,
            carrier_distribution=self.query.get_carrier_distribution(),
            expiration_timeline=self.query.get_expiration_timeline(months=timeline_months),
            recent_policies=list(self.query.get_recent_policies(recent_limit)),
        )
