from datetime import date

from sqlalchemy import create_engine

from core.database import Policy, get_session, init_db
from scripts.stamp_alembic_head_if_current import (
    ENTERPRISE_TABLES,
    schema_matches_head,
    stamp_head_if_current,
)
from tests.test_policy_revision_provenance_migration import (
    _make_partial_compatibility_schema,
    _migration,
    _run_migration_step,
)


def test_schema_matches_head_on_init_db(tmp_path):
    engine = init_db(str(tmp_path / "enterprise.db"))
    try:
        assert schema_matches_head(engine) is True
    finally:
        engine.dispose()


def test_schema_matches_head_requires_bot_cards(tmp_path):
    engine = init_db(str(tmp_path / "missing-cards.db"))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE bitrix_bot_cards")
        assert not schema_matches_head(engine)
    finally:
        engine.dispose()


def test_stamp_head_if_current_dry_run(tmp_path, monkeypatch):
    db_path = tmp_path / "stamp.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    try:
        session.add(
            Policy(
                policy_number="STAMP-1",
                carrier_name="Carrier",
                insured_name="Insured",
                effective_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
            )
        )
        session.commit()
    finally:
        session.close()
        engine.dispose()

    stamped = stamp_head_if_current(db_path, dry_run=True)
    assert stamped is True


def test_schema_matches_head_requires_extraction_runs(tmp_path):
    from scripts.stamp_alembic_head_if_current import ALEMBIC_HEAD_REVISION, ENTERPRISE_TABLES

    assert ALEMBIC_HEAD_REVISION == "c0d1e2f3a4b5"
    assert "extraction_runs" in ENTERPRISE_TABLES
    assert "jobs" in ENTERPRISE_TABLES
    assert "job_outbox" in ENTERPRISE_TABLES
    assert "artifacts" in ENTERPRISE_TABLES
    assert "web_sessions" in ENTERPRISE_TABLES
    assert "web_auth_attempts" in ENTERPRISE_TABLES
    assert "policy_revisions" in ENTERPRISE_TABLES
    assert "document_issuances" in ENTERPRISE_TABLES
    assert {"coi_issuance_policies", "document_fingerprint_policies"} <= set(ENTERPRISE_TABLES)
    assert "coi_holders" in ENTERPRISE_TABLES
    engine = init_db(str(tmp_path / "with_runs.db"))
    try:
        assert schema_matches_head(engine) is True
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE coi_holders")
        assert schema_matches_head(engine) is False
    finally:
        engine.dispose()


def test_stamp_targets_the_named_sqlite_file_despite_ambient_database_url(tmp_path, monkeypatch):
    from core.database import init_sqlite_db

    db_path = tmp_path / "ambient.db"
    init_sqlite_db(db_path).dispose()
    # An unreachable PostgreSQL URL: the old init_db() path would try to connect to it.
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg2://nobody:secret@127.0.0.1:1/unreachable"
    )
    assert stamp_head_if_current(db_path, dry_run=True) is True


def test_enterprise_tables_include_m4_provenance_tables():
    assert "policy_revision_changes" in ENTERPRISE_TABLES
    assert "document_links" in ENTERPRISE_TABLES


def test_partial_compatibility_schema_is_not_stamped(tmp_path):
    """init_db()-style partial M4 schemas must never be stamped as head."""

    db_path = tmp_path / "partial.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        _make_partial_compatibility_schema(engine)
        # The additive pieces alone do not reach migration parity: the
        # source foreign keys and check constraint are missing.
        assert schema_matches_head(engine) is False
    finally:
        engine.dispose()

    assert stamp_head_if_current(db_path, dry_run=True) is False


def test_repaired_partial_schema_matches_head_and_stamps(tmp_path):
    """alembic upgrade completes a partial schema to full parity."""

    db_path = tmp_path / "repaired.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        _make_partial_compatibility_schema(engine)
    finally:
        engine.dispose()

    repair_engine = create_engine(f"sqlite:///{db_path}")
    try:
        _run_migration_step(repair_engine, _migration(), "upgrade")
        assert schema_matches_head(repair_engine) is True
    finally:
        repair_engine.dispose()

    assert stamp_head_if_current(db_path, dry_run=True) is True
