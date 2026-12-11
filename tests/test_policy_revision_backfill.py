"""Tests for the Milestone 5 PolicyRevision #1 backfill service and CLI."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError

from core.application import policy_revision_backfill as backfill_module
from core.application.errors import CanonicalNoOpError
from core.application.policy_revision_backfill import (
    BACKFILL_CHANGE_KIND,
    BACKFILL_SOURCE_SYSTEM,
    PolicyRevisionBackfillService,
    RevisionBackfillReport,
)
from core.application.policy_revisions import PolicyRevisionService
from core.audit import AuditActor
from core.canonical_policy import (
    SNAPSHOT_VERSION,
    SOURCE_KIND_IMPORT,
    SourceProvenance,
    canonical_snapshot_bytes,
    canonical_snapshot_hash,
    snapshot_from_policy_projection,
)
from core.database import (
    Base,
    DocumentLink,
    Policy,
    PolicyHistory,
    PolicyMaster,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
    get_session,
)

VALID_VIN = "1HGCM82633A004352"
TENANT = 7


@pytest.fixture
def engine(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'backfill.db'}")

    @sa.event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(engine):
    session = get_session(engine)
    yield session
    session.close()


def _make_master_and_term(session, *, tenant_id: int = TENANT, term_tenant_id: int | None = None):
    master = PolicyMaster(
        tenant_id=tenant_id,
        carrier_name="Carrier",
        policy_number_raw=f"PM-{tenant_id}",
        policy_number_normalized=f"PM{tenant_id}",
        lob_code="commercial_auto",
    )
    session.add(master)
    session.flush()
    term = PolicyTerm(
        tenant_id=term_tenant_id if term_tenant_id is not None else tenant_id,
        policy_master_id=master.id,
        term_sequence=1,
    )
    session.add(term)
    session.flush()
    return master, term


def _make_policy(session, master, term, *, number: str = "ABC-1001", **overrides):
    fields = {
        "policy_number": number,
        "carrier_name": "Acme Mutual",
        "insured_name": "Pat Insured",
        "effective_date": date(2026, 1, 1),
        "expiration_date": date(2027, 1, 1),
        "premium_amount": "1500.00",
        "premium_currency": "usd",
    }
    fields.update(overrides)
    policy = Policy(
        policy_master_id=master.id,
        policy_term_id=term.id,
        **fields,
    )
    session.add(policy)
    session.flush()
    return policy


def _add_children(session, policy):
    from core.database import AdditionalInterest, Coverage, Driver, Vehicle

    session.add(Vehicle(policy_id=policy.id, year=2020, make="Honda", vin=VALID_VIN))
    session.add(Driver(policy_id=policy.id, full_name="Dee Driver"))
    session.add(
        Coverage(
            policy_id=policy.id,
            coverage_code="AL",
            family="auto_liability",
            per_person=500000,
            per_accident=500000,
        )
    )
    session.add(
        AdditionalInterest(policy_id=policy.id, name="Bank Interest", interest_type="Loss Payee")
    )
    session.flush()


def _expected_snapshot(policy):
    return snapshot_from_policy_projection(
        policy,
        int(policy.policy_term.tenant_id),
        SourceProvenance(
            source_kind=SOURCE_KIND_IMPORT,
            source_system=BACKFILL_SOURCE_SYSTEM,
        ),
        vehicles=policy.vehicles,
        drivers=policy.drivers,
        coverages=policy.coverages,
        additional_interests=policy.additional_interests,
    )


_ACTOR = AuditActor(user_id=9, email="operator@example.com")


def _seed_operator(db_session):
    """Create the trusted actor row so actor FKs resolve under FK pragma."""

    from core.database import AppUser

    user = db_session.get(AppUser, _ACTOR.user_id)
    if user is None:
        db_session.add(AppUser(id=_ACTOR.user_id, email=_ACTOR.email, role="admin"))
        db_session.flush()


def _seed_baseline_revision(session, master, term, policy, *, change_kind=None):
    """Seed a revision through the normal M3/M4 service (not backfill)."""

    snapshot = _expected_snapshot(policy)
    return PolicyRevisionService(session, actor=_ACTOR).create_revision(
        tenant_id=int(term.tenant_id),
        policy_term_id=term.id,
        snapshot=snapshot,
        change_kind=change_kind or "initial",
        effective_at=datetime(2026, 1, 1),
    )


# ----------------------------------------------------------------------
# Dry-run
# ----------------------------------------------------------------------


def test_dry_run_reports_would_create_and_persists_nothing(db_session):
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term)

    report = PolicyRevisionBackfillService(db_session).run(apply=False)

    assert isinstance(report, RevisionBackfillReport)
    assert report.mode == "dry-run"
    assert report.status == "completed"
    assert report.policies_total == 1
    assert report.terms_eligible == 1
    assert report.snapshots_built == 1
    assert report.would_create == 1
    assert report.would_skip_exact_match == 0
    assert db_session.query(PolicyRevision).count() == 0
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 0


def test_dry_run_never_flushes_revision_rows(db_session):
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term)

    flushed: list[type] = []

    def _before_flush(session, context, instances):
        for obj in session.new:
            flushed.append(type(obj))

    sa.event.listen(db_session, "before_flush", _before_flush)
    PolicyRevisionBackfillService(db_session).run(apply=False)

    assert PolicyRevision not in flushed
    assert PolicyRevisionChange not in flushed
    assert DocumentLink not in flushed


def test_empty_database_completes_with_zero_counts(db_session):
    report = PolicyRevisionBackfillService(db_session).run(apply=False)

    assert report.status == "completed"
    assert report.policies_total == 0
    assert report.terms_eligible == 0
    assert report.failure_counts == {}


# ----------------------------------------------------------------------
# Apply
# ----------------------------------------------------------------------


def test_apply_creates_first_revision_with_exact_m5_shape(db_session):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _add_children(db_session, policy)
    expected = _expected_snapshot(policy)

    report = PolicyRevisionBackfillService(db_session).run(apply=True)
    db_session.commit()

    assert report.status == "completed"
    assert report.revisions_created == 1
    revision = db_session.query(PolicyRevision).one()
    assert revision.revision_number == 1
    assert revision.previous_revision_id is None
    assert revision.snapshot_schema_version == SNAPSHOT_VERSION
    assert revision.content_hash == canonical_snapshot_hash(expected)
    assert revision.change_kind == BACKFILL_CHANGE_KIND
    assert revision.source_kind == SOURCE_KIND_IMPORT
    assert revision.source_system == BACKFILL_SOURCE_SYSTEM
    assert revision.effective_at is None
    assert revision.actor_user_id is None
    assert revision.source_correlation_id is None
    assert revision.source_occurred_at is None
    assert revision.source_document_id is None
    assert revision.source_extraction_run_id is None

    change = db_session.query(PolicyRevisionChange).one()
    assert change.to_revision_id == revision.id
    assert change.from_revision_id is None
    assert list(change.changed_paths) == ["$"]
    assert dict(change.change_summary_json) == {
        "initial": True,
        "changed_path_count": 1,
    }
    assert db_session.query(DocumentLink).count() == 0

    # Explicitly loaded collections are represented in the stored snapshot.
    stored = revision.canonical_snapshot
    assert len(stored["vehicles"]) == 1
    assert len(stored["drivers"]) == 1
    assert len(stored["coverages"]) == 1
    assert len(stored["additional_interests"]) == 1


def test_apply_is_idempotent_with_zero_rerun_delta(db_session):
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term)

    first = PolicyRevisionBackfillService(db_session).run(apply=True)
    db_session.commit()
    counts_before = {
        "revisions": db_session.query(PolicyRevision).count(),
        "changes": db_session.query(PolicyRevisionChange).count(),
        "links": db_session.query(DocumentLink).count(),
    }

    second = PolicyRevisionBackfillService(db_session).run(apply=True)
    db_session.commit()
    counts_after = {
        "revisions": db_session.query(PolicyRevision).count(),
        "changes": db_session.query(PolicyRevisionChange).count(),
        "links": db_session.query(DocumentLink).count(),
    }

    assert first.revisions_created == 1
    assert second.status == "completed"
    assert second.revisions_created == 0
    assert second.exact_matches_skipped == 1
    assert counts_before == counts_after


def test_apply_preserves_projection_rows_untouched(db_session):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _add_children(db_session, policy)
    before_version = policy.version
    before_updated = policy.updated_at
    before_children = (
        len(policy.vehicles),
        len(policy.drivers),
        len(policy.coverages),
        len(policy.additional_interests),
    )

    PolicyRevisionBackfillService(db_session).run(apply=True)
    db_session.commit()

    db_session.expire_all()
    refreshed = db_session.get(Policy, policy.id)
    assert refreshed.version == before_version
    assert refreshed.updated_at == before_updated
    assert (
        len(refreshed.vehicles),
        len(refreshed.drivers),
        len(refreshed.coverages),
        len(refreshed.additional_interests),
    ) == before_children
    assert db_session.query(PolicyHistory).count() == 0


def test_snapshot_hash_fidelity_against_independent_projection(db_session):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _add_children(db_session, policy)
    detached = _expected_snapshot(policy)

    PolicyRevisionBackfillService(db_session).run(apply=True)
    db_session.commit()

    revision = db_session.query(PolicyRevision).one()
    assert revision.content_hash == canonical_snapshot_hash(detached)
    assert canonical_snapshot_bytes(detached) == json.dumps(
        revision.canonical_snapshot,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


# ----------------------------------------------------------------------
# Conflicting / unexpected existing states
# ----------------------------------------------------------------------


def test_conflicting_existing_state_aborts_and_rolls_back_everything(db_session):
    master_a, term_a = _make_master_and_term(db_session)
    policy_a = _make_policy(db_session, master_a, term_a, number="AAA-1")
    _seed_operator(db_session)
    _seed_baseline_revision(db_session, master_a, term_a, policy_a)
    db_session.commit()

    master_b, term_b = _make_master_and_term(db_session)
    _make_policy(db_session, master_b, term_b, number="BBB-2")

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"conflicting_revision_state": 1}
    # Every aborted invocation must close its transaction.
    assert db_session.in_transaction() is False
    db_session.commit()
    # The pre-existing non-backfill revision is untouched...
    existing = db_session.query(PolicyRevision).all()
    assert len(existing) == 1
    assert existing[0].change_kind == "initial"
    # ...and the clean sibling term received nothing (all-or-nothing).
    assert (
        db_session.query(PolicyRevision).filter(PolicyRevision.policy_term_id == term_b.id).count()
        == 0
    )


def test_multiple_existing_revisions_abort(db_session):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _seed_operator(db_session)
    service = PolicyRevisionService(db_session, actor=_ACTOR)
    service.create_revision(
        tenant_id=TENANT,
        policy_term_id=term.id,
        snapshot=_expected_snapshot(policy),
        change_kind="initial",
    )
    changed = snapshot_from_policy_projection(
        SimplePolicyShadow(policy, insured_name="Changed Name"),
        TENANT,
        SourceProvenance(source_kind="manual", source_system="test"),
        vehicles=[],
        drivers=[],
        coverages=[],
        additional_interests=[],
    )
    service.create_revision(
        tenant_id=TENANT,
        policy_term_id=term.id,
        snapshot=changed,
        change_kind="endorsement",
    )
    db_session.commit()

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"conflicting_revision_state": 1}


def test_content_match_alone_is_not_rerun_success(db_session):
    """Identical content with wrong provenance/change metadata must abort."""

    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _seed_operator(db_session)
    detail = _seed_baseline_revision(db_session, master, term, policy)
    db_session.commit()

    # Force the content/hash/schema fields to match while provenance differs.
    revision = db_session.get(PolicyRevision, detail.id)
    revision.change_kind = "initial"
    revision.source_system = "some-other-source"
    db_session.commit()

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"conflicting_revision_state": 1}
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 1


def test_missing_change_row_breaks_exact_match(db_session):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _seed_operator(db_session)
    _seed_baseline_revision(db_session, master, term, policy)
    db_session.commit()
    db_session.query(PolicyRevisionChange).delete()
    db_session.commit()

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.conflicting_terms == 0  # apply path reports via failure_counts
    assert report.failure_counts == {"conflicting_revision_state": 1}


def test_canonical_noop_error_is_never_treated_as_rerun_success(db_session):
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term)

    class ExplodingFactory:
        def __call__(self):
            raise CanonicalNoOpError("synthetic no-op")

    report = PolicyRevisionBackfillService(
        db_session, revision_service_factory=ExplodingFactory()
    ).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"canonical_noop_rejected": 1}
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 0


def test_database_failure_mid_apply_rolls_back_all_terms(db_session):
    master_a, term_a = _make_master_and_term(db_session)
    _make_policy(db_session, master_a, term_a, number="AAA-1")
    master_b, term_b = _make_master_and_term(db_session)
    _make_policy(db_session, master_b, term_b, number="BBB-2")

    calls = {"count": 0}

    class FailingFactory:
        def __call__(self):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OperationalError("SELECT 1", {}, Exception("simulated deadlock"))
            return PolicyRevisionService(db_session)

    report = PolicyRevisionBackfillService(
        db_session, revision_service_factory=FailingFactory()
    ).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"unexpected_error": 1}
    db_session.commit()
    # The first term's creation was rolled back too: all-or-nothing.
    assert db_session.query(PolicyRevision).count() == 0


# ----------------------------------------------------------------------
# Preflight validation failures
# ----------------------------------------------------------------------


def test_missing_master_or_term_aborts_preflight(db_session):
    master_1, term_1 = _make_master_and_term(db_session)
    orphan_no_master = _make_policy(db_session, master_1, term_1, number="CCC-3")
    orphan_no_master.policy_master_id = None
    db_session.flush()
    master_2, term_2 = _make_master_and_term(db_session)
    orphan_no_term = _make_policy(db_session, master_2, term_2, number="DDD-4")
    orphan_no_term.policy_term_id = None
    db_session.flush()
    _make_policy(db_session, master_2, term_2, number="EEE-0")

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts["missing_policy_master"] == 1
    assert report.failure_counts["missing_policy_term"] == 1
    assert report.snapshots_built == 1
    # Apply-mode preflight abort must not leave the transaction open.
    assert db_session.in_transaction() is False
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 0


def test_master_term_link_mismatch_aborts(db_session):
    master_a, term_a = _make_master_and_term(db_session)
    _make_policy(db_session, master_a, term_a, number="EEE-5")
    other_master, _ = _make_master_and_term(db_session)
    term_a.term_sequence = 2
    term_a.policy_master_id = other_master.id
    db_session.flush()

    report = PolicyRevisionBackfillService(db_session).run(apply=False)

    assert report.status == "aborted"
    assert report.failure_counts == {"policy_master_term_mismatch": 1}


def test_two_policies_on_one_term_abort(db_session):
    # Simulate a legacy pre-Phase-1 DB without uq_policies_policy_term_id so the
    # backfill preflight's defensive guard remains covered.
    db_session.execute(sa.text("DROP INDEX IF EXISTS uq_policies_policy_term_id"))
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term, number="FFF-6")
    _make_policy(db_session, master, term, number="GGG-7")

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    # Both staged policies on the shared term are blocked.
    assert report.failure_counts == {"multiple_policies_per_term": 2}
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 0


def test_non_positive_or_mismatched_tenants_aborts_without_defaults(db_session):
    master, term = _make_master_and_term(db_session, term_tenant_id=0)
    _make_policy(db_session, master, term, number="HHH-8")
    master2, term2 = _make_master_and_term(db_session)
    term2.tenant_id = 8
    db_session.flush()
    _make_policy(db_session, master2, term2, number="III-9")

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts["invalid_term_tenant"] == 1
    assert report.failure_counts["master_term_tenant_mismatch"] == 1
    db_session.commit()
    assert db_session.query(PolicyRevision).count() == 0


# ----------------------------------------------------------------------
# Snapshot adapter inputs and unexpected service failures
# ----------------------------------------------------------------------


def test_snapshot_adapter_receives_explicit_collection_tuples(db_session, monkeypatch):
    master, term = _make_master_and_term(db_session)
    policy = _make_policy(db_session, master, term)
    _add_children(db_session, policy)

    captured: dict[str, object] = {}
    real_adapter = backfill_module.snapshot_from_policy_projection

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return real_adapter(*args, **kwargs)

    monkeypatch.setattr(backfill_module, "snapshot_from_policy_projection", spy)

    report = PolicyRevisionBackfillService(db_session).run(apply=False)

    assert report.snapshots_built == 1
    for name in (
        "vehicles",
        "drivers",
        "coverages",
        "additional_interests",
    ):
        assert isinstance(captured[name], tuple), name


def test_load_failure_is_aggregate_safe_and_rolls_back(db_session, monkeypatch):
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term, number="MMM-10")

    def exploding_load(self):
        raise RuntimeError("conn failed postgresql://ops:hunter2@db.internal/x POLICY-NUMBER-LEAK")

    monkeypatch.setattr(PolicyRevisionBackfillService, "_load_policies", exploding_load)

    report = PolicyRevisionBackfillService(db_session).run(apply=True)

    assert report.status == "aborted"
    assert report.failure_counts == {"unexpected_error": 1}
    assert db_session.in_transaction() is False
    serialized = json.dumps(report.to_dict())
    assert "POLICY-NUMBER-LEAK" not in serialized
    assert "hunter2" not in serialized


# ----------------------------------------------------------------------
# Report privacy contract
# ----------------------------------------------------------------------


def test_report_contains_only_aggregate_fields(db_session):
    db_session.execute(sa.text("DROP INDEX IF EXISTS uq_policies_policy_term_id"))
    master, term = _make_master_and_term(db_session)
    _make_policy(db_session, master, term, number="ABC-1001")
    policy = _make_policy(db_session, master, term, number="ABC-1002")

    report = PolicyRevisionBackfillService(db_session).run(apply=False)
    payload = report.to_dict()

    allowed_keys = {
        "mode",
        "status",
        "policies_total",
        "terms_eligible",
        "snapshots_built",
        "revisions_created",
        "exact_matches_skipped",
        "would_create",
        "would_skip_exact_match",
        "conflicting_terms",
        "failure_counts",
    }
    assert set(payload) <= allowed_keys
    for key, value in payload.items():
        if key in {"mode", "status"}:
            assert isinstance(value, str)
        elif key == "failure_counts":
            assert all(isinstance(k, str) for k in value)
            assert all(isinstance(v, int) for v in value.values())
        else:
            assert isinstance(value, int)
    serialized = json.dumps(payload)
    assert "ABC-1001" not in serialized
    assert VALID_VIN not in serialized
    assert "Pat Insured" not in serialized
    assert policy.policy_number not in serialized


# ----------------------------------------------------------------------
# CLI binding
# ----------------------------------------------------------------------


def test_cli_requires_apply_and_binds_explicit_target(tmp_path, capsys, monkeypatch):
    from scripts.backfill_policy_revisions import main

    db_path = tmp_path / "cli.db"
    engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    engine.dispose()

    seed_engine = sa.create_engine(f"sqlite:///{db_path}")
    with get_session(seed_engine) as session:
        master, term = _make_master_and_term(session)
        _make_policy(session, master, term, number="ZZZ-SECRET-NUMBER")
        session.commit()
    seed_engine.dispose()

    # Dry-run by default; an explicit target is always required.
    assert main(["--db-url", f"sqlite:///{db_path}"]) == 0
    dry_out = capsys.readouterr().out
    assert "DRY-RUN" in dry_out
    assert "would_create=1" in dry_out

    engine_check = sa.create_engine(f"sqlite:///{db_path}")
    with engine_check.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM policy_revisions")).scalar_one() == 0
    engine_check.dispose()

    # Explicit target + --apply writes exactly once; rerun skips.
    assert main(["--db-url", f"sqlite:///{db_path}", "--apply"]) == 0
    applied_out = capsys.readouterr().out
    assert "APPLY" in applied_out
    assert "revisions_created=1" in applied_out

    assert main(["--json", "--db-url", f"sqlite:///{db_path}", "--apply"]) == 0
    rerun_payload = json.loads(capsys.readouterr().out)
    assert rerun_payload["exact_matches_skipped"] == 1
    assert rerun_payload["revisions_created"] == 0

    final = sa.create_engine(f"sqlite:///{db_path}")
    with final.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM policy_revisions")).scalar_one() == 1
    final.dispose()
    all_output = dry_out + applied_out
    assert "ZZZ-SECRET-NUMBER" not in all_output


def test_cli_dry_run_default_ignores_ambient_environment(tmp_path, capsys, monkeypatch):
    """DATABASE_URL alone must not enable any database work."""

    from scripts.backfill_policy_revisions import EXIT_ENVIRONMENT, main

    monkeypatch.setenv("DATABASE_URL", "sqlite:///./ambient-ignored.db")
    assert main([]) == EXIT_ENVIRONMENT
    captured = capsys.readouterr()
    assert not captured.out
    assert "--db-url" in captured.err


def test_cli_fails_closed_without_any_target(monkeypatch, capsys):
    from scripts.backfill_policy_revisions import EXIT_ENVIRONMENT, main

    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(["--db-url", "", "--apply"]) == EXIT_ENVIRONMENT
    assert "--db-url" in capsys.readouterr().err


def test_cli_rejects_ambient_database_url(monkeypatch, capsys):
    from scripts.backfill_policy_revisions import EXIT_ENVIRONMENT, main

    # An ambient DATABASE_URL must never become the target.
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./should-never-be-opened.db")
    assert main([]) == EXIT_ENVIRONMENT
    err = capsys.readouterr().err
    assert "--db-url" in err
    assert "should-never-be-opened.db" not in err


def test_cli_failure_output_is_aggregate_safe(tmp_path, capsys, monkeypatch):
    from scripts.backfill_policy_revisions import EXIT_ABORTED, main

    db_path = tmp_path / "cli-failure.db"
    engine = sa.create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    engine.dispose()

    sensitive = "password=hunter2 policy ABC-SENSITIVE-NUMBER vin 1FAKEVIN000000000"

    def exploding_run(self, *, apply):
        raise RuntimeError(sensitive)

    monkeypatch.setattr(PolicyRevisionBackfillService, "run", exploding_run)

    exit_code = main(["--db-url", f"sqlite:///{db_path}", "--apply"])

    assert exit_code == EXIT_ABORTED
    captured = capsys.readouterr()
    all_output = captured.out + captured.err
    assert "unexpected failure" in all_output
    assert "hunter2" not in all_output
    assert "ABC-SENSITIVE-NUMBER" not in all_output
    assert "1FAKEVIN000000000" not in all_output


def test_cli_parser_error_does_not_echo_secret_bearing_arguments(capsys):
    from scripts.backfill_policy_revisions import EXIT_ENVIRONMENT, main

    leaked = (
        "postgresql+psycopg2://cli-ops-user:hunter2-cli-secret@db.internal.example/prod-leak-db"
    )

    exit_code = main([leaked, "--not-a-real-flag"])
    captured = capsys.readouterr()
    combined = captured.out + captured.err

    assert exit_code == EXIT_ENVIRONMENT
    assert not captured.out
    assert captured.err.strip() == "error: invalid command-line arguments"
    assert "usage:" not in combined.lower()
    assert "unrecognized arguments" not in combined
    for fragment in (
        leaked,
        "hunter2-cli-secret",
        "cli-ops-user",
        "db.internal.example",
        "prod-leak-db",
        "postgresql",
    ):
        assert fragment not in combined


def test_cli_malformed_supported_scheme_engine_failure_is_aggregate_safe(capsys):
    from scripts.backfill_policy_revisions import EXIT_ENVIRONMENT, main

    leaked = (
        "postgresql+psycopg2://cli-ops-user:hunter2-cli-secret@"
        "db.internal.example:not-a-port/prod-leak-db"
    )

    exit_code = main(["--db-url", leaked])
    captured = capsys.readouterr()
    combined = captured.out + captured.err

    assert exit_code == EXIT_ENVIRONMENT
    assert not captured.out
    assert captured.err.strip() == (
        "error: unable to construct a database engine for the requested target"
    )
    assert "Traceback" not in combined
    assert "invalid literal" not in combined
    for fragment in (
        leaked,
        "hunter2-cli-secret",
        "cli-ops-user",
        "db.internal.example",
        "prod-leak-db",
        "not-a-port",
    ):
        assert fragment not in combined


class SimplePolicyShadow:
    """Attribute overlay used to build a deliberately different snapshot."""

    def __init__(self, base, **overrides):
        self._base = base
        self._overrides = overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._base, name)
