"""Framework-neutral portfolio dashboard use cases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from core.application.dto.common import PageResult
from core.application.dto.policies import (
    DashboardPolicySummary,
    PolicyDetail,
    PolicySearchQuery,
    PolicySummary,
)
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.usage_service import UsageService
from core.audit import AuditActor, AuditService
from core.database import Policy


@dataclass(frozen=True)
class PortfolioDashboardData:
    total_policies: int
    total_vehicles: int
    total_premium: float
    daily_spend: float
    expiring_soon: tuple[DashboardPolicySummary, ...]
    expiring_later: tuple[DashboardPolicySummary, ...]
    carrier_distribution: dict[str, int]
    expiration_timeline: dict[str, int]
    recent_policies: tuple[DashboardPolicySummary, ...]
    active_policies: int = 0
    expiring_soon_count: int = 0
    refreshed_at: datetime = field(default_factory=datetime.utcnow)


class PortfolioService:
    """Application service for portfolio dashboard metrics."""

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
        expiration_limit: int = 10,
        timeline_months: int = 6,
    ) -> PortfolioDashboardData:
        today = date.today()
        total_policies, total_vehicles, total_premium = self.query.get_dashboard_metrics()
        expiring_soon_all = list(self.query.get_expiring_policies(days=days_soon))
        expiring_later_all = list(self.query.get_expiring_policies(days=days_later))
        soon_ids = {policy.id for policy in expiring_soon_all}
        expiring_later_all = [policy for policy in expiring_later_all if policy.id not in soon_ids]

        def detach(policy: Policy) -> DashboardPolicySummary:
            expiration = policy.expiration_date
            return DashboardPolicySummary(
                id=int(policy.id),
                policy_number=str(policy.policy_number or ""),
                insured_name=str(policy.insured_name or policy.business_name or "Unknown insured"),
                carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                expiration_date=expiration,
                status=resolve_policy_status(policy),
                updated_at=policy.updated_at,
                days_until_expiration=(expiration - today).days if expiration else None,
            )

        return PortfolioDashboardData(
            total_policies=total_policies,
            active_policies=self.query.count_policies_by_status("active"),
            expiring_soon_count=len(expiring_soon_all),
            total_vehicles=total_vehicles,
            total_premium=total_premium,
            daily_spend=self.usage.get_daily_usage(),
            expiring_soon=tuple(detach(policy) for policy in expiring_soon_all[:expiration_limit]),
            expiring_later=tuple(detach(policy) for policy in expiring_later_all[:expiration_limit]),
            carrier_distribution=self.query.get_carrier_distribution(),
            expiration_timeline=self.query.get_expiration_timeline(months=timeline_months),
            recent_policies=tuple(detach(policy) for policy in self.query.get_recent_policies(recent_limit)),
            refreshed_at=datetime.utcnow(),
        )

    def list_policy_summaries(
        self,
        query: PolicySearchQuery,
    ) -> PageResult[PolicySummary]:
        return self.query.list_policy_summaries(query)

    def get_policy_detail_dto(self, policy_id: int) -> PolicyDetail | None:
        return self.query.get_policy_detail_dto(policy_id)

    def list_policy_history(self, policy_id: int, *, page: int = 1, page_size: int = 25):
        return self.query.list_policy_history(policy_id, page=page, page_size=page_size)

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        eager: bool = False,
    ) -> list[Policy]:
        return self.query.search_policies(
            term,
            limit=limit,
            offset=offset,
            eager=eager,
        )

    def count_policies(self, term: str | None = None) -> int:
        return self.query.count_policies(term)

    def get_policy_by_id(self, policy_id: int):
        return self.query.get_policy_by_id(policy_id)

    def get_policy(self, policy_id: int):
        return self.query.get_policy(policy_id)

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

    def count_customers(
        self,
        term: str | None = None,
        *,
        orphan_filter: str = "active",
    ) -> int:
        return self.query.count_customers(term, orphan_filter=orphan_filter)

    def delete_policy(self, policy: Policy):
        return self.persistence.delete_policy(policy)

    def update_policy(
        self,
        policy: Policy,
        payload: dict[str, Any],
        *,
        expected_version: int | None = None,
        commit: bool = True,
    ):
        return self.persistence.update_policy(
            policy,
            payload,
            expected_version=expected_version,
            commit=commit,
        )

    def promote_application_to_active(self, policy_id: int, evidence_type: str):
        return self.persistence.promote_application_to_active(policy_id, evidence_type)

    def get_policy_relationships(self, policy_id: int):
        return self.query.get_policy_relationships(policy_id)

    def record_database_export(
        self,
        *,
        scope: str,
        report_format: str = "excel",
        policy_count: int = 0,
        customer_count: int = 0,
        search_term: str | None = None,
    ) -> None:
        AuditService(self.session).record(
            "database.exported",
            category="admin",
            outcome="success",
            actor=self.actor,
            object_type="database_report",
            object_id=scope,
            metadata={
                "source": "database_page",
                "scope": scope,
                "format": report_format,
                "policy_count": policy_count,
                "customer_count": customer_count,
                "search_term": search_term,
            },
        )
