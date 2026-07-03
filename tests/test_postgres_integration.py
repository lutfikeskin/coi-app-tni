"""PostgreSQL integration tests (skipped when DATABASE_URL is unset)."""

from __future__ import annotations

import os

import pytest

from core.db_config import is_postgres_url, resolve_database_url
from core.database import Document, Policy, PolicyTransaction, get_session, init_db
from core.services import PolicyService


pytestmark = pytest.mark.postgres


@pytest.fixture
def postgres_session():
    url = resolve_database_url()
    if not is_postgres_url(url):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    engine = init_db()
    session = get_session(engine)
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def test_postgres_engine_connects(postgres_session):
    assert postgres_session.bind.dialect.name == "postgresql"


def test_postgres_policy_roundtrip(postgres_session):
    policy_number = "PG-ROUNDTRIP-TEST"
    postgres_session.query(Policy).filter_by(policy_number=policy_number).delete()
    postgres_session.commit()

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
        postgres_session.query(PolicyTransaction)
        .filter_by(policy_term_id=saved.policy_term_id)
        .count()
        >= 1
    )

    postgres_session.query(Policy).filter_by(policy_number=policy_number).delete()
    postgres_session.commit()
