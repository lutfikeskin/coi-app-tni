"""Framework-neutral portfolio dashboard use cases."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from core.application.dto.common import PageResult
from core.application.dto.customers import CustomerDetail, CustomerSearchQuery, CustomerSummary
from core.application.dto.policies import (
    DashboardPolicySummary,
    PolicyDetail,
    PolicySearchQuery,
    PolicySummary,
)
from core.application.errors import StaleVersionError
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


@dataclass(frozen=True)
class DashboardMetricsData:
    total_policies: int
    active_policies: int
    total_vehicles: int
    total_premium: float
    expiring_soon_count: int
    refreshed_at: datetime = field(default_factory=datetime.utcnow)


@dataclass(frozen=True)
class DashboardExpirationsData:
    expiring_soon: tuple[DashboardPolicySummary, ...]
    expiring_soon_count: int
    expiring_later: tuple[DashboardPolicySummary, ...]
    expiring_later_count: int


@dataclass(frozen=True)
class DashboardAnalyticsData:
    carrier_distribution: dict[str, int]
    expiration_timeline: dict[str, int]


@dataclass(frozen=True)
class DashboardActivityData:
    recent_policies: tuple[DashboardPolicySummary, ...]


class PortfolioService:
    """Application service for portfolio dashboard metrics."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.query = PolicyQueryService(session, actor=actor)
        self.persistence = PolicyPersistenceService(session, actor=actor)
        self.usage = UsageService(session)

    @staticmethod
    def _detach_dashboard_policy(policy: Policy, *, today: date) -> DashboardPolicySummary:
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

    def dashboard_metrics(self, *, days_soon: int = 30) -> DashboardMetricsData:
        total_policies, total_vehicles, total_premium = self.query.get_dashboard_metrics()
        return DashboardMetricsData(
            total_policies=total_policies,
            active_policies=self.query.count_policies_by_status("active"),
            total_vehicles=total_vehicles,
            total_premium=total_premium,
            expiring_soon_count=self.query.count_expiring_policies(days=days_soon),
            refreshed_at=datetime.utcnow(),
        )

    def dashboard_expirations(
        self,
        *,
        days_soon: int = 30,
        days_later: int = 60,
        limit: int = 10,
    ) -> DashboardExpirationsData:
        today = date.today()
        expiring_soon_all = list(self.query.get_expiring_policies(days=days_soon))
        expiring_later_all = list(self.query.get_expiring_policies(days=days_later))
        soon_ids = {policy.id for policy in expiring_soon_all}
        expiring_later_all = [policy for policy in expiring_later_all if policy.id not in soon_ids]
        return DashboardExpirationsData(
            expiring_soon=tuple(
                self._detach_dashboard_policy(policy, today=today)
                for policy in expiring_soon_all[:limit]
            ),
            expiring_soon_count=len(expiring_soon_all),
            expiring_later=tuple(
                self._detach_dashboard_policy(policy, today=today)
                for policy in expiring_later_all[:limit]
            ),
            expiring_later_count=len(expiring_later_all),
        )

    def dashboard_analytics(self, *, timeline_months: int = 6) -> DashboardAnalyticsData:
        return DashboardAnalyticsData(
            carrier_distribution=self.query.get_carrier_distribution(),
            expiration_timeline=self.query.get_expiration_timeline(months=timeline_months),
        )

    def dashboard_activity(self, *, limit: int = 5) -> DashboardActivityData:
        today = date.today()
        return DashboardActivityData(
            recent_policies=tuple(
                self._detach_dashboard_policy(policy, today=today)
                for policy in self.query.get_recent_policies(limit)
            )
        )

    def dashboard(
        self,
        *,
        days_soon: int = 30,
        days_later: int = 60,
        recent_limit: int = 5,
        expiration_limit: int = 10,
        timeline_months: int = 6,
    ) -> PortfolioDashboardData:
        metrics = self.dashboard_metrics(days_soon=days_soon)
        expirations = self.dashboard_expirations(
            days_soon=days_soon,
            days_later=days_later,
            limit=expiration_limit,
        )
        analytics = self.dashboard_analytics(timeline_months=timeline_months)
        activity = self.dashboard_activity(limit=recent_limit)
        return PortfolioDashboardData(
            total_policies=metrics.total_policies,
            active_policies=metrics.active_policies,
            expiring_soon_count=metrics.expiring_soon_count,
            total_vehicles=metrics.total_vehicles,
            total_premium=metrics.total_premium,
            daily_spend=self.usage.get_daily_usage(),
            expiring_soon=expirations.expiring_soon,
            expiring_later=expirations.expiring_later,
            carrier_distribution=analytics.carrier_distribution,
            expiration_timeline=analytics.expiration_timeline,
            recent_policies=activity.recent_policies,
            refreshed_at=metrics.refreshed_at,
        )

    def list_policy_summaries(
        self,
        query: PolicySearchQuery,
    ) -> PageResult[PolicySummary]:
        return self.query.list_policy_summaries(query)

    def get_policy_detail_dto(self, policy_id: int) -> PolicyDetail | None:
        return self.query.get_policy_detail_dto(policy_id)

    def list_customer_summaries(
        self,
        query: CustomerSearchQuery,
    ) -> PageResult[CustomerSummary]:
        return self.query.list_customer_summaries(query)

    def get_customer_detail_dto(self, customer_id: int) -> CustomerDetail | None:
        return self.query.get_customer_detail_dto(customer_id)

    def get_policy_deletion_impact(self, policy_id: int):
        return self.query.get_policy_deletion_impact(policy_id)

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

    def get_policy_for_edit(self, policy_id: int):
        return self.query.get_policy_for_edit(policy_id)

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

    def delete_policy(
        self,
        policy: Policy,
        *,
        expected_version: int | None = None,
        commit: bool = True,
    ):
        return self.persistence.delete_policy(
            policy,
            expected_version=expected_version,
            commit=commit,
        )

    def delete_policy_by_id(
        self,
        policy_id: int,
        *,
        expected_version: int,
        commit: bool = True,
    ):
        policy = self.query.get_policy(policy_id)
        if policy is None:
            return None
        return self.delete_policy(
            policy,
            expected_version=expected_version,
            commit=commit,
        )

    def delete_policies(self, policies: list[Policy]):
        try:
            results = [self.delete_policy(policy, commit=False) for policy in policies]
            self.session.commit()
            return results
        except StaleVersionError:
            self.session.rollback()
            raise
        except Exception as exc:
            self.session.rollback()
            self.persistence.record_policy_delete_failure(type(exc).__name__)
            raise

    def record_policy_delete_failure(self, error_class: str, *, commit: bool = True) -> None:
        self.persistence.record_policy_delete_failure(error_class, commit=commit)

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
        additional_interest_count: int = 0,
        search_term: str | None = None,
        commit: bool = True,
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
                "additional_interest_count": additional_interest_count,
                "search_term": search_term,
            },
            commit=commit,
        )
