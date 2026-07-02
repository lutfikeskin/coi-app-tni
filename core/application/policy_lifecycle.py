"""Policy master/term lifecycle helpers."""

from __future__ import annotations

from core.database import Policy, PolicyMaster, PolicyTerm
from utils.policy_number_utils import normalize_policy_number_for_master_key

DEFAULT_TENANT_ID = 1


def normalize_policy_number(value: str | None) -> str:
    """Normalize for master/term storage keys (alphanumeric only)."""
    return normalize_policy_number_for_master_key(value)


def map_policy_status_to_term_status(policy_status: str | None) -> str:
    normalized = (policy_status or "active").strip().lower()
    mapping = {
        "active": "active",
        "expired": "expired",
        "canceled": "canceled",
        "cancelled": "canceled",
        "replaced": "rescinded",
        "future": "future",
        "lapsed": "lapsed",
        "non_renewed": "non_renewed",
    }
    return mapping.get(normalized, "active")


class PolicyLifecycleService:
    def __init__(self, session):
        self.session = session

    def ensure_master_and_term(self, policy: Policy) -> tuple[int, int]:
        if policy.policy_master_id and policy.policy_term_id:
            return policy.policy_master_id, policy.policy_term_id

        normalized_number = normalize_policy_number(policy.policy_number)
        lob_code = (policy.policy_type or "unknown").strip() or "unknown"
        master = (
            self.session.query(PolicyMaster)
            .filter_by(
                carrier_name=policy.carrier_name,
                policy_number_normalized=normalized_number,
            )
            .first()
        )
        if master is None:
            master = PolicyMaster(
                tenant_id=DEFAULT_TENANT_ID,
                account_id=policy.account_id,
                carrier_name=policy.carrier_name,
                naic_number=policy.naic_number,
                policy_number_raw=policy.policy_number,
                policy_number_normalized=normalized_number,
                lob_code=lob_code,
                status="active",
            )
            self.session.add(master)
            self.session.flush()

        term = (
            self.session.query(PolicyTerm)
            .filter_by(
                policy_master_id=master.id,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
            )
            .first()
        )
        if term is None:
            next_sequence = (
                self.session.query(PolicyTerm)
                .filter_by(policy_master_id=master.id)
                .count()
                + 1
            )
            term = PolicyTerm(
                tenant_id=DEFAULT_TENANT_ID,
                policy_master_id=master.id,
                term_sequence=next_sequence,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
                term_status=map_policy_status_to_term_status(policy.policy_status),
                currency="USD",
                source_system=policy.policy_data_source or "legacy_policy",
            )
            self.session.add(term)
            self.session.flush()

        policy.policy_master_id = master.id
        policy.policy_term_id = term.id
        if policy.account_id and not master.account_id:
            master.account_id = policy.account_id
        return master.id, term.id

    def create_renewal_term(
        self,
        master_id: int,
        *,
        effective_date,
        expiration_date,
        term_status: str = "active",
    ) -> int:
        next_sequence = (
            self.session.query(PolicyTerm)
            .filter_by(policy_master_id=master_id)
            .count()
            + 1
        )
        term = PolicyTerm(
            tenant_id=DEFAULT_TENANT_ID,
            policy_master_id=master_id,
            term_sequence=next_sequence,
            effective_date=effective_date,
            expiration_date=expiration_date,
            term_status=term_status,
            currency="USD",
            source_system="renewal",
        )
        self.session.add(term)
        self.session.flush()
        return term.id
