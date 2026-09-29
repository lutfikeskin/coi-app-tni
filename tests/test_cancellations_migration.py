"""Cancellation events and notifications migration: ORM parity, reversibility, and invariants."""

from datetime import date, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from core.database import Base, Notification, PolicyCancellationEvent

MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "b3c4d5e6f7a8_add_policy_cancellations_and_notifications.py"
)
NEW_TABLES = {"policy_cancellation_events", "notifications"}
NOW = datetime(2026, 9, 29, 12, 0, 0)


def _migration():
    spec = spec_from_file_location("cancellations_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(engine, module, step: str) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        with context.begin_transaction(_per_migration=True):
            getattr(module, step)()


@pytest.fixture
def migrated_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cancellations-migration.db'}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # The previous head: everything except the new tables and the two new columns.
    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in NEW_TABLES]
    )
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP INDEX uq_app_users_bitrix_user_id")
        connection.exec_driver_sql("ALTER TABLE app_users DROP COLUMN bitrix_user_id")
        connection.exec_driver_sql("DROP INDEX ix_policies_bitrix_sales_manager_id")
        connection.exec_driver_sql("ALTER TABLE policies DROP COLUMN bitrix_sales_manager_id")
    migration = _migration()
    _run(engine, migration, "upgrade")
    yield engine, migration
    engine.dispose()


def _policy_and_user(connection) -> tuple[int, int]:
    policy_id = connection.execute(
        text(
            "INSERT INTO policies (policy_number, updated_at) VALUES ('POL-1', :now) RETURNING id"
        ),
        {"now": NOW},
    ).scalar_one()
    user_id = connection.execute(
        text(
            "INSERT INTO app_users (email, role, status) "
            "VALUES ('admin@example.com', 'admin', 'approved') RETURNING id"
        )
    ).scalar_one()
    return policy_id, user_id


def _event(connection, policy_id, **overrides):
    values = {
        "tenant": 1,
        "policy": policy_id,
        "type": "canceled",
        "side": "insured",
        "reason": "insured_request",
        "effective": date(2026, 9, 1),
        "comment": "Insured sold the truck.",
        "source": "manual",
        "key": "k-1",
        "now": NOW,
    }
    values.update(overrides)
    connection.execute(
        text(
            "INSERT INTO policy_cancellation_events (tenant_id, policy_id, event_type, "
            "canceled_by, reason_code, effective_date, comment, source, idempotency_key, "
            "created_at) VALUES (:tenant, :policy, :type, :side, :reason, :effective, "
            ":comment, :source, :key, :now)"
        ),
        values,
    )


def test_upgrade_matches_the_orm_and_downgrade_reverses(migrated_engine):
    engine, migration = migrated_engine
    inspector = inspect(engine)
    for model in (PolicyCancellationEvent, Notification):
        table = model.__table__.name
        assert {c["name"] for c in inspector.get_columns(table)} == {
            c.name for c in model.__table__.columns
        }
        assert {ix["name"] for ix in inspector.get_indexes(table)} == {
            ix.name for ix in model.__table__.indexes
        }
    assert "bitrix_user_id" in {c["name"] for c in inspector.get_columns("app_users")}
    assert "bitrix_sales_manager_id" in {c["name"] for c in inspector.get_columns("policies")}

    _run(engine, migration, "downgrade")
    inspector = inspect(engine)
    assert NEW_TABLES.isdisjoint(inspector.get_table_names())
    assert "bitrix_user_id" not in {c["name"] for c in inspector.get_columns("app_users")}
    assert "bitrix_sales_manager_id" not in {c["name"] for c in inspector.get_columns("policies")}

    _run(engine, migration, "upgrade")
    assert NEW_TABLES <= set(inspect(engine).get_table_names())


def test_cancellation_events_enforce_required_fields_per_type(migrated_engine):
    engine, _ = migrated_engine
    with engine.begin() as connection:
        policy_id, _ = _policy_and_user(connection)
        _event(connection, policy_id)
        _event(
            connection,
            policy_id,
            type="reinstated",
            side=None,
            reason=None,
            comment="Paid in full.",
            key="k-2",
        )
        _event(
            connection,
            policy_id,
            type="pending_dismissed",
            side=None,
            reason=None,
            effective=None,
            comment="Insured kept the policy.",
            key="k-3",
        )

    rejected = [
        {"comment": "   ", "key": "r-1"},  # blank comment
        {"side": None, "key": "r-2"},  # canceled without a side
        {"reason": None, "key": "r-3"},  # canceled without a reason
        {"effective": None, "key": "r-4"},  # canceled without a date
        {"type": "reinstated", "side": None, "reason": None, "effective": None, "key": "r-5"},
        {"type": "paused", "key": "r-6"},
        {"side": "agent", "key": "r-7"},
        {"source": "email", "key": "r-8"},
        {"key": "k-1"},  # duplicate idempotency key
        {"policy": 999_999, "key": "r-9"},  # unknown policy
    ]
    for overrides in rejected:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            _event(connection, overrides.pop("policy", policy_id), **overrides)


def test_notifications_are_unique_per_recipient_and_local_links_only(migrated_engine):
    engine, _ = migrated_engine
    insert = text(
        "INSERT INTO notifications (tenant_id, recipient_user_id, kind, title, link_path, "
        "dedupe_key, created_at) VALUES (1, :user, 'policy.canceled', 'Policy canceled', "
        ":link, :key, :now)"
    )
    with engine.begin() as connection:
        _, user_id = _policy_and_user(connection)
        connection.execute(
            insert, {"user": user_id, "link": "/database/policies/1", "key": "a", "now": NOW}
        )

    for values in (
        {"user": user_id, "link": "/x", "key": "a"},  # duplicate dedupe key
        {"user": user_id, "link": "https://evil.example", "key": "b"},
        {"user": 999_999, "link": "/x", "key": "c"},
    ):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(insert, {**values, "now": NOW})

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM app_users WHERE id = :id"), {"id": user_id})
        assert connection.execute(text("SELECT count(*) FROM notifications")).scalar_one() == 0


def test_bitrix_user_id_is_unique_when_set(migrated_engine):
    engine, _ = migrated_engine
    with engine.begin() as connection:
        for email in ("a@example.com", "b@example.com", "c@example.com"):
            connection.execute(
                text("INSERT INTO app_users (email, role, status) VALUES (:e, 'user', 'approved')"),
                {"e": email},
            )
        connection.execute(
            text("UPDATE app_users SET bitrix_user_id = '12' WHERE email = 'a@example.com'")
        )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text("UPDATE app_users SET bitrix_user_id = '12' WHERE email = 'b@example.com'")
        )
