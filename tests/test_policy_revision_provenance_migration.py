"""Migration coverage for Milestone 4 revision provenance schema.

Covers the ``p1q2r3s4t5u6`` migration: ORM parity, upgrade/downgrade
round-trips that must preserve the M3 ``policy_revisions`` shape (self-FK,
checks, uniques), tenant-safe source references, change/link uniqueness, and
declared deletion behavior.
"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, create_engine, event, inspect, text

from core.database import Base


MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "p1q2r3s4t5u6_add_revision_provenance.py"
)

M4_TABLES = ("policy_revision_changes", "document_links")
M4_REVISION_COLUMNS = {"source_document_id", "source_extraction_run_id"}
M4_UNIQUE_INDEXES = {
    "uq_documents_tenant_id": "documents",
    "uq_extraction_runs_tenant_id": "extraction_runs",
    "uq_policy_revisions_tenant_id": "policy_revisions",
}

M3_REVISION_COLUMNS = {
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
}

M3_REVISION_CHECKS = {
    "ck_policy_revisions_tenant_positive",
    "ck_policy_revisions_number_positive",
    "ck_policy_revisions_hash_format",
    "ck_policy_revisions_schema_version_nonempty",
    "ck_policy_revisions_source_nonempty",
    "ck_policy_revisions_change_nonempty",
    "ck_policy_revisions_no_self_predecessor",
}
M3_REVISION_UNIQUES = {
    "uq_policy_revisions_tenant_term_id",
    "uq_policy_revisions_revision_number",
}
TERM_INDEX = "uq_policy_terms_tenant_id"


def _migration():
    spec = spec_from_file_location("policy_revision_provenance_migration", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run_migration_step(engine, module, name):
    """Invoke one upgrade/downgrade step the way Alembic runs migrations.

    The M4 migration toggles SQLite FK enforcement through an autocommit
    block, which requires the surrounding logical transaction to be owned by
    the MigrationContext itself; a raw ``engine.begin()`` wrapper would trip
    its internal assertion.
    """

    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        module.op = Operations(context)
        # SQLite uses transactional_ddl=False, so Alembic opens a tracked
        # per-migration transaction; mirror that so the migration's
        # autocommit block finds the logical transaction it expects.
        with context.begin_transaction(_per_migration=True):
            getattr(module, name)()


def _metadata_without_m4_objects():
    """ORM metadata as it looked at the previous Alembic head (M3)."""

    metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        if table.name in M4_TABLES:
            continue
        table.to_metadata(metadata)

    revisions = metadata.tables["policy_revisions"]
    # Remove M4 constraints before removing the columns they reference.
    for constraint in list(revisions.constraints):
        name = getattr(constraint, "name", None)
        if name in (
            "fk_policy_revisions_source_document",
            "fk_policy_revisions_source_extraction_run",
            "ck_policy_revisions_source_run_implies_document",
            "uq_policy_revisions_tenant_id",
        ):
            revisions.constraints.discard(constraint)
    for column_name in M4_REVISION_COLUMNS:
        revisions._columns.remove(revisions.columns[column_name])
    for index_name, table_name in M4_UNIQUE_INDEXES.items():
        table = metadata.tables[table_name]
        for index in list(table.indexes):
            if index.name == index_name:
                table.indexes.discard(index)

    revisions.indexes = {
        index for index in revisions.indexes if not index.name.startswith("ix_policy_revisions_source")
    }
    return metadata


def _unique_and_index_names(inspector, table_name: str) -> set[str]:
    names = {item["name"] for item in inspector.get_indexes(table_name)}
    names |= {
        constraint["name"]
        for constraint in inspector.get_unique_constraints(table_name)
        if constraint.get("name")
    }
    return names


def _check_names(inspector, table_name: str) -> set[str]:
    return {c["name"] for c in inspector.get_check_constraints(table_name)}


def _foreign_keys_by_name(inspector, table_name: str) -> dict[str, dict]:
    return {fk["name"]: fk for fk in inspector.get_foreign_keys(table_name)}


@pytest.fixture
def foreign_key_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'provenance.db'}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def migrated_engine(tmp_path):
    """Engine at the M3 head shape, upgraded to M4 through the migration."""

    engine = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    _metadata_without_m4_objects().create_all(engine)
    migration = _migration()
    _run_migration_step(engine, migration, "upgrade")
    yield engine, migration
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


def _add_document(engine, *, tenant_id: int, term_id: int) -> int:
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO documents (tenant_id, sha256, document_type, "
                    "source_channel, parse_status, review_status, policy_term_id) "
                    "VALUES (:tenant, :sha, 'declaration', 'upload', 'received', "
                    "'pending', :term)"
                ),
                {"tenant": tenant_id, "sha": "b" * 64, "term": term_id},
            ).lastrowid
        )


def _add_run(engine, *, tenant_id: int, document_id: int) -> int:
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO extraction_runs (tenant_id, correlation_id, "
                    "document_sha256, status, document_id, started_at, retry_count) "
                    "VALUES (:tenant, :corr, :sha, 'completed', :doc, "
                    "CURRENT_TIMESTAMP, 0)"
                ),
                {
                    "tenant": tenant_id,
                    "corr": f"corr-{tenant_id}-{document_id}",
                    "sha": "b" * 64,
                    "doc": document_id,
                },
            ).lastrowid
        )


def _insert_revision(
    engine,
    *,
    tenant_id: int,
    term_id: int,
    revision_number: int,
    previous_revision_id: int | None = None,
    source_document_id: int | None = None,
    source_extraction_run_id: int | None = None,
) -> int:
    statement = text(
        "INSERT INTO policy_revisions (tenant_id, policy_term_id, "
        "revision_number, previous_revision_id, snapshot_schema_version, "
        "canonical_snapshot, content_hash, change_kind, recorded_at, "
        "source_kind, source_document_id, source_extraction_run_id) "
        "VALUES (:tenant, :term, :number, :previous, "
        "'canonical-policy-snapshot/v1', '{}', :hash, 'initial', "
        "CURRENT_TIMESTAMP, 'manual', :doc, :run)"
    ).bindparams(
        tenant=tenant_id,
        term=term_id,
        number=revision_number,
        previous=previous_revision_id,
        hash="a" * 64,
        doc=source_document_id,
        run=source_extraction_run_id,
    )
    with engine.begin() as connection:
        return int(connection.execute(statement).lastrowid)


def _insert_change(
    engine,
    *,
    tenant_id: int,
    term_id: int,
    from_revision_id: int | None,
    to_revision_id: int,
) -> int:
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO policy_revision_changes (tenant_id, "
                    "policy_term_id, from_revision_id, to_revision_id, "
                    "changed_paths, change_summary_json) "
                    "VALUES (:tenant, :term, :from_rev, :to_rev, :paths, :summary)"
                ),
                {
                    "tenant": tenant_id,
                    "term": term_id,
                    "from_rev": from_revision_id,
                    "to_rev": to_revision_id,
                    "paths": '["$"]',
                    "summary": '{"changed_path_count": 1, "initial": true}',
                },
            ).lastrowid
        )


def _insert_source_link(engine, *, tenant_id: int, document_id: int, revision_id: int) -> int:
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO document_links (tenant_id, document_id, "
                    "policy_revision_id, link_role) "
                    "VALUES (:tenant, :doc, :rev, 'source')"
                ),
                {"tenant": tenant_id, "doc": document_id, "rev": revision_id},
            ).lastrowid
        )


def test_orm_schema_matches_migrated_schema(tmp_path):
    orm_engine = create_engine(f"sqlite:///{tmp_path / 'orm.db'}")
    Base.metadata.create_all(orm_engine)
    try:
        orm_inspector = inspect(orm_engine)

        migrated_engine = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")
        _metadata_without_m4_objects().create_all(migrated_engine)
        migration = _migration()
        try:
            _run_migration_step(migrated_engine, migration, "upgrade")
            migrated_inspector = inspect(migrated_engine)
        finally:
            migrated_engine.dispose()

        for table in ("policy_revisions", "policy_revision_changes", "document_links"):
            orm_columns = {c["name"] for c in orm_inspector.get_columns(table)}
            migrated_columns = {
                c["name"] for c in migrated_inspector.get_columns(table)
            }
            assert orm_columns == migrated_columns

            orm_names = _unique_and_index_names(orm_inspector, table)
            migrated_names = _unique_and_index_names(migrated_inspector, table)
            assert orm_names == migrated_names

            orm_fks = _foreign_keys_by_name(orm_inspector, table)
            migrated_fks = _foreign_keys_by_name(migrated_inspector, table)
            assert set(orm_fks) == set(migrated_fks)
            for name, fk in orm_fks.items():
                assert fk["referred_table"] == migrated_fks[name]["referred_table"]
                assert sorted(fk["constrained_columns"]) == sorted(
                    migrated_fks[name]["constrained_columns"]
                )
    finally:
        orm_engine.dispose()


def test_upgrade_is_idempotent_and_downgrade_restores_m3_shape(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'roundtrip.db'}")
    _metadata_without_m4_objects().create_all(engine)
    migration = _migration()
    try:
        _run_migration_step(engine, migration, "upgrade")
        # create_all-tolerant upgrade must not fail when re-run.
        _run_migration_step(engine, migration, "upgrade")

        inspector = inspect(engine)
        for table in M4_TABLES:
            assert inspector.has_table(table)
        for index_name in M4_UNIQUE_INDEXES:
            assert index_name in _unique_and_index_names(
                inspector, M4_UNIQUE_INDEXES[index_name]
            )
        revision_columns = {
            c["name"] for c in inspector.get_columns("policy_revisions")
        }
        assert M4_REVISION_COLUMNS <= revision_columns

        _run_migration_step(engine, migration, "downgrade")

        inspector = inspect(engine)
        for table in M4_TABLES:
            assert not inspector.has_table(table)
        revision_columns = {
            c["name"] for c in inspector.get_columns("policy_revisions")
        }
        assert revision_columns == M3_REVISION_COLUMNS
        assert M3_REVISION_CHECKS <= _check_names(inspector, "policy_revisions")
        assert M3_REVISION_UNIQUES <= _unique_and_index_names(
            inspector, "policy_revisions"
        )
        for index_name in M4_UNIQUE_INDEXES:
            assert index_name not in _unique_and_index_names(
                inspector, M4_UNIQUE_INDEXES[index_name]
            )
        assert TERM_INDEX in _unique_and_index_names(inspector, "policy_terms")

        # The M3 self-FK must survive both rewrites with identical shape.
        # Asserted through PRAGMA foreign_key_list: SQLite's named-FK
        # reflection is SQL-text parsing and not order-stable, while the
        # pragma reports the enforced definition.
        with engine.connect() as connection:
            pragma_rows = connection.exec_driver_sql(
                "PRAGMA foreign_key_list(policy_revisions)"
            ).fetchall()
        # Group rows by FK id and keep groups referencing policy_revisions
        # with three columns including previous_revision_id.
        groups: dict[int, list] = {}
        for row in pragma_rows:
            if row[2] == "policy_revisions":
                groups.setdefault(row[0], []).append(row)
        self_fk_group = next(
            (
                rows
                for rows in groups.values()
                if {row[3] for row in rows}
                == {"tenant_id", "policy_term_id", "previous_revision_id"}
            ),
            None,
        )
        assert self_fk_group is not None
        assert {row[6] for row in self_fk_group} == {"RESTRICT"}
    finally:
        engine.dispose()


def test_predecessor_chain_survives_batch_rewrite(migrated_engine):
    engine, _migration_module = migrated_engine
    term_id = _add_term(engine, tenant_id=7)
    predecessor_id = _insert_revision(
        engine, tenant_id=7, term_id=term_id, revision_number=1
    )

    # A successor is accepted after the batch rewrite of policy_revisions.
    successor_id = _insert_revision(
        engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=2,
        previous_revision_id=predecessor_id,
    )
    assert successor_id > predecessor_id

    # Predecessor deletion is still restricted through the surviving self-FK.
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM policy_revisions WHERE id = :id"),
                {"id": predecessor_id},
            )


def test_cross_tenant_source_document_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    foreign_term = _add_term(foreign_key_engine, tenant_id=8)
    foreign_document = _add_document(foreign_key_engine, tenant_id=8, term_id=foreign_term)

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=1,
            source_document_id=foreign_document,
        )


def test_cross_tenant_source_run_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    foreign_term = _add_term(foreign_key_engine, tenant_id=8)
    foreign_document = _add_document(foreign_key_engine, tenant_id=8, term_id=foreign_term)
    foreign_run = _add_run(foreign_key_engine, tenant_id=8, document_id=foreign_document)

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=1,
            source_document_id=document_id,
            source_extraction_run_id=foreign_run,
        )


def test_run_without_document_rejected_by_check(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    run_id = _add_run(foreign_key_engine, tenant_id=7, document_id=document_id)

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_revision(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=1,
            source_extraction_run_id=run_id,
        )


def test_duplicate_change_to_revision_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    revision_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )
    _insert_change(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        from_revision_id=None,
        to_revision_id=revision_id,
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_change(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_id,
            from_revision_id=revision_id,
            to_revision_id=revision_id,
        )


def test_change_endpoints_must_share_declared_tenant_and_term(foreign_key_engine):
    term_a = _add_term(foreign_key_engine, tenant_id=7)
    term_b = _add_term(foreign_key_engine, tenant_id=7)
    revision_b = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_b, revision_number=1
    )

    # Same tenant, different term: rejected.
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_change(
            foreign_key_engine,
            tenant_id=7,
            term_id=term_a,
            from_revision_id=None,
            to_revision_id=revision_b,
        )

    revision_a = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_a, revision_number=1
    )
    # Foreign-tenant target: rejected.
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_change(
            foreign_key_engine,
            tenant_id=9,
            term_id=term_a,
            from_revision_id=None,
            to_revision_id=revision_a,
        )


def test_from_deletion_restricted_and_to_deletion_cascades(foreign_key_engine):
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
    _insert_change(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        from_revision_id=predecessor_id,
        to_revision_id=successor_id,
    )

    # The referenced `from` revision cannot be deleted.
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM policy_revisions WHERE id = :id"),
                {"id": predecessor_id},
            )

    # Deleting the leaf `to` revision cascades its change row.
    with foreign_key_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM policy_revisions WHERE id = :id"),
            {"id": successor_id},
        )
    with foreign_key_engine.connect() as connection:
        remaining = connection.execute(
            text("SELECT count(*) FROM policy_revision_changes")
        ).scalar_one()
    assert remaining == 0


def test_duplicate_revision_source_link_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    revision_id = _insert_revision(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=1,
        source_document_id=document_id,
    )
    _insert_source_link(
        foreign_key_engine, tenant_id=7, document_id=document_id, revision_id=revision_id
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_source_link(
            foreign_key_engine,
            tenant_id=7,
            document_id=document_id,
            revision_id=revision_id,
        )


def test_cross_tenant_document_link_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    revision_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )
    foreign_term = _add_term(foreign_key_engine, tenant_id=8)
    foreign_document = _add_document(foreign_key_engine, tenant_id=8, term_id=foreign_term)

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        _insert_source_link(
            foreign_key_engine,
            tenant_id=7,
            document_id=foreign_document,
            revision_id=revision_id,
        )


def test_leaf_revision_deletion_cascades_change_and_link(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    revision_id = _insert_revision(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=1,
        source_document_id=document_id,
    )
    _insert_change(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        from_revision_id=None,
        to_revision_id=revision_id,
    )
    _insert_source_link(
        foreign_key_engine, tenant_id=7, document_id=document_id, revision_id=revision_id
    )

    with foreign_key_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM policy_revisions WHERE id = :id"), {"id": revision_id}
        )
    with foreign_key_engine.connect() as connection:
        changes = connection.execute(
            text("SELECT count(*) FROM policy_revision_changes")
        ).scalar_one()
        links = connection.execute(
            text("SELECT count(*) FROM document_links")
        ).scalar_one()
    assert changes == 0
    assert links == 0


def test_source_document_and_run_deletion_restricted_while_referenced(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    run_id = _add_run(foreign_key_engine, tenant_id=7, document_id=document_id)
    _insert_revision(
        foreign_key_engine,
        tenant_id=7,
        term_id=term_id,
        revision_number=1,
        source_document_id=document_id,
        source_extraction_run_id=run_id,
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM documents WHERE id = :id"), {"id": document_id}
            )
    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM extraction_runs WHERE id = :id"), {"id": run_id}
            )


def test_non_source_link_role_rejected(foreign_key_engine):
    term_id = _add_term(foreign_key_engine, tenant_id=7)
    document_id = _add_document(foreign_key_engine, tenant_id=7, term_id=term_id)
    revision_id = _insert_revision(
        foreign_key_engine, tenant_id=7, term_id=term_id, revision_number=1
    )

    with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
        with foreign_key_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO document_links (tenant_id, document_id, "
                    "policy_revision_id, link_role) "
                    "VALUES (:tenant, :doc, :rev, 'attachment')"
                ),
                {"tenant": 7, "doc": document_id, "rev": revision_id},
            )


def _insert_m3_revision(
    engine,
    *,
    tenant_id: int,
    term_id: int,
    revision_number: int,
    previous_revision_id: int | None = None,
) -> int:
    """Insert a pre-M4 shaped revision row (no source provenance columns)."""
    statement = text(
        "INSERT INTO policy_revisions (tenant_id, policy_term_id, "
        "revision_number, previous_revision_id, snapshot_schema_version, "
        "canonical_snapshot, content_hash, change_kind, recorded_at, "
        "source_kind) VALUES (:tenant, :term, :number, :previous, "
        "'canonical-policy-snapshot/v1', '{}', :hash, 'initial', "
        "CURRENT_TIMESTAMP, 'manual')"
    ).bindparams(
        tenant=tenant_id,
        term=term_id,
        number=revision_number,
        previous=previous_revision_id,
        hash="a" * 64,
    )
    with engine.begin() as connection:
        return int(connection.execute(statement).lastrowid)


def _foreign_key_check_violations(engine) -> list:
    with engine.connect() as connection:
        return connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()


def _fk_enforced_engine(path):
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def _make_partial_compatibility_schema(engine) -> None:
    """M3-shaped tables plus what init_db() compatibility upgrades add.

    Nullable source columns and their query indexes are applied additively,
    but composite foreign keys and the implied-run check constraint cannot
    be created this way on an existing table.
    """

    _metadata_without_m4_objects().create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE policy_revisions ADD COLUMN source_document_id INTEGER"
        )
        connection.exec_driver_sql(
            "ALTER TABLE policy_revisions "
            "ADD COLUMN source_extraction_run_id INTEGER"
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_policy_revisions_tenant_id "
            "ON policy_revisions (tenant_id, id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_policy_revisions_source_document "
            "ON policy_revisions (tenant_id, source_document_id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_policy_revisions_source_run "
            "ON policy_revisions (tenant_id, source_extraction_run_id)"
        )


def test_populated_chain_upgrade_with_fk_enforcement_preserves_data(tmp_path):
    """A populated M3 chain upgrades cleanly while FK enforcement is active."""

    engine = _fk_enforced_engine(tmp_path / "populated.db")
    migration = _migration()
    try:
        _metadata_without_m4_objects().create_all(engine)
        term_id = _add_term(engine, tenant_id=7)
        first = _insert_m3_revision(
            engine, tenant_id=7, term_id=term_id, revision_number=1
        )
        second = _insert_m3_revision(
            engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=2,
            previous_revision_id=first,
        )
        third = _insert_m3_revision(
            engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=3,
            previous_revision_id=second,
        )

        # Every connection here runs with PRAGMA foreign_keys=ON; the batch
        # rewrite must temporarily lift enforcement and restore it.
        _run_migration_step(engine, migration, "upgrade")

        with engine.connect() as connection:
            remaining = connection.execute(
                text("SELECT count(*) FROM policy_revisions")
            ).scalar_one()
        assert remaining == 3
        assert not _foreign_key_check_violations(engine)

        inspector = inspect(engine)
        fk_names = {
            fk["name"] for fk in inspector.get_foreign_keys("policy_revisions")
        }
        assert {
            "fk_policy_revisions_source_document",
            "fk_policy_revisions_source_extraction_run",
        } <= fk_names
        check_names = {
            c["name"] for c in inspector.get_check_constraints("policy_revisions")
        }
        assert "ck_policy_revisions_source_run_implies_document" in check_names

        # The M3 self-FK still holds successors and restricts deletions.
        successor = _insert_revision(
            engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=4,
            previous_revision_id=third,
        )
        assert successor > third
        with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
            with engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM policy_revisions WHERE id = :id"),
                    {"id": first},
                )
    finally:
        engine.dispose()


def test_populated_downgrade_and_reupgrade_with_fk_enforcement(tmp_path):
    engine = _fk_enforced_engine(tmp_path / "roundtrip_populated.db")
    migration = _migration()
    try:
        _metadata_without_m4_objects().create_all(engine)
        term_id = _add_term(engine, tenant_id=7)
        document_id = _add_document(engine, tenant_id=7, term_id=term_id)
        first = _insert_m3_revision(
            engine, tenant_id=7, term_id=term_id, revision_number=1
        )
        second = _insert_m3_revision(
            engine,
            tenant_id=7,
            term_id=term_id,
            revision_number=2,
            previous_revision_id=first,
        )

        _run_migration_step(engine, migration, "upgrade")
        _insert_change(
            engine,
            tenant_id=7,
            term_id=term_id,
            from_revision_id=first,
            to_revision_id=second,
        )
        _insert_source_link(
            engine,
            tenant_id=7,
            document_id=document_id,
            revision_id=second,
        )

        _run_migration_step(engine, migration, "downgrade")

        inspector = inspect(engine)
        for table in ("document_links", "policy_revision_changes"):
            assert not inspector.has_table(table)
        revision_columns = {
            c["name"] for c in inspector.get_columns("policy_revisions")
        }
        assert revision_columns == M3_REVISION_COLUMNS
        with engine.connect() as connection:
            remaining = connection.execute(
                text("SELECT count(*) FROM policy_revisions")
            ).scalar_one()
        assert remaining == 2
        assert not _foreign_key_check_violations(engine)

        # Re-upgrading the downgraded database restores full M4 parity.
        _run_migration_step(engine, migration, "upgrade")
        inspector = inspect(engine)
        revision_columns = {
            c["name"] for c in inspector.get_columns("policy_revisions")
        }
        assert M4_REVISION_COLUMNS <= revision_columns
        fk_names = {
            fk["name"] for fk in inspector.get_foreign_keys("policy_revisions")
        }
        assert {
            "fk_policy_revisions_source_document",
            "fk_policy_revisions_source_extraction_run",
        } <= fk_names
        assert not _foreign_key_check_violations(engine)
    finally:
        engine.dispose()


def test_partial_compatibility_schema_is_repaired_by_upgrade(tmp_path):
    """init_db()-style additive pieces get their constraints completed."""

    engine = _fk_enforced_engine(tmp_path / "partial.db")
    migration = _migration()
    try:
        _make_partial_compatibility_schema(engine)

        _run_migration_step(engine, migration, "upgrade")

        inspector = inspect(engine)
        fk_names = {
            fk["name"] for fk in inspector.get_foreign_keys("policy_revisions")
        }
        assert {
            "fk_policy_revisions_source_document",
            "fk_policy_revisions_source_extraction_run",
        } <= fk_names
        check_names = {
            c["name"] for c in inspector.get_check_constraints("policy_revisions")
        }
        assert "ck_policy_revisions_source_run_implies_document" in check_names
        index_names = {
            i["name"] for i in inspector.get_indexes("policy_revisions")
        }
        assert {
            "ix_policy_revisions_source_document",
            "ix_policy_revisions_source_run",
        } <= index_names
        assert not _foreign_key_check_violations(engine)

        # The repaired constraints are enforced.
        term_id = _add_term(engine, tenant_id=7)
        linked_document = _add_document(engine, tenant_id=7, term_id=term_id)
        run_id = _add_run(engine, tenant_id=7, document_id=linked_document)
        with pytest.raises(Exception):  # noqa: B017 - sqlite IntegrityError
            _insert_revision(
                engine,
                tenant_id=7,
                term_id=term_id,
                revision_number=1,
                source_extraction_run_id=run_id,
            )
    finally:
        engine.dispose()
