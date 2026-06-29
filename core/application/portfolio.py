"""Framework-neutral portfolio and database page use cases."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from core.application.policy_review import PolicyReviewService
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.audit import AuditActor
from core.database import Policy, PolicyRelationship
from core.services import UsageService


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
    """Application service for portfolio dashboards and database browsing."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.query = PolicyQueryService(session, actor=actor)
        self.persistence = PolicyPersistenceService(session, actor=actor)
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

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        eager: bool = False,
    ):
        return self.query.search_policies(term, limit=limit, offset=offset, eager=eager)

    def count_policies(self, term: str | None = None) -> int:
        return self.query.count_policies(term)

    def get_policy_by_id(self, policy_id: int):
        return self.query.get_policy_by_id(policy_id)

    def get_policy(self, policy_id: int):
        return self.get_policy_by_id(policy_id)

    def search_customers(
        self,
        term: str | None = None,
        *,
        orphan_filter: str = "active",
        limit: int = 25,
        offset: int = 0,
    ):
        return self.query.search_customers(
            term,
            orphan_filter=orphan_filter,
            limit=limit,
            offset=offset,
        )

    def count_customers(self, term: str | None = None, *, orphan_filter: str = "active") -> int:
        return self.query.count_customers(term, orphan_filter=orphan_filter)

    def delete_policy(self, policy: Policy) -> dict[str, Any]:
        return self.persistence.delete_policy(policy)

    def update_policy(self, policy: Policy, payload: dict[str, Any]):
        return self.persistence.update_policy(policy, payload)

    def get_policy_relationships(self, policy_id: int):
        return (
            self.session.query(PolicyRelationship)
            .filter(
                or_(
                    PolicyRelationship.policy_id == policy_id,
                    PolicyRelationship.related_policy_id == policy_id,
                )
            )
            .all()
        )

    @staticmethod
    def policy_completeness(policy_data: dict[str, Any], document_type: str | None) -> dict[str, Any]:
        return PolicyReviewService.completeness_score(policy_data, document_type)
