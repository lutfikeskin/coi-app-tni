import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from sqlalchemy import inspect

from core.database import Policy, get_session, init_db


def test_init_db_backfills_updated_at_and_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    created_at = "2024-01-02 03:04:05"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE policies ("
            "id INTEGER PRIMARY KEY, "
            "policy_number VARCHAR NOT NULL UNIQUE, "
            "created_at DATETIME"
            ")"
        )
        conn.execute(
            "INSERT INTO policies (policy_number, created_at) VALUES (?, ?)",
            ("LEGACY-1", created_at),
        )

    engine = init_db(str(db_path))
    engine.dispose()
    engine = init_db(str(db_path))

    inspector = inspect(engine)
    policy_columns = {column["name"] for column in inspector.get_columns("policies")}
    assert "updated_at" in policy_columns
    assert "version" in policy_columns
    assert "ix_policies_updated_at_id" in {
        index["name"] for index in inspector.get_indexes("policies")
    }
    with engine.connect() as connection:
        row = connection.exec_driver_sql(
            "SELECT created_at, updated_at, version FROM policies WHERE policy_number = 'LEGACY-1'"
        ).one()
    assert datetime.fromisoformat(str(row.updated_at)) == datetime.fromisoformat(str(row.created_at))
    assert row.version == 1


def test_fresh_policy_gets_both_timestamps(tmp_path):
    engine = init_db(str(tmp_path / "fresh.db"))
    session = get_session(engine)
    try:
        policy = Policy(
            policy_number="FRESH-1",
            insured_name="Fresh Insured",
            carrier_name="Carrier",
        )
        session.add(policy)
        session.commit()
        assert policy.created_at is not None
        assert policy.updated_at is not None
        assert policy.version == 1
    finally:
        session.close()


def test_init_db_serializes_concurrent_schema_bootstrap(tmp_path):
    db_path = tmp_path / "concurrent.db"

    def initialize(_: int) -> None:
        engine = init_db(str(db_path))
        engine.dispose()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(initialize, range(16)))

    engine = init_db(str(db_path))
    inspector = inspect(engine)
    assert "api_usage" in inspector.get_table_names()
    assert "app_events" in inspector.get_table_names()
