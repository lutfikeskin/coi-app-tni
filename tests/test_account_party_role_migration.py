"""Migration coverage for active account-party role integrity."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def _assignment_migration():
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "m9n0o1p2q3r4_add_account_assignment_decisions.py"
    )
    spec = spec_from_file_location("assignment_decision_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migration():
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "l8g9h0i1j2k3_add_active_account_party_role_unique.py"
    )
    spec = spec_from_file_location("active_account_party_role_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _create_schema(connection):
    connection.execute(text("""
        CREATE TABLE account_party_roles (
            id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL,
            account_id INTEGER NOT NULL, party_id INTEGER NOT NULL,
            role_code TEXT NOT NULL, effective_at DATETIME, ended_at DATETIME
        )
    """))
    connection.execute(text("""
        CREATE TABLE audit_events (
            id INTEGER PRIMARY KEY, event_uuid TEXT NOT NULL, timestamp DATETIME NOT NULL,
            actor_user_id INTEGER, actor_email TEXT, actor_role TEXT, action TEXT NOT NULL,
            category TEXT NOT NULL, outcome TEXT NOT NULL, correlation_id TEXT,
            object_type TEXT, object_id TEXT, metadata_json JSON
        )
    """))


def test_assignment_decision_migration_indexes_match_orm(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'assignment.db'}")
    migration = _assignment_migration()
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE policies (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE accounts (id INTEGER PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE customers (id INTEGER PRIMARY KEY)"))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        indexes = {item["name"] for item in inspect(connection).get_indexes("account_assignment_decisions")}
        assert indexes == {
            "ix_assignment_decisions_account",
            "ix_assignment_decisions_customer",
            "ix_assignment_decisions_policy",
            "uq_assignment_decision_tenant_idempotency",
        }
        migration.downgrade()
        assert not inspect(connection).has_table("account_assignment_decisions")


def test_active_role_migration_remediates_duplicates_and_downgrades(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'roles.db'}")
    migration = _migration()

    with engine.begin() as connection:
        _create_schema(connection)
        connection.execute(text("""
            INSERT INTO account_party_roles
                (id, tenant_id, account_id, party_id, role_code, effective_at, ended_at)
            VALUES (1, 1, 10, 20, 'servicing_contact', '2026-01-01', NULL),
                   (2, 1, 10, 20, 'servicing_contact', '2026-02-01', NULL)
        """))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        rows = connection.execute(text("""
            SELECT id, ended_at FROM account_party_roles ORDER BY id
        """)).all()
        assert rows[0].ended_at is None
        assert rows[1].ended_at is not None
        assert connection.execute(text("""
            SELECT COUNT(*) FROM audit_events
            WHERE action = 'account_party_role_duplicate_remediated'
        """)).scalar_one() == 1
        assert "uq_account_party_role_active" in {
            index["name"] for index in inspect(connection).get_indexes("account_party_roles")
        }

        migration.downgrade()
        assert "uq_account_party_role_active" not in {
            index["name"] for index in inspect(connection).get_indexes("account_party_roles")
        }
        restored = connection.execute(text("""
            SELECT id, ended_at FROM account_party_roles ORDER BY id
        """)).all()
        assert restored[0].ended_at is None
        assert restored[1].ended_at is None


def test_downgrade_preserves_role_intentionally_ended_after_upgrade(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'roles-intentional-end.db'}")
    migration = _migration()

    with engine.begin() as connection:
        _create_schema(connection)
        connection.execute(text("""
            INSERT INTO account_party_roles
                (id, tenant_id, account_id, party_id, role_code, effective_at, ended_at)
            VALUES (1, 1, 10, 20, 'servicing_contact', '2026-01-01', NULL),
                   (2, 1, 10, 20, 'servicing_contact', '2026-02-01', NULL)
        """))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        connection.execute(text("""
            UPDATE account_party_roles SET ended_at = '2026-08-01 12:00:00'
            WHERE id = 2
        """))

        migration.downgrade()
        role = connection.execute(text("""
            SELECT ended_at FROM account_party_roles WHERE id = 2
        """)).one()
        assert role.ended_at is not None
