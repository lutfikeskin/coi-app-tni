"""Cancellation lifecycle and Pending Cancellations query on PostgreSQL."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from core import business_time
from core.application.policy_cancellations import PolicyCancellationService
from core.application.policy_lifecycle import resolve_policy_status
from core.database import Account, DocumentIssuance, Policy, PolicyCancellationEvent

pytestmark = pytest.mark.postgres


def test_cancel_reinstate_and_pending_on_postgres(postgres_engine):
    Session = sessionmaker(bind=postgres_engine)
    token = uuid4().hex
    with Session() as session:
        account = Account(
            tenant_id=1, account_type="commercial", display_name=f"CXL {token}", status="active"
        )
        session.add(account)
        session.flush()
        policy = Policy(
            policy_number=f"CXL-{token}",
            account_id=account.id,
            effective_date=business_time.today() - timedelta(days=30),
            expiration_date=business_time.today() + timedelta(days=300),
        )
        session.add(policy)
        session.flush()
        session.add(
            DocumentIssuance(
                tenant_id=1,
                issued_at=datetime.utcnow() - timedelta(minutes=5),
                policy_id=policy.id,
                holder_name="Carrier",
                holder_name_key="carrier",
                document_kind="cancellation_request",
                delivery_channel="download",
            )
        )
        session.commit()
        policy_id = int(policy.id)

    with Session() as session:
        service = PolicyCancellationService(session)
        pending = {
            p.policy_id for p in service.pending_cancellations(tenant_id=1, page_size=500).items
        }
        assert policy_id in pending
        policy = session.get(Policy, policy_id)
        service.cancel(
            policy_id=policy_id,
            tenant_id=1,
            reason_code="carrier_decision",
            effective_date=business_time.today(),
            comment="Carrier notice received.",
            expected_version=policy.version,
            idempotency_key=f"pg-cancel-{token}",
        )
        session.commit()

    with Session() as session:
        service = PolicyCancellationService(session)
        policy = session.get(Policy, policy_id)
        assert resolve_policy_status(policy) == "canceled"
        pending = {
            p.policy_id for p in service.pending_cancellations(tenant_id=1, page_size=500).items
        }
        assert policy_id not in pending
        service.reinstate(
            policy_id=policy_id,
            tenant_id=1,
            effective_date=business_time.today(),
            comment="Carrier rescinded the notice.",
            expected_version=policy.version,
            idempotency_key=f"pg-reinstate-{token}",
        )
        session.commit()

    with Session() as session:
        policy = session.get(Policy, policy_id)
        assert resolve_policy_status(policy) == "active"
        assert session.query(PolicyCancellationEvent).filter_by(policy_id=policy_id).count() == 2
