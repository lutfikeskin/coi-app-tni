"""Phase 1 Stage 1A DB hygiene migration verification tests."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import BigInteger, create_engine, event, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from core.database import (
    Base,
    Policy,
    PolicyRevision,
    PolicyTerm,
    PolicyTransaction,
    get_session,
    init_db,
)
from core.postgres_schema import repository_heads

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = REPO_ROOT / "alembic" / "versions" / "b9c0d1e2f3a4_phase1_db_hygiene_schema.py"
PREVIOUS_HEAD = "a8b9c0d1e2f3"
NEW_HEAD = "b9c0d1e2f3a4"

TENANT_TABLES = (
    "policies",
    "vehicles",
    "drivers",
    "coverages",
    "additional_interests",
    "customers",
    "customer_entities",
    "policy_endorsements",
    "policy_relationships",
    "policy_history",
)

EXPECTED_INDEXES: dict[str, set[str]] = {
    "policies": {
        "ix_policies_tenant_id",
        "ix_policies_tenant_policy_number_normalized",
        "ix_policies_policy_number_normalized",
        "uq_policies_policy_term_id",
        "ix_policies_tenant_master_certificate",
        "ix_policies_customer_id",
        "ix_policies_account_id",
        "ix_policies_policy_master_id",
        "ix_policies_policy_term_id",
        "ix_policies_insured_name",
    },
    "policy_terms": {
        "uq_policy_terms_tenant_id",
        "uq_policy_terms_master_sequence",
        "ix_policy_terms_policy_master_id",
        "ix_policy_terms_tenant_master_certificate",
    },
    "policy_transactions": {
        "ix_policy_transactions_policy_term_id",
    },
    "vehicles": {
        "ix_vehicles_policy_id",
        "ix_vehicles_vin",
        "ix_vehicles_tenant_policy",
    },
    "drivers": {
        "ix_drivers_policy_id",
        "ix_drivers_tenant_policy",
    },
    "coverages": {
        "ix_coverages_policy_id",
        "ix_coverages_vehicle_id",
        "ix_coverages_tenant_policy",
    },
    "additional_interests": {
        "ix_additional_interests_policy_id",
        "ix_additional_interests_tenant_policy",
    },
    "customers": {
        "ix_customers_tenant_id",
    },
    "customer_entities": {
        "ix_customer_entities_customer_id",
        "ix_customer_entities_tenant_customer",
    },
    "policy_endorsements": {
        "ix_policy_endorsements_parent_policy_id",
        "ix_policy_endorsements_tenant_parent_policy",
    },
    "policy_relationships": {
        "ix_policy_relationships_policy_id",
        "ix_policy_relationships_related_policy_id",
        "ix_policy_relationships_tenant_policy",
    },
    "policy_history": {
        "ix_policy_history_policy_id",
        "ix_policy_history_tenant_policy",
    },
    "documents": {
        "ix_documents_policy_id",
        "ix_documents_policy_term_id",
    },
    "extracted_fields": {
        "ix_extracted_fields_document_id",
    },
    "party_aliases": {
        "ix_party_aliases_party_id",
    },
    "account_party_roles": {
        "ix_account_party_roles_party_id",
        "ix_account_party_roles_account_id",
    },
}


def _load_migration():
    spec = spec_from_file_location("phase1_db_hygiene_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_migration_step(engine, module, step: str) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        with context.begin_transaction(_per_migration=True):
            getattr(module, step)()
        connection.commit()


def _enable_sqlite_foreign_keys(engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _create_previous_head_schema(engine, *, policy_unique_style: str = "unnamed") -> None:
    """Build a SQLite schema matching revision a8b9c0d1e2f3 before Phase 1."""
    Base.metadata.create_all(engine)
    migration = _load_migration()
    _run_migration_step(engine, migration, "downgrade")

    if policy_unique_style in ("unnamed", "unique_index"):
        with engine.connect() as connection:
            was_fk = bool(connection.exec_driver_sql("PRAGMA foreign_keys").scalar())
            if was_fk:
                connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
            try:
                sql = connection.exec_driver_sql(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name='policies'"
                ).scalar_one()
                existing_index_sqls = [
                    row[0]
                    for row in connection.exec_driver_sql(
                        "SELECT sql FROM sqlite_master "
                        "WHERE type='index' AND tbl_name='policies' AND sql IS NOT NULL"
                    ).fetchall()
                ]
                assert "policies_policy_number_key" in sql
                if policy_unique_style == "unnamed":
                    rewritten_sql = sql.replace(
                        "CONSTRAINT policies_policy_number_key UNIQUE (policy_number)",
                        "UNIQUE (policy_number)",
                    )
                else:
                    rewritten_sql = sql.replace(
                        "\tCONSTRAINT policies_policy_number_key UNIQUE (policy_number), \n",
                        "",
                    )
                assert rewritten_sql != sql
                connection.exec_driver_sql("ALTER TABLE policies RENAME TO policies_old")
                connection.exec_driver_sql(rewritten_sql)
                connection.exec_driver_sql("INSERT INTO policies SELECT * FROM policies_old")
                connection.exec_driver_sql("DROP TABLE policies_old")
                for idx_sql in existing_index_sqls:
                    connection.exec_driver_sql(idx_sql)
                if policy_unique_style == "unique_index":
                    connection.exec_driver_sql(
                        "CREATE UNIQUE INDEX uq_custom_policies_number ON policies (policy_number)"
                    )
                connection.commit()
            finally:
                connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
                if was_fk:
                    connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    elif policy_unique_style != "named":
        raise ValueError(f"Unknown policy_unique_style: {policy_unique_style}")


def _seed_previous_head_data(engine) -> None:
    """Insert representative policies, terms, revisions, children, and relationships."""
    now = datetime(2026, 11, 1, 12, 0, 0)
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO customers (id, full_name, version) VALUES (1, 'Acme Freight LLC', 1)")
        )
        conn.execute(
            text(
                "INSERT INTO customer_entities (id, customer_id, entity_name) "
                "VALUES (1, 1, 'Acme Freight DBA')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_masters "
                "(id, tenant_id, carrier_name, policy_number_raw, policy_number_normalized, "
                "lob_code, status) "
                "VALUES (1, 1, 'Progressive', 'ca-123 456', 'CA123456', 'commercial_auto', 'active')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_terms "
                "(id, tenant_id, policy_master_id, term_sequence, term_status, "
                "written_premium_cents, currency) "
                "VALUES (1, 1, 1, 1, 'active', 1250000, 'USD')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, customer_id, policy_master_id, policy_term_id, carrier_name, "
                "policy_number, insured_name, updated_at, version) "
                "VALUES (1, 1, 1, 1, 'Progressive', 'ca-123 456', 'Acme Freight LLC', :now, 1)"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, customer_id, carrier_name, policy_number, insured_name, updated_at, version) "
                "VALUES (2, 1, 'GEICO', '  POL_999-A  ', 'Beta Trucking', :now, 1)"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                "INSERT INTO vehicles (id, policy_id, vin, make, model) "
                "VALUES (1, 1, '1FUJGLDR5CSBM1234', 'Freightliner', 'Cascadia')"
            )
        )
        conn.execute(
            text("INSERT INTO drivers (id, policy_id, full_name) VALUES (1, 1, 'Jane Driver')")
        )
        conn.execute(
            text(
                "INSERT INTO coverages (id, policy_id, vehicle_id, type, coverage_code) "
                "VALUES (1, 1, 1, 'Auto Liability', 'AUTO_LIABILITY')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO additional_interests (id, policy_id, name, interest_type) "
                "VALUES (1, 1, 'Broker Co', 'Certificate Holder')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_endorsements (id, parent_policy_id, parent_policy_number) "
                "VALUES (1, 1, 'ca-123 456')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_relationships (id, policy_id, related_policy_id, relationship_type) "
                "VALUES (1, 1, 2, 'same_customer_new_policy')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_history "
                "(id, policy_id, event_type, policy_version, changes) "
                "VALUES (1, 1, 'UPDATE', 1, '[]')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_transactions "
                "(id, tenant_id, policy_term_id, transaction_type, transaction_status, "
                "premium_delta_cents) "
                "VALUES (1, 1, 1, 'new_business', 'posted', 1250000)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_revisions "
                "(id, tenant_id, policy_term_id, revision_number, snapshot_schema_version, "
                "canonical_snapshot, content_hash, change_kind, recorded_at, source_kind) "
                "VALUES (1, 1, 1, 1, '1.0', '{}', :hash, 'create', :now, 'manual')"
            ),
            {"hash": "a" * 64, "now": now},
        )


def _assert_all_phase1_schema_present(engine) -> None:
    inspector = inspect(engine)

    # 1. All 10 tables carry non-null tenant_id.
    for table_name in TENANT_TABLES:
        cols = {c["name"]: c for c in inspector.get_columns(table_name)}
        assert "tenant_id" in cols, f"missing tenant_id on {table_name}"
        assert cols["tenant_id"]["nullable"] is False

    # 2. Policies columns and dropped global unique on policy_number.
    policy_cols = {c["name"] for c in inspector.get_columns("policies")}
    assert {
        "tenant_id",
        "policy_number_normalized",
        "master_policy_number",
        "certificate_number",
    } <= policy_cols
    policy_uqs = [
        uq
        for uq in inspector.get_unique_constraints("policies")
        if list(uq.get("column_names") or []) == ["policy_number"]
    ]
    assert policy_uqs == []
    policy_uq_idxs = [
        idx
        for idx in inspector.get_indexes("policies")
        if idx.get("unique") and list(idx.get("column_names") or []) == ["policy_number"]
    ]
    assert policy_uq_idxs == []

    # 3. PolicyTerm master/certificate columns & BigInteger premium columns.
    term_cols = {c["name"]: c for c in inspector.get_columns("policy_terms")}
    assert {"master_policy_number", "certificate_number"} <= set(term_cols)
    assert "BIGINT" in str(term_cols["written_premium_cents"]["type"]).upper()

    txn_cols = {c["name"]: c for c in inspector.get_columns("policy_transactions")}
    assert "BIGINT" in str(txn_cols["premium_delta_cents"]["type"]).upper()

    # 4. All expected indexes exist.
    for table_name, expected_names in EXPECTED_INDEXES.items():
        actual_names = {idx["name"] for idx in inspector.get_indexes(table_name)}
        missing = expected_names - actual_names
        assert not missing, f"{table_name} missing indexes: {sorted(missing)}"


def _assert_uniqueness_invariants(engine) -> None:
    now = datetime(2026, 11, 2, 9, 0, 0)
    with engine.begin() as conn:
        # Ensure base master exists for sequence tests.
        conn.execute(
            text(
                "INSERT INTO policy_masters "
                "(id, tenant_id, carrier_name, policy_number_raw, policy_number_normalized, "
                "lob_code, status) "
                "VALUES (100, 1, 'Progressive', 'REN-001', 'REN001', 'commercial_auto', 'active')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_terms "
                "(id, tenant_id, policy_master_id, term_sequence, term_status, "
                "written_premium_cents, currency, master_policy_number, certificate_number) "
                "VALUES (101, 1, 100, 1, 'active', 3000000000, 'USD', 'M-100', 'CERT-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_terms "
                "(id, tenant_id, policy_master_id, term_sequence, term_status, "
                "written_premium_cents, currency, master_policy_number, certificate_number) "
                "VALUES (102, 1, 100, 2, 'active', 3500000000, 'USD', 'M-100', 'CERT-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO policy_transactions "
                "(id, tenant_id, policy_term_id, transaction_type, transaction_status, "
                "premium_delta_cents) "
                "VALUES (101, 1, 102, 'renewal', 'posted', 3500000000)"
            )
        )

        # Renewal: two Policy rows sharing policy_number across different PolicyTerms succeed.
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, tenant_id, policy_master_id, policy_term_id, policy_number, "
                "policy_number_normalized, master_policy_number, certificate_number, "
                "updated_at, version) "
                "VALUES (101, 1, 100, 101, 'REN-001', 'REN001', 'M-100', 'CERT-01', :now, 1)"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, tenant_id, policy_master_id, policy_term_id, policy_number, "
                "policy_number_normalized, master_policy_number, certificate_number, "
                "updated_at, version) "
                "VALUES (102, 1, 100, 102, 'REN-001', 'REN001', 'M-100', 'CERT-01', :now, 1)"
            ),
            {"now": now},
        )

        # Multi-tenant: same policy_number in a different tenant succeeds.
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, tenant_id, policy_number, policy_number_normalized, updated_at, version) "
                "VALUES (103, 2, 'REN-001', 'REN001', :now, 1)"
            ),
            {"now": now},
        )

        # Partial unique index allows multiple NULL policy_term_id rows.
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, tenant_id, policy_number, policy_number_normalized, updated_at, version) "
                "VALUES (104, 1, 'REN-001', 'REN001', :now, 1)"
            ),
            {"now": now},
        )

        # Verify 64-bit premium storage roundtrip.
        assert (
            conn.execute(
                text("SELECT written_premium_cents FROM policy_terms WHERE id = 101")
            ).scalar_one()
            == 3_000_000_000
        )
        assert (
            conn.execute(
                text("SELECT premium_delta_cents FROM policy_transactions WHERE id = 101")
            ).scalar_one()
            == 3_500_000_000
        )

    # Duplicate non-null policy_term_id on policies MUST be rejected.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO policies "
                "(id, tenant_id, policy_master_id, policy_term_id, policy_number, "
                "policy_number_normalized, updated_at, version) "
                "VALUES (105, 1, 100, 101, 'OTHER-002', 'OTHER002', :now, 1)"
            ),
            {"now": now},
        )

    # Duplicate (policy_master_id, term_sequence) on policy_terms MUST be rejected.
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO policy_terms "
                "(id, tenant_id, policy_master_id, term_sequence, term_status, currency) "
                "VALUES (103, 1, 100, 1, 'active', 'USD')"
            )
        )


def test_single_alembic_head_and_orm_metadata_contract():
    assert repository_heads() == (NEW_HEAD,)

    # Verify ORM types for BIGINT premiums and PostgreSQL JSONB snapshot variant.
    assert isinstance(PolicyTerm.__table__.c.written_premium_cents.type, BigInteger)
    assert isinstance(PolicyTransaction.__table__.c.premium_delta_cents.type, BigInteger)

    pg_dialect = postgresql.dialect()
    assert PolicyRevision.__table__.c.canonical_snapshot.type.compile(dialect=pg_dialect) == "JSONB"
    assert PolicyTerm.__table__.c.written_premium_cents.type.compile(dialect=pg_dialect) == "BIGINT"
    assert (
        PolicyTransaction.__table__.c.premium_delta_cents.type.compile(dialect=pg_dialect)
        == "BIGINT"
    )

    # Policy.policy_number must no longer declare unique=True in ORM metadata.
    assert Policy.__table__.c.policy_number.unique is not True
    for table_name in TENANT_TABLES:
        col = Base.metadata.tables[table_name].c.tenant_id
        assert col.nullable is False
        assert col.default is not None
        assert col.server_default is not None


def test_clean_orm_sqlite_schema_and_invariants(tmp_path):
    engine = init_db(str(tmp_path / "clean_orm.db"))
    try:
        _assert_all_phase1_schema_present(engine)
        _assert_uniqueness_invariants(engine)

        # ORM default tenant_id=1 works without explicit tenant_id argument.
        session = get_session(engine)
        try:
            policy = Policy(
                policy_number="ORM-DEF-1",
                policy_number_normalized="ORMDEF1",
                carrier_name="Carrier",
                insured_name="Default Tenant Insured",
                effective_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
            )
            session.add(policy)
            session.commit()
            assert policy.tenant_id == 1
        finally:
            session.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize("unique_style", ["unnamed", "named", "unique_index"])
def test_upgrade_from_previous_head_via_alembic_cli_and_reversibility(tmp_path, unique_style):
    db_path = tmp_path / f"upgrade_{unique_style}.db"
    engine = create_engine(f"sqlite:///{db_path}")
    _enable_sqlite_foreign_keys(engine)
    try:
        _create_previous_head_schema(engine, policy_unique_style=unique_style)
        _seed_previous_head_data(engine)

        # Stamp alembic_version at the previous head a8b9c0d1e2f3.
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
            )
            conn.execute(
                text("INSERT INTO alembic_version (version_num) VALUES (:rev)"),
                {"rev": PREVIOUS_HEAD},
            )
    finally:
        engine.dispose()

    # Run actual `alembic upgrade head` CLI against the SQLite DB.
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic upgrade head failed:\n{result.stdout}\n{result.stderr}"

    engine = create_engine(f"sqlite:///{db_path}")
    _enable_sqlite_foreign_keys(engine)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert version == NEW_HEAD

            # Verify deterministic policy_number_normalized backfill and tenant_id=1 default.
            rows = conn.execute(
                text(
                    "SELECT id, tenant_id, policy_number, policy_number_normalized "
                    "FROM policies ORDER BY id"
                )
            ).fetchall()
            assert rows == [
                (1, 1, "ca-123 456", "CA123456"),
                (2, 1, "  POL_999-A  ", "POL999A"),
            ]

            for table_name in TENANT_TABLES:
                tenant_vals = (
                    conn.execute(text(f"SELECT DISTINCT tenant_id FROM {table_name}"))
                    .scalars()
                    .all()
                )
                assert tenant_vals == [1], f"unexpected tenant_id values in {table_name}"

            # Verify foreign key integrity on SQLite after batch rewrites.
            assert conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []

        _assert_all_phase1_schema_present(engine)

        # Verify idempotent re-run of upgrade() does not error.
        migration = _load_migration()
        _run_migration_step(engine, migration, "upgrade")
        _assert_all_phase1_schema_present(engine)

        # Verify downgrade -> upgrade roundtrip cleanly reverses and re-applies.
        _run_migration_step(engine, migration, "downgrade")
        inspector = inspect(engine)
        assert "policy_number_normalized" not in {
            c["name"] for c in inspector.get_columns("policies")
        }
        assert "master_policy_number" not in {
            c["name"] for c in inspector.get_columns("policy_terms")
        }
        for table_name in TENANT_TABLES:
            assert "tenant_id" not in {c["name"] for c in inspector.get_columns(table_name)}

        _run_migration_step(engine, migration, "upgrade")
        _assert_all_phase1_schema_present(engine)

        # Finally verify multi-term, multi-tenant, and unique constraint enforcement.
        _assert_uniqueness_invariants(engine)
    finally:
        engine.dispose()


def test_migrated_schema_matches_orm_columns_and_indexes(tmp_path):
    """Upgraded schema from previous head has exact column & index parity with ORM."""
    orm_engine = create_engine(f"sqlite:///{tmp_path / 'orm.db'}")
    migrated_engine = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")
    _enable_sqlite_foreign_keys(migrated_engine)
    try:
        Base.metadata.create_all(orm_engine)
        _create_previous_head_schema(migrated_engine, policy_unique_style="unnamed")
        _run_migration_step(migrated_engine, _load_migration(), "upgrade")

        orm_insp = inspect(orm_engine)
        mig_insp = inspect(migrated_engine)

        for table_name in EXPECTED_INDEXES:
            orm_cols = {c["name"] for c in orm_insp.get_columns(table_name)}
            mig_cols = {c["name"] for c in mig_insp.get_columns(table_name)}
            assert mig_cols == orm_cols, f"column mismatch on {table_name}"

            orm_idxs = {i["name"] for i in orm_insp.get_indexes(table_name)}
            mig_idxs = {i["name"] for i in mig_insp.get_indexes(table_name)}
            assert mig_idxs == orm_idxs, f"index mismatch on {table_name}"
    finally:
        orm_engine.dispose()
        migrated_engine.dispose()


def test_sqlite_init_db_compatibility_upgrade_adds_phase1_columns_and_indexes(tmp_path):
    """Legacy pre-Phase-1 SQLite file upgraded via init_db() gains additive columns & indexes."""
    db_path = tmp_path / "legacy_pre_phase1.db"
    legacy_engine = create_engine(f"sqlite:///{db_path}")
    try:
        _create_previous_head_schema(legacy_engine, policy_unique_style="unnamed")
        _seed_previous_head_data(legacy_engine)
    finally:
        legacy_engine.dispose()

    upgraded_engine = init_db(str(db_path))
    try:
        inspector = inspect(upgraded_engine)
        for table_name in TENANT_TABLES:
            assert "tenant_id" in {c["name"] for c in inspector.get_columns(table_name)}
        assert {
            "policy_number_normalized",
            "master_policy_number",
            "certificate_number",
        } <= {c["name"] for c in inspector.get_columns("policies")}
        assert {"master_policy_number", "certificate_number"} <= {
            c["name"] for c in inspector.get_columns("policy_terms")
        }
        for table_name, expected_names in EXPECTED_INDEXES.items():
            actual_names = {idx["name"] for idx in inspector.get_indexes(table_name)}
            assert expected_names <= actual_names, (
                f"{table_name} missing indexes after init_db: {sorted(expected_names - actual_names)}"
            )
    finally:
        upgraded_engine.dispose()
