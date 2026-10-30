"""The external_references / party_contact_points migration matches the ORM and its invariants hold."""

from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from core.database import Base, ExternalReference, PartyContactPoint

MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "a2b3c4d5e6f7_add_party_contacts_and_external_refs.py"
)
NEW_TABLES = {"external_references", "party_contact_points"}
NOW = datetime(2026, 9, 29, 12, 0, 0)


def _migration():
    spec = spec_from_file_location("party_contacts_migration", MIGRATION_PATH)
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
    engine = create_engine(f"sqlite:///{tmp_path / 'contacts-migration.db'}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # The previous head: everything except the new tables and parent indexes.
    Base.metadata.create_all(
        engine, tables=[t for t in Base.metadata.sorted_tables if t.name not in NEW_TABLES]
    )
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP INDEX uq_parties_tenant_id")
        connection.exec_driver_sql("DROP INDEX uq_accounts_tenant_id")
    migration = _migration()
    _run(engine, migration, "upgrade")
    yield engine, migration
    engine.dispose()


def _party(connection, *, tenant_id: int) -> int:
    return connection.execute(
        text(
            "INSERT INTO parties (tenant_id, party_type, legal_name, display_name, status) "
            "VALUES (:tenant, 'person', 'P', 'P', 'active') RETURNING id"
        ),
        {"tenant": tenant_id},
    ).scalar_one()


def _account(connection, *, tenant_id: int) -> int:
    return connection.execute(
        text(
            "INSERT INTO accounts (tenant_id, account_type, display_name, status) "
            "VALUES (:tenant, 'commercial', 'A', 'active') RETURNING id"
        ),
        {"tenant": tenant_id},
    ).scalar_one()


def _reference(connection, *, tenant_id, external_id="7001", party_id=None, account_id=None):
    connection.execute(
        text(
            "INSERT INTO external_references (tenant_id, source_system, external_type, "
            "external_id, party_id, account_id, first_seen_at, last_seen_at) "
            "VALUES (:tenant, 'bitrix', 'contact', :ext, :party, :account, :now, :now)"
        ),
        {
            "tenant": tenant_id,
            "ext": external_id,
            "party": party_id,
            "account": account_id,
            "now": NOW,
        },
    )


def _point(
    connection,
    *,
    tenant_id,
    party_id,
    value="+15552017788",
    source="bitrix",
    is_primary=False,
    ended_at=None,
):
    connection.execute(
        text(
            "INSERT INTO party_contact_points (tenant_id, party_id, kind, value, "
            "normalized_value, is_primary, source, first_seen_at, last_seen_at, created_at, "
            "updated_at, ended_at) VALUES (:tenant, :party, 'phone', :value, :value, :primary, "
            ":source, :now, :now, :now, :now, :ended)"
        ),
        {
            "tenant": tenant_id,
            "party": party_id,
            "value": value,
            "primary": is_primary,
            "source": source,
            "now": NOW,
            "ended": ended_at,
        },
    )


def test_upgrade_matches_the_orm_and_downgrade_reverses(migrated_engine):
    engine, migration = migrated_engine
    inspector = inspect(engine)
    for model in (ExternalReference, PartyContactPoint):
        table = model.__table__.name
        assert {c["name"] for c in inspector.get_columns(table)} == {
            c.name for c in model.__table__.columns
        }
        assert {ix["name"] for ix in inspector.get_indexes(table)} == {
            ix.name for ix in model.__table__.indexes
        }
    assert "uq_parties_tenant_id" in {ix["name"] for ix in inspector.get_indexes("parties")}
    assert "uq_accounts_tenant_id" in {ix["name"] for ix in inspector.get_indexes("accounts")}

    _run(engine, migration, "downgrade")
    inspector = inspect(engine)
    assert NEW_TABLES.isdisjoint(inspector.get_table_names())
    assert "uq_parties_tenant_id" not in {ix["name"] for ix in inspector.get_indexes("parties")}

    _run(engine, migration, "upgrade")
    assert NEW_TABLES <= set(inspect(engine).get_table_names())


def test_references_are_tenant_safe_and_target_exactly_one_record(migrated_engine):
    engine, _ = migrated_engine
    with engine.begin() as connection:
        party_id = _party(connection, tenant_id=1)
        account_id = _account(connection, tenant_id=1)
        _reference(connection, tenant_id=1, party_id=party_id)
        _reference(connection, tenant_id=1, external_id="51", account_id=account_id)

    rejected = [
        {"tenant_id": 2, "external_id": "8001", "party_id": party_id},  # other tenant's party
        {"tenant_id": 1, "external_id": "8002"},  # no target
        {"tenant_id": 1, "external_id": "8003", "party_id": party_id, "account_id": account_id},
        {"tenant_id": 1, "external_id": "7001", "account_id": account_id},  # duplicate source id
        {"tenant_id": 0, "external_id": "8004", "party_id": party_id},
    ]
    for values in rejected:
        with pytest.raises(IntegrityError), engine.begin() as connection:
            _reference(connection, **values)


def test_contact_points_keep_one_active_value_per_source_and_one_primary(migrated_engine):
    engine, _ = migrated_engine
    with engine.begin() as connection:
        party_id = _party(connection, tenant_id=1)
        _point(connection, tenant_id=1, party_id=party_id, is_primary=True)
        # The same value from another source is its own row.
        _point(connection, tenant_id=1, party_id=party_id, source="manual")

    with pytest.raises(IntegrityError), engine.begin() as connection:
        _point(connection, tenant_id=1, party_id=party_id)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        _point(connection, tenant_id=1, party_id=party_id, value="+15550000000", is_primary=True)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        _point(connection, tenant_id=2, party_id=party_id, value="+15550000001")

    with engine.begin() as connection:
        connection.execute(text("UPDATE party_contact_points SET ended_at = :now"), {"now": NOW})
        _point(connection, tenant_id=1, party_id=party_id, is_primary=True)
        count = connection.execute(text("SELECT count(*) FROM party_contact_points")).scalar_one()
    assert count == 3
