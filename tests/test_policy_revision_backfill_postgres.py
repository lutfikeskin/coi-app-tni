"""Disposable-database coverage for the M5 revision backfill on PostgreSQL.

Exercises the real ``FOR UPDATE`` term-locking path and idempotent rerun
semantics against PostgreSQL; skipped unless DATABASE_URL/POSTGRES_ADMIN_URL
point at a disposable server (see tests/conftest.py).
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from core.application.policy_revision_backfill import PolicyRevisionBackfillService
from core.database import (
    DocumentLink,
    Policy,
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
)

pytestmark = pytest.mark.postgres


@pytest.fixture
def pg_session(postgres_database_factory, monkeypatch):
    database_url = postgres_database_factory()
    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config("alembic.ini"), "head")
    engine = sa.create_engine(database_url)
    from core.database import get_session

    session = get_session(engine)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_policy(session):
    master = PolicyMaster(
        tenant_id=3,
        carrier_name="Carrier",
        policy_number_raw="PM-3",
        policy_number_normalized="PM3",
        lob_code="commercial_auto",
    )
    session.add(master)
    session.flush()
    term = PolicyTerm(tenant_id=3, policy_master_id=master.id, term_sequence=1)
    session.add(term)
    session.flush()
    policy = Policy(
        policy_number="PG-BACKFILL-1",
        policy_master_id=master.id,
        policy_term_id=term.id,
    )
    session.add(policy)
    session.commit()
    return policy


def test_backfill_apply_and_rerun_on_postgres(pg_session):
    session = pg_session
    policy = _seed_policy(session)

    first = PolicyRevisionBackfillService(session).run(apply=True)

    assert first.status == "completed"
    assert first.revisions_created == 1

    revisions_before = session.query(PolicyRevision).count()
    changes_before = session.query(PolicyRevisionChange).count()
    links_before = session.query(DocumentLink).count()

    second = PolicyRevisionBackfillService(session).run(apply=True)

    assert second.status == "completed"
    assert second.revisions_created == 0
    assert second.exact_matches_skipped == 1
    assert session.query(PolicyRevision).count() == revisions_before
    assert session.query(PolicyRevisionChange).count() == changes_before
    assert session.query(DocumentLink).count() == links_before


def test_backfill_conflicting_state_aborts_and_rolls_back_on_postgres(pg_session):
    """A non-exact existing state aborts under real term locks, rolls back,
    leaves the transaction closed, and preserves every prior row."""

    session = pg_session
    policy = _seed_policy(session)

    first = PolicyRevisionBackfillService(session).run(apply=True)
    assert first.status == "completed"
    assert first.revisions_created == 1
    session.commit()

    # Diverge one provenance field so the stored state is deliberately no
    # longer an exact Milestone 5 match.
    revision = session.query(PolicyRevision).one()
    revision.source_system = "diverged-source"
    session.commit()

    report = PolicyRevisionBackfillService(session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"conflicting_revision_state": 1}
    assert session.in_transaction() is False
    session.expire_all()
    refreshed = session.query(PolicyRevision).one()
    assert refreshed.source_system == "diverged-source"
