"""Migration coverage for the immutable policy_revisions table (M3)."""

from __future__ import annotations

from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, create_engine, event, inspect, text
from sqlalchemy.orm import class_mapper

from core.database import Base, PolicyRevision, PolicyTerm
from tests.test_policy_revision_provenance_migration import _run_migration_step


MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "o0p1q2r3s4t5_add_policy_revisions.py"
)

PROVENANCE_MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "p1q2r3s4t5u6_add_revision_provenance.py"
)

EXPECTED_COLUMNS = {
    "id",
    "tenant_id",
    "policy_term_id",
    "revision_number",
    "previous_revision_id",
    "snapshot_schema_version",
    "canonical_snapshot",
    "content_hash",
    "change_kind",
    "effective_at",
    "recorded_at",
    "source_kind",
    "source_system",
    "source_occurred_at",
    "actor_user_id",
    "source_correlation_id",
    # Milestone 4 provenance columns on the same table.
    "source_document_id",
    "source_extraction_run_id",
}

EXPECTED_INDEXES = {
    "ix_policy_revisions_previous",
    "ix_policy_revisions_actor_user",
    "ix_policy_revisions_source_document",
    "ix_policy_revisions_source_run",
}

EXPECTED_UNIQUE = {
    "uq_policy_revisions_tenant_term_id",
    "uq_policy_revisions_revision_number",
    "uq_policy_revisions_tenant_id",
}

EXPECTED_CHECKS = {
    "ck_policy_revisions_tenant_positive",
    "ck_policy_revisions_number_positive",
    "ck_policy_revisions_hash_format",
    "ck_policy_revisions_schema_version_nonempty",
    "ck_policy_revisions_source_nonempty",
    "ck_policy_revisions_change_nonempty",
    "ck_policy_revisions_no_self_predecessor",
    "ck_policy_revisions_source_run_implies_document",
}

TERM_INDEX = "uq_policy_terms_tenant_id"


def _migration():
    spec = spec_from_file_location("policy_revision_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _provenance_migration():
    spec = spec_from_file_location(
        "policy_revision_provenance_migration_chain", PROVENANCE_MIGRATION_PATH
    )
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _metadata_without_new_objects():
    """ORM metadata as it looked at the previous Alembic head."""

    metadata = MetaData()
    # policy_revision_changes / document_links arrive only in Milestone 4.
    excluded = {"policy_revisions", "policy_revision_changes", "document_links"}
    for table in Base.metadata.sorted_tables:
        if table.name not in excluded:
            table.to_metadata(metadata)
    metadata.tables["policy_terms"].indexes.clear()
    return metadata


def _unique_and_index_names(inspector, table_name: str) -> set[str]:
    names = {item["name"] for item in inspector.get_indexes(table_name)}
    names |= {
        constraint["name"]
        for constraint in inspector.get_unique_constraints(table_name)
        if constraint.get("name")
    }
    return names


@pytest.fixture
def foreign_key_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'revisions.db'}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _add_term(engine, *, tenant_id: int) -> int:
    with engine.begin() as connection:
        master_id = connection.execute(
            text(
                "INSERT INTO policy_masters (tenant_id, status, "
                "policy_number_raw, policy_number_normalized, lob_code) "
                "VALUES (:tenant, 'active', 'RAW', :norm, 'commercial_auto')"
            ),
            {"tenant": tenant_id, "norm": f"NORM{tenant_id}"},
        ).lastrowid
        term_id = connection.execute(
            text(
                "INSERT INTO policy_terms (tenant_id, policy_master_id, "
                "term_sequence, term_status, currency) "
                "VALUES (:tenant, :master, 1, 'active', 'USD')"
            ),
            {"tenant": tenant_id, "master": master_id},
        ).lastrowid
    return int(term_id)


def _insert_revision(
    engine,
    *,
    tenant_id: int,
    term_id: int,
    revision_number: int,
    previous_revision_id: int | None = None,
):
    statement = text(
        "INSERT INTO policy_revisions (tenant_id, policy_term_id, "
        "revision_number, previous_revision_id, snapshot_schema_version, "
        "canonical_snapshot, content_hash, change_kind, recorded_at, source_kind) "
        "VALUES (:tenant, :term, :number, :previous, 'canonical-policy-snapshot/v1', "
        "'{}', :hash, 'initial', CURRENT_TIMESTAMP, 'manual')"
    ).bindparams(
        tenant=tenant_id,
        term=term_id,
        number=revision_number,
        previous=previous_revision_id,
        hash="a" * 64,
    )
    with engine.begin() as connection:
        return int(connection.execute(statement).lastrowid)


