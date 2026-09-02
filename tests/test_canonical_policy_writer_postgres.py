"""Disposable PostgreSQL coverage for the M6 canonical writer.

Exercises real ``FOR UPDATE`` term locks, composite revision FKs, and
all-or-nothing rollback. Skipped unless DATABASE_URL/POSTGRES_ADMIN_URL
point at a disposable server (see tests/conftest.py).
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from core.application.canonical_policy_writer import UnsuccessfulProjectionError
from core.application.errors import ApplicationValidationError
from core.application.identity_service import ReviewIdentityDecision
from core.application.policy_review import PolicyReviewService
from core.application.policy_revisions import PolicyRevisionService
from core.platform.unit_of_work import UnitOfWork
from core.database import (
    AdditionalInterest,
    AppEvent,
    AuditEvent,
    Coverage,
    Document,
    Driver,
    ExtractedField,
    Policy,
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
    PolicyTransaction,
    Vehicle,
)
from core.history_model import PolicyHistory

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


def _payload(policy_number: str, **policy_overrides) -> dict:
    policy = {
        "policy_number": policy_number,
        "carrier_name": "Writer PG Carrier",
        "insured_name": "Writer PG LLC",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "premium": "$1,000",
    }
    policy.update(policy_overrides)
    return {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
        },
        "policy": policy,
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }


def test_reviewed_create_locks_term_and_writes_revision_on_postgres(pg_session):
    result = PolicyReviewService(pg_session).save_reviewed(_payload("PG-WRITER-1"))
    policy = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-1").one()
    revision = pg_session.query(PolicyRevision).one()

    assert result.success is True
    assert revision.revision_number == 1
    assert revision.policy_term_id == policy.policy_term_id
    assert revision.tenant_id == policy.policy_term.tenant_id
    locked = (
        pg_session.query(PolicyTerm)
        .filter_by(id=policy.policy_term_id)
        .with_for_update()
        .one()
    )
    assert locked.id == policy.policy_term_id


def test_equivalence_failure_rolls_back_projection_and_revision_on_postgres(pg_session):
    review = PolicyReviewService(pg_session)
    assert review.save_reviewed(_payload("PG-WRITER-RB")).success is True
    policy = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-RB").one()
    document_count = pg_session.query(Document).filter_by(policy_id=policy.id).count()
    field_count = (
        pg_session.query(ExtractedField)
        .join(Document)
        .filter(Document.policy_id == policy.id)
        .count()
    )
    history_count = pg_session.query(PolicyHistory).filter_by(policy_id=policy.id).count()
    txn_count = pg_session.query(PolicyTransaction).filter_by(
        policy_term_id=policy.policy_term_id
    ).count()
    revision_count = pg_session.query(PolicyRevision).count()

    from core.application.canonical_policy_writer import CanonicalPolicyWriter
    from core.canonical_policy import SOURCE_KIND_DOCUMENT, draft_from_normalized_payload

    draft = draft_from_normalized_payload(
        {
            "tenant_id": int(policy.policy_term.tenant_id),
            "source": {"source_kind": SOURCE_KIND_DOCUMENT, "source_system": "extraction"},
            "policy": _payload("PG-WRITER-RB", premium="$3,000")["policy"],
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )

    def persist_mismatch(_canonical_projection):
        from core.application.canonical_policy_writer import CanonicalProjectionResult
        from core.application.policy_persistence import PolicyPersistenceService

        success, message = PolicyPersistenceService(pg_session).save_policy_from_extraction(
            _payload("PG-WRITER-RB", premium="$4,000"),
            commit=False,
        )
        pg_session.refresh(policy)
        return CanonicalProjectionResult(
            success=success, message=message, policy=policy, document=None
        )

    with pytest.raises(ApplicationValidationError, match="not canonically equivalent"):
        CanonicalPolicyWriter(pg_session).write(
            draft,
            persist_mismatch,
            policy_term_id=int(policy.policy_term_id),
            existing_policy=policy,
        )

    pg_session.rollback()
    pg_session.expire_all()
    refreshed = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-RB").one()
    assert refreshed.premium == "$1,000"
    assert pg_session.query(PolicyRevision).count() == revision_count
    assert pg_session.query(PolicyRevisionChange).count() == revision_count
    assert pg_session.query(Document).filter_by(policy_id=refreshed.id).count() == document_count
    assert (
        pg_session.query(ExtractedField)
        .join(Document)
        .filter(Document.policy_id == refreshed.id)
        .count()
        == field_count
    )
    assert pg_session.query(PolicyHistory).filter_by(policy_id=refreshed.id).count() == history_count
    assert (
        pg_session.query(PolicyTransaction)
        .filter_by(policy_term_id=refreshed.policy_term_id)
        .count()
        == txn_count
    )


def test_revision_foreign_keys_stay_on_locked_term_on_postgres(pg_session):
    PolicyReviewService(pg_session).save_reviewed(_payload("PG-WRITER-FK"))
    policy = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-FK").one()
    revision = pg_session.query(PolicyRevision).one()
    change = pg_session.query(PolicyRevisionChange).one()

    assert revision.tenant_id == policy.policy_term.tenant_id
    assert revision.policy_term_id == policy.policy_term_id
    assert change.tenant_id == revision.tenant_id
    assert change.policy_term_id == revision.policy_term_id
    assert change.to_revision_id == revision.id
    if revision.source_document_id is not None:
        document = pg_session.get(Document, revision.source_document_id)
        assert document is not None
        assert document.tenant_id == revision.tenant_id
        assert document.policy_term_id == revision.policy_term_id


def _pg_mutation_counts(session):
    return {
        "policies": session.query(Policy).count(),
        "masters": session.query(PolicyMaster).count(),
        "terms": session.query(PolicyTerm).count(),
        "revisions": session.query(PolicyRevision).count(),
        "changes": session.query(PolicyRevisionChange).count(),
        "history": session.query(PolicyHistory).count(),
        "documents": session.query(Document).count(),
        "extracted_fields": session.query(ExtractedField).count(),
        "transactions": session.query(PolicyTransaction).count(),
        "vehicles": session.query(Vehicle).count(),
        "drivers": session.query(Driver).count(),
        "coverages": session.query(Coverage).count(),
        "additional_interests": session.query(AdditionalInterest).count(),
        "audit": session.query(AuditEvent).count(),
        "telemetry": session.query(AppEvent).count(),
    }


def test_unsuccessful_update_rolls_back_projection_on_postgres(pg_session):
    review = PolicyReviewService(pg_session)
    assert review.save_reviewed(_payload("PG-WRITER-SOFT-UPD")).success is True
    policy = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-SOFT-UPD").one()
    before = _pg_mutation_counts(pg_session)
    before_premium = policy.premium

    result = review.save_reviewed(
        _payload("PG-WRITER-SOFT-UPD", premium="$9,999"),
        has_existing_policy=True,
        review_identity=ReviewIdentityDecision(confirm_customer_id=999_999),
        commit=True,
    )

    pg_session.expire_all()
    refreshed = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-SOFT-UPD").one()
    assert result.success is False
    assert refreshed.premium == before_premium
    assert pg_session.query(PolicyRevision).one().revision_number == 1
    assert _pg_mutation_counts(pg_session) == before


def test_unsuccessful_create_rolls_back_lifecycle_on_postgres(pg_session):
    before = _pg_mutation_counts(pg_session)

    result = PolicyReviewService(pg_session).save_reviewed(
        _payload("PG-WRITER-SOFT-CREATE"),
        review_identity=ReviewIdentityDecision(confirm_customer_id=999_999),
        commit=True,
    )

    pg_session.expire_all()
    assert result.success is False
    assert pg_session.query(Policy).count() == 0
    assert pg_session.query(PolicyMaster).count() == 0
    assert pg_session.query(PolicyTerm).count() == 0
    assert pg_session.query(PolicyRevision).count() == 0
    assert _pg_mutation_counts(pg_session) == before


def test_late_revision_failure_commits_no_observability_on_postgres(pg_session, monkeypatch):
    review = PolicyReviewService(pg_session)
    assert review.save_reviewed(_payload("PG-WRITER-REVFAIL")).success is True
    before = _pg_mutation_counts(pg_session)

    def boom(*args, **kwargs):
        raise RuntimeError("revision exploded")

    monkeypatch.setattr(PolicyRevisionService, "create_revision", boom)
    with pytest.raises(RuntimeError, match="revision exploded"):
        review.save_reviewed(
            _payload("PG-WRITER-REVFAIL", premium="$2,000"),
            has_existing_policy=True,
        )

    pg_session.expire_all()
    refreshed = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-REVFAIL").one()
    assert refreshed.premium == "$1,000"
    assert _pg_mutation_counts(pg_session) == before
    assert pg_session.query(AppEvent).filter_by(event_name="policy_save_failed").count() == 0
    assert pg_session.query(AuditEvent).filter_by(action="policy.save.failed").count() == 0


def test_reviewed_duplicate_create_leaves_all_tables_unchanged_on_postgres(pg_session):
    review = PolicyReviewService(pg_session)
    assert review.save_reviewed(_payload("PG-WRITER-DUP")).success is True
    before = _pg_mutation_counts(pg_session)

    result = review.save_reviewed(
        _payload("PG-WRITER-DUP", premium="$2,000"),
        has_existing_policy=True,
        duplicate_action="create_new",
        commit=True,
    )

    pg_session.expire_all()
    refreshed = pg_session.query(Policy).filter_by(policy_number="PG-WRITER-DUP").one()
    assert result.success is False
    assert "Cannot create a new policy" in result.message
    assert refreshed.premium == "$1,000"
    assert _pg_mutation_counts(pg_session) == before
    assert pg_session.query(AppEvent).filter_by(
        event_name="policy_save_skipped_duplicate"
    ).count() == 0
    assert pg_session.query(AuditEvent).filter_by(
        action="policy.save_skipped_duplicate"
    ).count() == 0


def test_reviewed_duplicate_create_commit_false_cannot_commit_via_uow_on_postgres(pg_session):
    review = PolicyReviewService(pg_session)
    assert review.save_reviewed(_payload("PG-WRITER-DUP-UOW")).success is True
    before = _pg_mutation_counts(pg_session)
    engine = pg_session.get_bind()

    with UnitOfWork(engine) as uow:
        with pytest.raises(UnsuccessfulProjectionError, match="Cannot create a new policy"):
            PolicyReviewService(uow.session).save_reviewed(
                _payload("PG-WRITER-DUP-UOW", premium="$2,000"),
                has_existing_policy=True,
                duplicate_action="create_new",
                commit=False,
            )
        uow.commit()

    pg_session.expire_all()
    assert pg_session.query(Policy).filter_by(policy_number="PG-WRITER-DUP-UOW").one().premium == "$1,000"
    assert _pg_mutation_counts(pg_session) == before
