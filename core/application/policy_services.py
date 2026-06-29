"""Smaller policy service boundaries backed by the existing facade."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy.orm import Session

from core.audit import AuditActor
from core.database import Policy


class _PolicyFacadeMixin:
    def __init__(self, session: Session, actor: AuditActor | None = None) -> None:
        self.session = session
        self.actor = actor

    def _facade(self):
        from core.services import PolicyService

        return PolicyService(self.session, actor=self.actor)


class PolicyQueryService(_PolicyFacadeMixin):
    """Read-only policy and customer queries for UI/API callers."""

    def get_dashboard_metrics(self):
        return self._facade().get_dashboard_metrics()

    def get_recent_policies(self, limit=10):
        return self._facade().get_recent_policies(limit=limit)

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int | None = 100,
        offset: int = 0,
        eager: bool = False,
    ):
        return self._facade().search_policies(
            term,
            limit=limit,
            offset=offset,
            eager=eager,
        )

    def iter_policy_search_pages(
        self,
        term: str | None = None,
        *,
        page_size: int = 100,
        eager: bool = False,
    ) -> Iterator[list[Policy]]:
        return self._facade().iter_policy_search_pages(
            term,
            page_size=page_size,
            eager=eager,
        )

    def count_policies(self, term: str | None = None) -> int:
        return self._facade().count_policies(term)

    def search_customers(
        self,
        term: str | None = None,
        *,
        limit: int | None = 100,
        offset: int = 0,
        orphan_filter: str = "active",
    ):
        return self._facade().search_customers(
            term,
            limit=limit,
            offset=offset,
            orphan_filter=orphan_filter,
        )

    def count_customers(
        self,
        term: str | None = None,
        *,
        orphan_filter: str = "active",
    ) -> int:
        return self._facade().count_customers(term, orphan_filter=orphan_filter)

    def get_all_policies(self):
        return self._facade().get_all_policies()

    def get_policy_by_number(self, policy_number):
        return self._facade().get_policy_by_number(policy_number)

    def get_policy_by_id(self, policy_id):
        return self._facade().get_policy_by_id(policy_id)

    def get_expiring_policies(self, days=30):
        return self._facade().get_expiring_policies(days=days)

    def get_carrier_distribution(self):
        return self._facade().get_carrier_distribution()

    def get_expiration_timeline(self, months=6):
        return self._facade().get_expiration_timeline(months=months)


class PolicyPersistenceService(_PolicyFacadeMixin):
    """Policy write operations for UI/API callers."""

    def check_duplicate(self, policy_number):
        return self._facade().check_duplicate(policy_number)

    def detect_duplicate_for_extraction(
        self,
        extraction_result: dict,
        include_policy: bool = False,
    ) -> dict:
        return self._facade().detect_duplicate_for_extraction(
            extraction_result,
            include_policy=include_policy,
        )

    def preview_update_from_extraction(
        self,
        existing_policy: Policy,
        extraction_result: dict,
    ) -> dict:
        return self._facade().preview_update_from_extraction(
            existing_policy,
            extraction_result,
        )

    def normalize_policy_data(self, extraction_result):
        return self._facade().normalize_policy_data(extraction_result)

    def save_policy_from_extraction(self, extraction_result):
        return self._facade().save_policy_from_extraction(extraction_result)

    def save_endorsement_from_extraction(self, extraction_result):
        return self._facade().save_endorsement_from_extraction(extraction_result)

    def save_policy_object(self, policy: Policy):
        return self._facade().save_policy_object(policy)

    def confirm_customer_match(self, policy_id, customer_id):
        return self._facade().confirm_customer_match(policy_id, customer_id)

    def save_with_relationship(
        self,
        extraction_result,
        related_policy_id,
        relationship_type,
    ):
        return self._facade().save_with_relationship(
            extraction_result,
            related_policy_id,
            relationship_type,
        )

    def update_policy(self, policy: Policy, updated_data: dict):
        return self._facade().update_policy(policy, updated_data)

    def create_policy_from_dict(self, data: dict) -> Policy:
        return self._facade().create_policy_from_dict(data)

    def delete_policy(self, policy: Policy):
        return self._facade().delete_policy(policy)