def test_orm_schema_matches_migration(tmp_path):
    orm_engine = create_engine(f"sqlite:///{tmp_path / 'orm.db'}")
    Base.metadata.create_all(orm_engine)
    try:
        orm_inspector = inspect(orm_engine)

        migrated_engine = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")
        _metadata_without_new_objects().create_all(migrated_engine)
        migration = _migration()
        # Chain the Milestone 4 migration so the migrated schema matches the
        # current ORM at the current Alembic head.
        provenance_migration = _provenance_migration()
        try:
            # The M4 migration uses an autocommit block for its SQLite FK
            # pragma handling, so steps run through the Alembic-style runner
            # instead of a raw engine.begin() wrapper.
            _run_migration_step(migrated_engine, migration, "upgrade")
            _run_migration_step(migrated_engine, provenance_migration, "upgrade")
            migrated_inspector = inspect(migrated_engine)
        finally:
            migrated_engine.dispose()

        for inspector in (orm_inspector, migrated_inspector):
            columns = {c["name"] for c in inspector.get_columns("policy_revisions")}
            assert columns == EXPECTED_COLUMNS
            assert EXPECTED_CHECKS <= {
                c["name"] for c in inspector.get_check_constraints("policy_revisions")
            }

        orm_names = _unique_and_index_names(orm_inspector, "policy_revisions")
        migrated_names = _unique_and_index_names(
            migrated_inspector, "policy_revisions"
        )
        expected_identifiers = EXPECTED_UNIQUE | EXPECTED_INDEXES
        assert expected_identifiers <= orm_names
        assert expected_identifiers <= migrated_names
        assert orm_names == migrated_names

        assert TERM_INDEX in _unique_and_index_names(orm_inspector, "policy_terms")
        assert TERM_INDEX in _unique_and_index_names(
            migrated_inspector, "policy_terms"
        )
    finally:
        orm_engine.dispose()


def test_upgrade_is_idempotent_and_downgrade_restores_previous_state(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'roundtrip.db'}")
    _metadata_without_new_objects().create_all(engine)
    migration = _migration()
    try:
        with engine.begin() as connection:
            migration.op = Operations(MigrationContext.configure(connection))
            migration.upgrade()
            # create_all-tolerant upgrade must not fail when re-run.
            migration.upgrade()

        inspector = inspect(engine)
        assert inspector.has_table("policy_revisions")
        assert TERM_INDEX in _unique_and_index_names(inspector, "policy_terms")

        with engine.begin() as connection:
            migration.op = Operations(MigrationContext.configure(connection))
            migration.downgrade()

        inspector = inspect(engine)
        assert not inspector.has_table("policy_revisions")
        assert TERM_INDEX not in _unique_and_index_names(inspector, "policy_terms")
    finally:
        engine.dispose()


def test_cross_tenant_term_reference_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine, tenant_id=8, term_id=term_id, revision_number=1
        )


def test_duplicate_revision_number_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
        )


def test_cross_term_predecessor_rejected(foreign_key_engine):
    term_a = _add_term(foreign_key_engine, tenant_id=7)
    term_b = _add_term(foreign_key_engine, tenant_id=7)
    predecessor_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_b, revision_number=1
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_a,
            revision_number=2,
            previous_revision_id=predecessor_id,
        )


def test_same_term_predecessor_accepted(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    predecessor_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )

    successor_id = _insert_revision(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=2,
        previous_revision_id=predecessor_id,
    )

    with foreign_key_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT previous_revision_id FROM policy_revisions "
                "WHERE id = :id"
            ),
            {"id": successor_id},
        ).one()
    assert row.previous_revision_id == predecessor_id


def test_hash_check_constraint_enforced(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)

    statement = text(
        "INSERT INTO policy_revisions (tenant_id, policy_term_id, "
        "revision_number, snapshot_schema_version, canonical_snapshot, "
        "content_hash, change_kind, recorded_at, source_kind) "
        "VALUES (:tenant, :term, 1, 'canonical-policy-snapshot/v1', '{}', "
        ":hash, 'initial', CURRENT_TIMESTAMP, 'manual')"
    ).bindparams(tenant=7, term=term_id, hash="NOT-A-HASH")
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(statement)


def test_deleting_parent_term_is_restricted(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM policy_terms WHERE id = :id"), {"id": term_id}
            )


def test_deleting_predecessor_revision_is_restricted(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    predecessor_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )
    _insert_revision(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=2,
        previous_revision_id=predecessor_id,
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM policy_revisions WHERE id = :id"),
                {"id": predecessor_id},
            )


def test_init_db_adds_term_index_to_existing_sqlite_files(tmp_path):
    """Legacy SQLite files get the composite FK target before create_all."""

    legacy_path = tmp_path / "legacy.db"
    metadata = _metadata_without_new_objects()
    bootstrap = create_engine(f"sqlite:///{legacy_path}")
    metadata.create_all(bootstrap)
    bootstrap.dispose()

    from core.database import init_db

    engine = init_db(str(legacy_path))
    try:
        inspector = inspect(engine)
        assert inspector.has_table("policy_revisions")
        assert TERM_INDEX in _unique_and_index_names(inspector, "policy_terms")

        # The composite FK target exists and accepts a revision row.
        term_id = _add_term(engine, tenant_id=7)
        _insert_revision(engine, tenant_id=7, term_id=term_id, revision_number=1)
    finally:
        engine.dispose()


def test_orm_relationship_uses_composite_tenant_join():
    relationship = class_mapper(PolicyRevision).relationships["policy_term"]
    pairs = {
        (str(local), str(remote))
        for local, remote in relationship.local_remote_pairs
    }
    assert pairs == {
        ("policy_revisions.tenant_id", "policy_terms.tenant_id"),
        ("policy_revisions.policy_term_id", "policy_terms.id"),
    }
