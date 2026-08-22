from pathlib import Path

from scripts.stamp_alembic_head_if_current import schema_matches_head, stamp_head_if_current
from core.database import init_db, get_session, Policy
from datetime import date


def test_schema_matches_head_on_init_db(tmp_path):
    engine = init_db(str(tmp_path / "enterprise.db"))
    try:
        assert schema_matches_head(engine) is True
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

    assert ALEMBIC_HEAD_REVISION == "o0p1q2r3s4t5"
    assert "extraction_runs" in ENTERPRISE_TABLES
    assert "jobs" in ENTERPRISE_TABLES
    assert "job_outbox" in ENTERPRISE_TABLES
    assert "artifacts" in ENTERPRISE_TABLES
    assert "web_sessions" in ENTERPRISE_TABLES
    assert "web_auth_attempts" in ENTERPRISE_TABLES
    assert "policy_revisions" in ENTERPRISE_TABLES
    engine = init_db(str(tmp_path / "with_runs.db"))
    try:
        assert schema_matches_head(engine) is True
    finally:
        engine.dispose()
