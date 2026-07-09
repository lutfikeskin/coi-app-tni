from __future__ import annotations

from sqlalchemy.orm import Session

from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.policy_service_support import (
    CRITICAL_CONFIDENCE_FIELDS,
    RECOMMENDED_FOR_COI,
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    REQUIRED_FOR_COI,
)
from core.application.usage_service import UsageService
from core.audit import AuditActor
from core.coi_payload import COIService

__all__ = [
    "COIService",
    "PolicyService",
    "UsageService",
]


class PolicyService:
    """Compatibility facade for the split policy application services."""

    CRITICAL_CONFIDENCE_FIELDS = CRITICAL_CONFIDENCE_FIELDS
    REQUIRED_FOR_COI = REQUIRED_FOR_COI
    RECOMMENDED_FOR_COI = RECOMMENDED_FOR_COI
    RELATIONSHIP_SCORE_THRESHOLD = RELATIONSHIP_SCORE_THRESHOLD
    RELATIONSHIP_CANDIDATE_LIMIT = RELATIONSHIP_CANDIDATE_LIMIT

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self._query = PolicyQueryService(session, actor=actor)
        self._persistence = PolicyPersistenceService(session, actor=actor)

    @classmethod
    def compute_completeness_score(cls, policy_data, document_type):
        return PolicyPersistenceService.compute_completeness_score(policy_data, document_type)

    def search_policies(self, *args, **kwargs):
        return self._query.search_policies(*args, **kwargs)

    def iter_policy_search_pages(self, *args, **kwargs):
        return self._query.iter_policy_search_pages(*args, **kwargs)

    def count_policies(self, *args, **kwargs):
        return self._query.count_policies(*args, **kwargs)

    def search_customers(self, *args, **kwargs):
        return self._query.search_customers(*args, **kwargs)

    def iter_customer_pages(self, *args, **kwargs):
        return self._query.iter_customer_pages(*args, **kwargs)

    def count_customers(self, *args, **kwargs):
        return self._query.count_customers(*args, **kwargs)

    def get_all_policies(self, *args, **kwargs):
        return self._query.get_all_policies(*args, **kwargs)

    def get_policy_by_number(self, *args, **kwargs):
        return self._query.get_policy_by_number(*args, **kwargs)

    def get_policy_by_id(self, *args, **kwargs):
        return self._query.get_policy_by_id(*args, **kwargs)

    def get_policy(self, *args, **kwargs):
        return self._query.get_policy(*args, **kwargs)

    def get_policy_relationships(self, *args, **kwargs):
        return self._query.get_policy_relationships(*args, **kwargs)

    def get_dashboard_metrics(self, *args, **kwargs):
        return self._query.get_dashboard_metrics(*args, **kwargs)

    def get_recent_policies(self, *args, **kwargs):
        return self._query.get_recent_policies(*args, **kwargs)

    def get_expiring_policies(self, *args, **kwargs):
        return self._query.get_expiring_policies(*args, **kwargs)

    def check_duplicate(self, *args, **kwargs):
        return self._query.check_duplicate(*args, **kwargs)

    def detect_duplicate_for_extraction(self, *args, **kwargs):
        return self._query.detect_duplicate_for_extraction(*args, **kwargs)

    def preview_update_from_extraction(self, *args, **kwargs):
        return self._query.preview_update_from_extraction(*args, **kwargs)

    def get_carrier_distribution(self, *args, **kwargs):
        return self._query.get_carrier_distribution(*args, **kwargs)

    def get_expiration_timeline(self, *args, **kwargs):
        return self._query.get_expiration_timeline(*args, **kwargs)

    def find_related_policies(self, *args, **kwargs):
        return self._query.find_related_policies(*args, **kwargs)

    def ask_your_data(self, *args, **kwargs):
        return self._query.ask_your_data(*args, **kwargs)

    def save_policy_from_extraction(self, *args, **kwargs):
        return self._persistence.save_policy_from_extraction(*args, **kwargs)

    def save_endorsement_from_extraction(self, *args, **kwargs):
        return self._persistence.save_endorsement_from_extraction(*args, **kwargs)

    def save_with_relationship(self, *args, **kwargs):
        return self._persistence.save_with_relationship(*args, **kwargs)

    def save_policy_object(self, *args, **kwargs):
        return self._persistence.save_policy_object(*args, **kwargs)

    def update_policy(self, *args, **kwargs):
        return self._persistence.update_policy(*args, **kwargs)

    def promote_application_to_active(self, *args, **kwargs):
        return self._persistence.promote_application_to_active(*args, **kwargs)

    def delete_policy(self, *args, **kwargs):
        return self._persistence.delete_policy(*args, **kwargs)

    def confirm_customer_match(self, *args, **kwargs):
        return self._persistence.confirm_customer_match(*args, **kwargs)

    def create_policy_from_dict(self, *args, **kwargs):
        return self._persistence.create_policy_from_dict(*args, **kwargs)

    def normalize_policy_data(self, *args, **kwargs):
        return self._persistence.normalize_policy_data(*args, **kwargs)
