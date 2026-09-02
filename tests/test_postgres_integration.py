"""PostgreSQL integration tests (skipped when DATABASE_URL is unset)."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session
from uuid import uuid4

from core.database import Document, Policy, PolicyRevision, PolicyTransaction
from tests.policy_app import PolicyService


pytestmark = pytest.mark.postgres


@pytest.fixture
def postgres_session(postgres_engine):
    connection = postgres_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        transaction.rollback()
        connection.close()


def test_postgres_engine_connects(postgres_session):
    assert postgres_session.bind.dialect.name == "postgresql"


def test_postgres_policy_roundtrip(postgres_session):
    policy_number = f"PG-ROUNDTRIP-{uuid4().hex}"

    svc = PolicyService(postgres_session)
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "policy_declaration"},
        "policy": {
            "policy_number": policy_number,
            "carrier_name": "GEICO",
            "insured_name": "Postgres Test LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    success, message = svc.save_policy_from_extraction(payload)
    assert success is True, message

    saved = postgres_session.query(Policy).filter_by(policy_number=policy_number).one()
    assert saved.insured_name == "Postgres Test LLC"
    assert saved.policy_term_id is not None
    assert postgres_session.query(Document).filter_by(policy_id=saved.id).count() >= 1
    assert (
        postgres_session.query(PolicyRevision)
        .filter_by(policy_term_id=saved.policy_term_id)
        .count()
        == 1
    )
    assert (
        postgres_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id)
        .count()
        == 0
    )
