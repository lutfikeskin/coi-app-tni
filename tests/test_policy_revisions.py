"""Tests for the Milestone 3 policy revision application service."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from types import MappingProxyType, SimpleNamespace

from core.application.dto.policy_revisions import PolicyRevisionDetail
from core.application.errors import (
    ApplicationValidationError,
    CanonicalNoOpError,
    ConflictError,
    ResourceNotFoundError,
)
from core.application.policy_revisions import (
    PolicyRevisionService,
    _is_revision_number_conflict,
)
from core.audit import AuditActor
from core.canonical_policy import (
    SNAPSHOT_VERSION,
    canonical_snapshot_hash,
    snapshot_from_draft,
    draft_from_normalized_payload,
)
from core.database import Base, PolicyMaster, PolicyRevision, PolicyTerm, get_session
from core.platform import AppRuntime, RuntimeSettings
from core.platform.unit_of_work import UnitOfWork


VALID_VIN = "1HGCM82633A004352"


@pytest.fixture
def engine():
    engine = sa.create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(engine):
    session = get_session(engine)
    yield session
    session.close()


@pytest.fixture
def fk_engine(tmp_path):
    """SQLite engine with foreign-key enforcement enabled."""

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'fk.db'}")

    @sa.event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _policy_facts(**overrides):
    payload = {
        "policy_number": "ABC-1001",
        "carrier_name": "Acme Mutual",
        "insured_name": "Pat Insured",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "premium_amount": "1500.00",
        "premium_currency": "usd",
    }
    payload.update(overrides)
    return payload


def _payload(**overrides):
    payload = {
        "tenant_id": 7,
        "source": {
            "source_kind": "document",
            "source_system": "extraction",
            "occurred_at": "2026-04-01T12:00:00",
            "actor_user_id": 9,
            "correlation_id": "corr-1",
        },
        "policy": _policy_facts(),
        "vehicles": [{"year": 2020, "make": "Honda", "vin": VALID_VIN}],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }
    payload.update(overrides)
    return payload


def _snapshot(**overrides):
    return snapshot_from_draft(draft_from_normalized_payload(_payload(**overrides)))


def _make_term(session, *, tenant_id: int = 7) -> PolicyTerm:
    master = PolicyMaster(
        tenant_id=tenant_id,
        carrier_name="Carrier",
        policy_number_raw=f"PM-{tenant_id}",
        policy_number_normalized=f"PM{tenant_id}",
        lob_code="commercial_auto",
    )
    session.add(master)
    session.flush()
    term = PolicyTerm(tenant_id=tenant_id, policy_master_id=master.id, term_sequence=1)
    session.add(term)
    session.flush()
    return term


_DEFAULT_ACTOR = AuditActor(user_id=9, email="operator@example.com")


def _service(session) -> PolicyRevisionService:
    """Service bound to the trusted operator matching fixture snapshots."""

    return PolicyRevisionService(session, actor=_DEFAULT_ACTOR)


def _revision_count(db_session) -> int:
    return int(db_session.query(PolicyRevision).count())


def test_first_revision_is_number_one_without_predecessor(db_session):
    term = _make_term(db_session)

    detail = _service(db_session).create_revision(
        tenant_id=term.tenant_id,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    assert isinstance(detail, PolicyRevisionDetail)
    assert detail.revision_number == 1
    assert detail.previous_revision_id is None
    assert detail.snapshot_schema_version == SNAPSHOT_VERSION
    assert detail.content_hash == canonical_snapshot_hash(_snapshot())
    assert detail.change_kind == "initial"
    assert detail.source_kind == "document"
    assert detail.source_system == "extraction"
    assert detail.actor_user_id == 9
    assert detail.source_correlation_id == "corr-1"
    # No document/extraction provenance was declared, so none is stored.
    stored = db_session.query(PolicyRevision).one()
    assert stored.source_document_id is None
    assert stored.source_extraction_run_id is None


def test_subsequent_revisions_auto_link_and_increment(db_session):
    term = _make_term(db_session)
    service = _service(db_session)

    first = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    changed = _snapshot(policy=_policy_facts(insured_name="Updated Insured"))
    second = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=changed,
        change_kind="endorsement",
    )

    assert first.revision_number == 1
    assert second.revision_number == 2
    assert second.previous_revision_id == first.id
    listed = service.list_revisions(tenant_id=7, policy_term_id=term.id)
    assert [item.revision_number for item in listed] == [1, 2]


def test_explicit_latest_predecessor_accepted(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    first = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    changed = _snapshot(policy=_policy_facts(carrier_name="New Carrier"))

    second = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=changed,
        change_kind="endorsement",
        previous_revision_id=first.id,
    )

    assert second.previous_revision_id == first.id


def test_stale_explicit_predecessor_rejected(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    first = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(policy=_policy_facts(insured_name="Second State")),
        change_kind="endorsement",
    )

    with pytest.raises(ConflictError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(policy=_policy_facts(insured_name="Third State")),
            change_kind="endorsement",
            previous_revision_id=first.id,
        )


def test_cross_term_explicit_predecessor_rejected(db_session):
    term_a = _make_term(db_session)
    other_master = PolicyMaster(
        tenant_id=7,
        carrier_name="Carrier",
        policy_number_raw="PM-OTHER",
        policy_number_normalized="PMOTHER",
        lob_code="commercial_auto",
    )
    db_session.add(other_master)
    db_session.flush()
    term_b = PolicyTerm(
        tenant_id=7, policy_master_id=other_master.id, term_sequence=1
    )
    db_session.add(term_b)
    db_session.flush()

    service = _service(db_session)
    latest_b = service.create_revision(
        tenant_id=7,
        policy_term_id=term_b.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    with pytest.raises(ConflictError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term_a.id,
            snapshot=_snapshot(),
            change_kind="initial",
            previous_revision_id=latest_b.id,
        )
    assert _revision_count_for(db_session, term_a.id) == 0


def _revision_count_for(db_session, term_id: int) -> int:
    return int(
        db_session.query(PolicyRevision)
        .filter_by(policy_term_id=term_id)
        .count()
    )


def test_unknown_or_cross_tenant_term_treated_as_absent(db_session):
    term = _make_term(db_session, tenant_id=8)

    # Snapshot tenant matches the trusted tenant_id, but the term belongs to
    # another tenant: it must be indistinguishable from a missing term.
    with pytest.raises(ResourceNotFoundError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="initial",
        )


def test_snapshot_tenant_mismatch_rejected(db_session):
    term = _make_term(db_session, tenant_id=7)
    other_tenant = dict(_payload(), tenant_id=8)

    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(
                draft_from_normalized_payload(other_tenant)
            ),
            change_kind="initial",
        )


def test_non_snapshot_input_rejected(db_session):
    term = _make_term(db_session)

    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot={"version": SNAPSHOT_VERSION},  # type: ignore[arg-type]
            change_kind="initial",
        )


def test_empty_change_kind_rejected(db_session):
    term = _make_term(db_session)

    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="   ",
        )


def test_identical_content_is_noop_without_new_row(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    before = _revision_count(db_session)

    with pytest.raises(CanonicalNoOpError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="re-extraction",
        )

    assert _revision_count(db_session) == before == 1


def test_provenance_only_change_remains_noop(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    provenance_only = dict(
        _payload(),
        source={
            "source_kind": "manual",
            "source_system": "web",
            "occurred_at": "2026-05-01T09:00:00",
            "actor_user_id": 9,
            "correlation_id": "corr-different",
        },
    )

    with pytest.raises(CanonicalNoOpError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(
                draft_from_normalized_payload(provenance_only)
            ),
            change_kind="manual_edit",
        )
    assert _revision_count(db_session) == 1


def test_content_change_after_historical_same_hash_creates_revision(db_session):
    """A→B→A revert is legitimate history, not a no-op."""

    term = _make_term(db_session)
    service = _service(db_session)
    original = _snapshot()
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=original,
        change_kind="initial",
    )
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(policy=_policy_facts(insured_name="Changed")),
        change_kind="endorsement",
    )

    reverted = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=original,
        change_kind="correction",
    )

    assert reverted.revision_number == 3
    assert reverted.content_hash == canonical_snapshot_hash(original)


def test_hash_collision_on_latest_is_conflict_not_equality(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    candidate = _snapshot(policy=_policy_facts(insured_name="Different Content"))
    candidate_hash = canonical_snapshot_hash(candidate)
    # Fabricate the collision on the stored latest row.
    latest = (
        db_session.query(PolicyRevision)
        .filter_by(policy_term_id=term.id)
        .one()
    )
    latest.content_hash = candidate_hash
    db_session.flush()
    count_before = _revision_count(db_session)

    with pytest.raises(ConflictError, match="collides"):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=candidate,
            change_kind="endorsement",
        )
    assert _revision_count(db_session) == count_before


def test_get_revision_is_tenant_scoped(db_session):
    term = _make_term(db_session)
    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    assert _service(db_session).get_revision(
        tenant_id=7, revision_id=detail.id
    ) is not None
    # Another tenant cannot distinguish this revision from a missing one.
    assert (
        _service(db_session).get_revision(tenant_id=8, revision_id=detail.id)
        is None
    )
    assert (
        _service(db_session).get_revision(tenant_id=7, revision_id=999999)
        is None
    )


def test_list_revisions_is_tenant_scoped(db_session):
    term = _make_term(db_session, tenant_id=7)
    _make_term(db_session, tenant_id=8)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    other_tenant_payload = dict(_payload(), tenant_id=8)
    service.create_revision(
        tenant_id=8,
        policy_term_id=_other_term_id(db_session, tenant_id=8),
        snapshot=snapshot_from_draft(
            draft_from_normalized_payload(other_tenant_payload)
        ),
        change_kind="initial",
    )

    assert len(service.list_revisions(tenant_id=7, policy_term_id=term.id)) == 1
    assert len(service.list_revisions(tenant_id=9, policy_term_id=term.id)) == 0


def _other_term_id(db_session, *, tenant_id: int) -> int:
    row = (
        db_session.query(PolicyTerm)
        .filter_by(tenant_id=tenant_id)
        .order_by(PolicyTerm.id.desc())
        .first()
    )
    return int(row.id)


def test_caller_commit_persists_flushed_revision(tmp_path):
    db_path = tmp_path / "commit.db"
    engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings())

    with UnitOfWork(runtime.engine) as uow:
        master = PolicyMaster(
            tenant_id=7,
            carrier_name="Carrier",
            policy_number_raw="UOW-1",
            policy_number_normalized="UOW1",
            lob_code="commercial_auto",
        )
        uow.session.add(master)
        uow.session.flush()
        term = PolicyTerm(
            tenant_id=7, policy_master_id=master.id, term_sequence=1
        )
        uow.session.add(term)
        uow.session.flush()
        runtime.policy_revisions(uow.session, actor=_DEFAULT_ACTOR).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="initial",
        )
        uow.commit()
    engine.dispose()

    check_engine = sa.create_engine(f"sqlite:///{db_path}")
    try:
        with check_engine.connect() as connection:
            count = connection.execute(
                sa.text("SELECT count(*) FROM policy_revisions")
            ).scalar_one()
        assert count == 1
    finally:
        check_engine.dispose()


def test_trusted_actor_attribution_is_persisted(db_session):
    term = _make_term(db_session)

    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    assert detail.actor_user_id == 9


def test_forged_snapshot_actor_rejected_against_trusted_actor(db_session):
    term = _make_term(db_session)

    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            # Snapshot claims attribution to another existing user.
            snapshot=_snapshot(
                source={
                    "source_kind": "manual",
                    "source_system": "web",
                    "actor_user_id": 42,
                }
            ),
            change_kind="manual_edit",
        )
    assert _revision_count(db_session) == 0


def test_snapshot_actor_without_trusted_actor_rejected(db_session):
    term = _make_term(db_session)

    with pytest.raises(ApplicationValidationError):
        PolicyRevisionService(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="initial",
        )
    assert _revision_count(db_session) == 0


def test_no_trusted_actor_records_null_actor(db_session):
    term = _make_term(db_session)
    anonymous_payload = dict(
        _payload(),
        source={"source_kind": "import", "source_system": "migration"},
    )

    detail = PolicyRevisionService(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=snapshot_from_draft(
            draft_from_normalized_payload(anonymous_payload)
        ),
        change_kind="backfill",
    )

    assert detail.actor_user_id is None


def _fake_integrity_error(message: str, constraint_name: str | None):
    """Mimic SQLite (message-only) and PostgreSQL (diag) integrity errors."""

    class _FakeOrig(Exception):
        def __init__(self) -> None:
            super().__init__(message)
            if constraint_name is not None:
                self.diag = SimpleNamespace(constraint_name=constraint_name)
            else:
                self.diag = None

    return IntegrityError("statement", {}, _FakeOrig())


def test_only_revision_number_constraint_maps_to_conflict():
    pg_conflict = _fake_integrity_error(
        "duplicate key",
        "uq_policy_revisions_revision_number",
    )
    assert _is_revision_number_conflict(pg_conflict) is True

    pg_fk = _fake_integrity_error(
        "foreign key", "fk_policy_revisions_actor_user"
    )
    assert _is_revision_number_conflict(pg_fk) is False

    sqlite_conflict = _fake_integrity_error(
        "UNIQUE constraint failed: policy_revisions.tenant_id, "
        "policy_revisions.policy_term_id, "
        "policy_revisions.revision_number",
        None,
    )
    assert _is_revision_number_conflict(sqlite_conflict) is True

    sqlite_fk = _fake_integrity_error(
        "FOREIGN KEY constraint failed", None
    )
    assert _is_revision_number_conflict(sqlite_fk) is False


def test_non_number_integrity_failure_is_not_masked_as_conflict(fk_engine):
    session = get_session(fk_engine)
    try:
        term = _make_term(session)
        # Trusted actor id absent from app_users triggers an actor
        # foreign-key violation at flush; it must surface unmasked. The
        # snapshot claims no actor so attribution passes validation and the
        # failure happens at the database boundary.
        anonymous_payload = dict(
            _payload(),
            source={"source_kind": "import", "source_system": "migration"},
        )
        with pytest.raises(IntegrityError) as excinfo:
            PolicyRevisionService(
                session,
                actor=AuditActor(user_id=987654, email="ghost@example.com"),
            ).create_revision(
                tenant_id=7,
                policy_term_id=term.id,
                snapshot=snapshot_from_draft(
                    draft_from_normalized_payload(anonymous_payload)
                ),
                change_kind="initial",
            )
        # ConflictError does not derive from IntegrityError, so surfacing
        # IntegrityError proves the failure was not masked.
        assert _is_revision_number_conflict(excinfo.value) is False
    finally:
        session.close()


def test_schema_version_mismatch_prevents_noop(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    # Same content bytes under a different stored schema version label.
    latest = (
        db_session.query(PolicyRevision)
        .filter_by(policy_term_id=term.id)
        .one()
    )
    latest.snapshot_schema_version = "legacy-snapshot/v0"
    db_session.flush()

    detail = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="version_upgrade",
    )

    assert detail.revision_number == 2
    assert _revision_count(db_session) == 2


def test_read_snapshot_is_deeply_immutable_and_detached(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    created = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    detail = service.get_revision(tenant_id=7, revision_id=created.id)
    assert detail is not None
    snapshot = detail.canonical_snapshot
    assert isinstance(snapshot, MappingProxyType)
    with pytest.raises(TypeError):
        snapshot["policy"] = {}  # type: ignore[index]
    # Nested containers are immutable too.
    with pytest.raises(TypeError):
        snapshot["vehicles"][0]["vin"] = "TAMPERED"  # type: ignore[index]
    assert isinstance(snapshot["vehicles"], tuple)

    # Mutating the returned value cannot leak into the persistent row.
    stored = (
        db_session.query(PolicyRevision)
        .filter_by(policy_term_id=term.id)
        .one()
    )
    stored_vin = stored.canonical_snapshot["vehicles"][0]["vin"]
    assert stored_vin == VALID_VIN


def test_caller_rollback_discards_flushed_revision():
    engine = sa.create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings())
    try:
        with UnitOfWork(runtime.engine) as uow:
            master = PolicyMaster(
                tenant_id=7,
                carrier_name="Carrier",
                policy_number_raw="UOW-2",
                policy_number_normalized="UOW2",
                lob_code="commercial_auto",
            )
            uow.session.add(master)
            uow.session.flush()
            term = PolicyTerm(
                tenant_id=7, policy_master_id=master.id, term_sequence=1
            )
            uow.session.add(term)
            uow.session.flush()
            runtime.policy_revisions(uow.session, actor=_DEFAULT_ACTOR).create_revision(
                tenant_id=7,
                policy_term_id=term.id,
                snapshot=_snapshot(),
                change_kind="initial",
            )
            uow.rollback()

            assert int(uow.session.query(PolicyRevision).count()) == 0
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Milestone 4: revision provenance (change rows, changed paths, source links)
# ---------------------------------------------------------------------------

from core.database import Document, DocumentLink, ExtractionRun, PolicyRevisionChange


def _make_document(session, term, *, tenant_id: int = 7, sha256: str | None = None):
    document = Document(
        tenant_id=tenant_id,
        sha256=sha256 or ("b" * 64),
        document_type="declaration",
        policy_term_id=term.id,
    )
    session.add(document)
    session.flush()
    return document


def _make_run(
    session,
    document,
    *,
    tenant_id: int = 7,
    correlation_id: str = "run-1",
    sha256: str | None = None,
):
    run = ExtractionRun(
        tenant_id=tenant_id,
        correlation_id=correlation_id,
        document_sha256=sha256 or document.sha256,
        status="completed",
        document_id=document.id,
    )
    session.add(run)
    session.flush()
    return run


def test_revision_one_gets_null_predecessor_change_row(db_session):
    term = _make_term(db_session)

    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    assert detail.changed_paths == ("$",)
    assert dict(detail.change_summary) == {
        "initial": True,
        "changed_path_count": 1,
    }
    change = db_session.query(PolicyRevisionChange).one()
    assert change.from_revision_id is None
    assert change.to_revision_id == detail.id
    assert change.tenant_id == 7
    assert change.policy_term_id == term.id
    assert change.changed_paths == ["$"]


def test_scalar_change_derives_stable_section_path(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    detail = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(policy=_policy_facts(insured_name="Updated Name")),
        change_kind="endorsement",
    )

    assert detail.changed_paths == ("named_insured.insured_name",)
    assert dict(detail.change_summary) == {
        "initial": False,
        "changed_path_count": 1,
    }


def test_collection_change_is_atomic_path_without_index_diffing(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    base_vehicles = [
        {"year": 2020, "make": "Honda", "vin": VALID_VIN},
        {"year": 2019, "make": "Ford", "vin": VALID_VIN},
    ]
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(vehicles=base_vehicles),
        change_kind="initial",
    )
    # Reordering an equal collection must not report a change at all.
    reordered = snapshot_from_draft(
        draft_from_normalized_payload(
            dict(_payload(), vehicles=list(reversed(base_vehicles)))
        )
    )
    with pytest.raises(CanonicalNoOpError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=reordered,
            change_kind="reorder",
        )

    detail = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(
            vehicles=base_vehicles + [{"year": 2021, "make": "Toyota", "vin": VALID_VIN}]
        ),
        change_kind="endorsement",
    )

    assert "vehicles" in detail.changed_paths
    assert not any(path.startswith("vehicles.") for path in detail.changed_paths)


def test_product_extensions_change_is_atomic_path(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    detail = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(product_extensions={"commercial_auto.fleet_size": 12}),
        change_kind="endorsement",
    )

    assert detail.changed_paths == ("product_extensions",)


def test_read_detail_metadata_is_detached_and_immutable(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    created = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    detail = service.get_revision(tenant_id=7, revision_id=created.id)
    assert isinstance(detail.changed_paths, tuple)
    with pytest.raises(TypeError):
        detail.changed_paths[0] = "$tampered"  # type: ignore[index]
    assert isinstance(detail.change_summary, MappingProxyType)
    with pytest.raises(TypeError):
        detail.change_summary["initial"] = False  # type: ignore[index]


def test_valid_document_and_run_provenance_persisted_with_link(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term)
    run = _make_run(db_session, document)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
        ),
    )
    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
        change_kind="initial",
    )

    stored = db_session.query(PolicyRevision).one()
    assert stored.source_document_id == document.id
    assert stored.source_extraction_run_id == run.id
    link = db_session.query(DocumentLink).one()
    assert link.document_id == document.id
    assert link.policy_revision_id == detail.id
    assert link.tenant_id == 7
    assert link.link_role == "source"
    assert detail.source_document_id == document.id
    assert detail.source_extraction_run_id == run.id


def test_document_derived_from_run_when_declared_id_omitted(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term)
    run = _make_run(db_session, document)

    payload = dict(
        _payload(),
        source=dict(_payload()["source"], extraction_run_id=run.id),
    )
    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
        change_kind="initial",
    )

    stored = db_session.query(PolicyRevision).one()
    assert stored.source_document_id == document.id
    assert stored.source_extraction_run_id == run.id


def test_mismatched_declared_document_vs_run_rejected(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term)
    other_document = _make_document(db_session, term)
    run = _make_run(db_session, document)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=other_document.id,
            extraction_run_id=run.id,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )
    assert _revision_count(db_session) == 0
    assert db_session.query(PolicyRevisionChange).count() == 0
    assert db_session.query(DocumentLink).count() == 0


def test_missing_run_treated_as_absent(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=999999,
        ),
    )
    with pytest.raises(ResourceNotFoundError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )
    assert _revision_count(db_session) == 0


def test_cross_tenant_document_and_run_treated_as_absent(db_session):
    """A foreign-tenant document/run pair is indistinguishable from missing."""

    term = _make_term(db_session)
    other_master = PolicyMaster(
        tenant_id=8,
        carrier_name="Carrier",
        policy_number_raw="PM-8",
        policy_number_normalized="PM8",
        lob_code="commercial_auto",
    )
    db_session.add(other_master)
    db_session.flush()
    other_term = PolicyTerm(
        tenant_id=8, policy_master_id=other_master.id, term_sequence=1
    )
    db_session.add(other_term)
    db_session.flush()
    foreign_document = _make_document(db_session, other_term, tenant_id=8)
    foreign_run = _make_run(
        db_session, foreign_document, tenant_id=8, correlation_id="run-8"
    )

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=foreign_document.id,
            extraction_run_id=foreign_run.id,
        ),
    )
    with pytest.raises(ResourceNotFoundError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )
    assert _revision_count(db_session) == 0


def test_document_of_wrong_term_rejected(db_session):
    term_a = _make_term(db_session)
    other_master = PolicyMaster(
        tenant_id=7,
        carrier_name="Carrier",
        policy_number_raw="PM-B2",
        policy_number_normalized="PMB2",
        lob_code="commercial_auto",
    )
    db_session.add(other_master)
    db_session.flush()
    term_b = PolicyTerm(
        tenant_id=7, policy_master_id=other_master.id, term_sequence=1
    )
    db_session.add(term_b)
    db_session.flush()
    # Same tenant, different term.
    wrong_term_document = _make_document(db_session, term_b)

    payload = dict(
        _payload(),
        source=dict(_payload()["source"], document_id=wrong_term_document.id),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term_a.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )
    assert _revision_count(db_session) == 0


def test_hash_mismatch_against_document_rejected(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term, sha256="c" * 64)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            source_document_sha256="d" * 64,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )


def test_hash_mismatch_between_declaration_and_run_rejected(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term, sha256="c" * 64)
    run = _make_run(db_session, document, sha256="e" * 64)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
            source_document_sha256="c" * 64,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )


def test_conflicting_stored_hashes_rejected_without_declaration(db_session):
    """Hash agreement holds even when the caller declares no hash."""

    term = _make_term(db_session)
    document = _make_document(db_session, term, sha256="c" * 64)
    run = _make_run(db_session, document, sha256="d" * 64)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
            # No declared source_document_sha256: stored hashes must still
            # agree before provenance can be persisted.
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )

    assert _revision_count(db_session) == 0
    assert db_session.query(PolicyRevisionChange).count() == 0
    assert db_session.query(DocumentLink).count() == 0


def test_matching_stored_hashes_accepted_without_declaration(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term, sha256="c" * 64)
    run = _make_run(db_session, document, sha256="c" * 64)

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
        ),
    )
    detail = _service(db_session).create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
        change_kind="initial",
    )
    assert detail.source_document_id == document.id
    assert detail.source_extraction_run_id == run.id


def test_empty_document_stored_hash_rejected_with_no_rows(db_session):
    """An empty stored document hash is missing data, not agreement."""

    term = _make_term(db_session)
    document = _make_document(db_session, term)
    document.sha256 = ""
    run = _make_run(db_session, document)
    run.document_sha256 = ""
    db_session.flush()

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )

    assert _revision_count(db_session) == 0
    assert db_session.query(PolicyRevisionChange).count() == 0
    assert db_session.query(DocumentLink).count() == 0


def test_empty_run_stored_hash_rejected_with_no_rows(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term, sha256="c" * 64)
    run = _make_run(db_session, document)
    run.document_sha256 = ""
    db_session.flush()

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )

    assert _revision_count(db_session) == 0
    assert db_session.query(PolicyRevisionChange).count() == 0
    assert db_session.query(DocumentLink).count() == 0


def test_empty_and_unequal_stored_hashes_rejected_with_no_rows(db_session):
    term = _make_term(db_session)
    document = _make_document(db_session, term)
    document.sha256 = ""
    run = _make_run(db_session, document, sha256="d" * 64)
    db_session.flush()

    payload = dict(
        _payload(),
        source=dict(
            _payload()["source"],
            document_id=document.id,
            extraction_run_id=run.id,
        ),
    )
    with pytest.raises(ApplicationValidationError):
        _service(db_session).create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=snapshot_from_draft(draft_from_normalized_payload(payload)),
            change_kind="initial",
        )

    assert _revision_count(db_session) == 0
    assert db_session.query(PolicyRevisionChange).count() == 0
    assert db_session.query(DocumentLink).count() == 0


def test_canonical_noop_creates_no_provenance_rows(db_session):
    term = _make_term(db_session)
    service = _service(db_session)
    service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )

    with pytest.raises(CanonicalNoOpError):
        service.create_revision(
            tenant_id=7,
            policy_term_id=term.id,
            snapshot=_snapshot(),
            change_kind="re-extraction",
        )

    assert db_session.query(PolicyRevisionChange).count() == 1
    assert db_session.query(DocumentLink).count() == 0


def test_caller_rollback_discards_revision_change_and_link_together():
    engine = sa.create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings())
    try:
        with UnitOfWork(runtime.engine) as uow:
            master = PolicyMaster(
                tenant_id=7,
                carrier_name="Carrier",
                policy_number_raw="UOW-3",
                policy_number_normalized="UOW3",
                lob_code="commercial_auto",
            )
            uow.session.add(master)
            uow.session.flush()
            term = PolicyTerm(
                tenant_id=7, policy_master_id=master.id, term_sequence=1
            )
            uow.session.add(term)
            uow.session.flush()
            document = Document(
                tenant_id=7,
                sha256="f" * 64,
                document_type="declaration",
                policy_term_id=term.id,
            )
            uow.session.add(document)
            uow.session.flush()
            payload = dict(
                _payload(),
                source=dict(_payload()["source"], document_id=document.id),
            )
            runtime.policy_revisions(
                uow.session, actor=_DEFAULT_ACTOR
            ).create_revision(
                tenant_id=7,
                policy_term_id=term.id,
                snapshot=snapshot_from_draft(
                    draft_from_normalized_payload(payload)
                ),
                change_kind="initial",
            )
            uow.rollback()

            assert int(uow.session.query(PolicyRevision).count()) == 0
            assert int(uow.session.query(PolicyRevisionChange).count()) == 0
            assert int(uow.session.query(DocumentLink).count()) == 0
    finally:
        engine.dispose()


def test_pre_m4_revision_reads_with_empty_provenance_metadata(db_session):
    """Existing M3 rows without change rows keep working after M4."""

    term = _make_term(db_session)
    service = _service(db_session)
    created = service.create_revision(
        tenant_id=7,
        policy_term_id=term.id,
        snapshot=_snapshot(),
        change_kind="initial",
    )
    # Simulate a historical M3 row: strip its M4 metadata.
    db_session.query(PolicyRevisionChange).delete()
    db_session.flush()

    detail = service.get_revision(tenant_id=7, revision_id=created.id)
    assert detail is not None
    assert detail.changed_paths == ()
    assert dict(detail.change_summary) == {}
    assert detail.source_document_id is None
