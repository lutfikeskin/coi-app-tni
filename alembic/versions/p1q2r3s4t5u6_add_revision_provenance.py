"""add revision provenance (M4)

Revision ID: p1q2r3s4t5u6
Revises: o0p1q2r3s4t5
Create Date: 2026-08-02

Adds bounded predecessor-change metadata (`policy_revision_changes`), a
narrow revision-only `document_links` table, and nullable tenant-safe source
document / extraction run columns on `policy_revisions`. Existing M3 rows are
never backfilled; only newly created revisions carry provenance.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "p1q2r3s4t5u6"
down_revision: Union[str, Sequence[str], None] = "o0p1q2r3s4t5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Composite tenant-safe FK targets required by the new source foreign keys.
# These are unique indexes (not table-level constraints) so PostgreSQL never
# rewrites the parent tables and SQLite keeps the M3 self-FK intact.
_PARENT_INDEXES = (
    ("uq_documents_tenant_id", "documents", ["tenant_id", "id"]),
    (
        "uq_extraction_runs_tenant_id",
        "extraction_runs",
        ["tenant_id", "id"],
    ),
    (
        "uq_policy_revisions_tenant_id",
        "policy_revisions",
        ["tenant_id", "id"],
    ),
)

_REVISION_SOURCE_COLUMNS = (
    sa.Column("source_document_id", sa.Integer(), nullable=True),
    sa.Column("source_extraction_run_id", sa.Integer(), nullable=True),
)
_REVISION_SOURCE_FKS = (
    ("fk_policy_revisions_source_document", "source_document_id", "documents"),
    (
        "fk_policy_revisions_source_extraction_run",
        "source_extraction_run_id",
        "extraction_runs",
    ),
)
_REVISION_SOURCE_CHECK = "ck_policy_revisions_source_run_implies_document"
_REVISION_SOURCE_INDEXES = (
    ("ix_policy_revisions_source_document", ["tenant_id", "source_document_id"]),
    (
        "ix_policy_revisions_source_run",
        ["tenant_id", "source_extraction_run_id"],
    ),
)


def _existing_indexes(bind, table_name: str) -> set[str]:
    return {index["name"] for index in sa.inspect(bind).get_indexes(table_name)}


def _has_table(bind, table_name: str) -> bool:
    return sa.inspect(bind).has_table(table_name)


def _batch_rewrite_with_sqlite_fk_safety(apply) -> None:
    """Rewrite ``policy_revisions`` safely even under FK enforcement.

    Dropping the populated self-referencing table fails its implicit delete
    while ``PRAGMA foreign_keys=ON`` is active, so the SQLite batch rewrite
    must run with enforcement disabled. SQLite ignores the pragma inside a
    transaction, so it is toggled through an autocommit block; integrity of
    the rewritten table is verified with ``PRAGMA foreign_key_check`` after
    enforcement is restored.
    """

    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        apply()
        return

    context = op.get_context()
    violations: list = []
    was_enabled = False
    restored = False
    with context.autocommit_block():
        was_enabled = bool(bind.exec_driver_sql("PRAGMA foreign_keys").scalar())
        if was_enabled:
            bind.exec_driver_sql("PRAGMA foreign_keys=OFF")
    try:
        apply()
    finally:
        with context.autocommit_block():
            if was_enabled:
                bind.exec_driver_sql("PRAGMA foreign_keys=ON")
                restored = bool(
                    bind.exec_driver_sql("PRAGMA foreign_keys").scalar()
                )
            violations = bind.exec_driver_sql(
                "PRAGMA foreign_key_check"
            ).fetchall()
        if was_enabled and not restored:
            raise RuntimeError(
                "could not restore SQLite foreign key enforcement after "
                "rewriting policy_revisions"
            )
        if violations:
            raise RuntimeError(
                "PRAGMA foreign_key_check reported violations after "
                "rewriting policy_revisions"
            )


def _revision_source_constraints_present(inspector) -> tuple[bool, bool]:
    """Report (foreign keys present, check constraint present)."""

    foreign_keys = {
        fk.get("name") for fk in inspector.get_foreign_keys("policy_revisions")
    }
    checks = {
        c["name"] for c in inspector.get_check_constraints("policy_revisions")
    }
    return (
        all(name in foreign_keys for name, _, _ in _REVISION_SOURCE_FKS),
        _REVISION_SOURCE_CHECK in checks,
    )


def _add_revision_source_columns() -> None:
    """One explicit batch rewrite adds all policy_revisions source pieces.

    The batch recreates the reflected table on SQLite, which preserves the
    named M3 self-FK, checks, and uniques; the three parent indexes above are
    created outside the batch so the composite FKs have valid targets.
    """

    def apply() -> None:
        with op.batch_alter_table("policy_revisions") as batch:
            for column in _REVISION_SOURCE_COLUMNS:
                batch.add_column(column.copy())
            for name, local_col, target_table in _REVISION_SOURCE_FKS:
                batch.create_foreign_key(
                    name,
                    target_table,
                    ["tenant_id", local_col],
                    ["tenant_id", "id"],
                    ondelete="RESTRICT",
                )
            batch.create_check_constraint(
                _REVISION_SOURCE_CHECK,
                "source_extraction_run_id IS NULL OR source_document_id IS NOT NULL",
            )
        for index_name, columns in _REVISION_SOURCE_INDEXES:
            op.create_index(index_name, "policy_revisions", columns)

    _batch_rewrite_with_sqlite_fk_safety(apply)


def _repair_missing_revision_source_constraints() -> None:
    """Complete a partially upgraded ``policy_revisions`` table.

    Compatibility initialization can add the nullable source columns and
    their query indexes without the composite foreign keys or the implied-
    run check constraint. This adds exactly the missing pieces so the schema
    reaches full migration parity instead of being skipped by upgrade().
    """

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_foreign_keys = {
        fk.get("name") for fk in inspector.get_foreign_keys("policy_revisions")
    }
    missing_fks = [
        fk
        for fk in _REVISION_SOURCE_FKS
        if fk[0] not in existing_foreign_keys
    ]
    existing_checks = {
        c["name"] for c in inspector.get_check_constraints("policy_revisions")
    }
    missing_check = _REVISION_SOURCE_CHECK not in existing_checks
    existing_indexes = _existing_indexes(bind, "policy_revisions")
    missing_indexes = [
        (name, columns)
        for name, columns in _REVISION_SOURCE_INDEXES
        if name not in existing_indexes
    ]
    if not missing_fks and not missing_check and not missing_indexes:
        return

    def apply() -> None:
        if missing_fks or missing_check:
            with op.batch_alter_table("policy_revisions") as batch:
                for name, local_col, target_table in missing_fks:
                    batch.create_foreign_key(
                        name,
                        target_table,
                        ["tenant_id", local_col],
                        ["tenant_id", "id"],
                        ondelete="RESTRICT",
                    )
                if missing_check:
                    batch.create_check_constraint(
                        _REVISION_SOURCE_CHECK,
                        "source_extraction_run_id IS NULL OR "
                        "source_document_id IS NOT NULL",
                    )
        for index_name, columns in missing_indexes:
            op.create_index(index_name, "policy_revisions", columns)

    _batch_rewrite_with_sqlite_fk_safety(apply)


def _drop_revision_source_columns() -> None:
    """Drop whatever source-provenance pieces exist, tolerating partial state."""

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {
        column["name"] for column in inspector.get_columns("policy_revisions")
    }
    source_columns = [
        column_name
        for column_name in reversed(
            [column.name for column in _REVISION_SOURCE_COLUMNS]
        )
        if column_name in existing_columns
    ]
    existing_indexes = _existing_indexes(bind, "policy_revisions")
    existing_checks = {
        c["name"] for c in inspector.get_check_constraints("policy_revisions")
    }
    existing_foreign_keys = {
        fk.get("name") for fk in inspector.get_foreign_keys("policy_revisions")
    }
    if not any(
        (
            source_columns,
            {name for name, _ in _REVISION_SOURCE_INDEXES}
            & existing_indexes,
            {_REVISION_SOURCE_CHECK} & existing_checks,
            {name for name, _, _ in _REVISION_SOURCE_FKS}
            & existing_foreign_keys,
        )
    ):
        return

    def apply() -> None:
        with op.batch_alter_table("policy_revisions") as batch:
            for index_name, _columns in reversed(_REVISION_SOURCE_INDEXES):
                if index_name in existing_indexes:
                    batch.drop_index(index_name)
            if _REVISION_SOURCE_CHECK in existing_checks:
                batch.drop_constraint(_REVISION_SOURCE_CHECK, type_="check")
            for name, _, _ in reversed(_REVISION_SOURCE_FKS):
                if name in existing_foreign_keys:
                    batch.drop_constraint(name, type_="foreignkey")
            for column_name in source_columns:
                batch.drop_column(column_name)

    _batch_rewrite_with_sqlite_fk_safety(apply)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # 1. Tenant-safe composite FK targets. Idempotent like the M3 migration.
    for name, table, columns in _PARENT_INDEXES:
        if table in tables and name not in _existing_indexes(bind, table):
            op.create_index(name, table, columns, unique=True)

    # 2. Source provenance columns and constraints on policy_revisions.
    # A compatibility-initialized database may already carry the nullable
    # source columns without their constraints; such partial schemas are
    # repaired to full migration parity instead of being skipped.
    if "policy_revisions" in tables:
        inspector = sa.inspect(bind)
        existing_columns = {
            column["name"] for column in inspector.get_columns("policy_revisions")
        }
        columns_present = {
            "source_document_id",
            "source_extraction_run_id",
        } <= existing_columns
        if not columns_present:
            _add_revision_source_columns()
        else:
            foreign_keys_present, check_present = (
                _revision_source_constraints_present(inspector)
            )
            if not (foreign_keys_present and check_present):
                _repair_missing_revision_source_constraints()

    # 3. Bounded change metadata and the narrow source-link table.
    if "policy_revision_changes" not in tables:
        op.create_table(
            "policy_revision_changes",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("policy_term_id", sa.Integer(), nullable=False),
            sa.Column("from_revision_id", sa.Integer(), nullable=True),
            sa.Column("to_revision_id", sa.Integer(), nullable=False),
            sa.Column("changed_paths", sa.JSON(), nullable=False),
            sa.Column("change_summary_json", sa.JSON(), nullable=False),
            sa.ForeignKeyConstraint(
                ["tenant_id", "policy_term_id"],
                ["policy_terms.tenant_id", "policy_terms.id"],
                ondelete="RESTRICT",
                name="fk_policy_revision_changes_term_tenant",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "policy_term_id", "from_revision_id"],
                [
                    "policy_revisions.tenant_id",
                    "policy_revisions.policy_term_id",
                    "policy_revisions.id",
                ],
                ondelete="RESTRICT",
                name="fk_policy_revision_changes_from_revision",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "policy_term_id", "to_revision_id"],
                [
                    "policy_revisions.tenant_id",
                    "policy_revisions.policy_term_id",
                    "policy_revisions.id",
                ],
                ondelete="CASCADE",
                name="fk_policy_revision_changes_to_revision",
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id",
                "to_revision_id",
                name="uq_policy_revision_changes_to_revision",
            ),
            sa.CheckConstraint(
                "tenant_id > 0",
                name="ck_policy_revision_changes_tenant_positive",
            ),
            sa.CheckConstraint(
                "from_revision_id IS NULL OR from_revision_id <> to_revision_id",
                name="ck_policy_revision_changes_distinct_endpoints",
            ),
        )
        op.create_index(
            "ix_policy_revision_changes_from_revision",
            "policy_revision_changes",
            ["from_revision_id"],
        )
        op.create_index(
            "ix_policy_revision_changes_term",
            "policy_revision_changes",
            ["tenant_id", "policy_term_id"],
        )

    if "document_links" not in tables:
        op.create_table(
            "document_links",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("document_id", sa.Integer(), nullable=False),
            sa.Column("policy_revision_id", sa.Integer(), nullable=False),
            sa.Column("link_role", sa.String(), nullable=False),
            sa.ForeignKeyConstraint(
                ["tenant_id", "document_id"],
                ["documents.tenant_id", "documents.id"],
                ondelete="CASCADE",
                name="fk_document_links_document_tenant",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "policy_revision_id"],
                ["policy_revisions.tenant_id", "policy_revisions.id"],
                ondelete="CASCADE",
                name="fk_document_links_revision_tenant",
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id",
                "policy_revision_id",
                name="uq_document_links_revision_source",
            ),
            sa.CheckConstraint(
                "link_role = 'source'", name="ck_document_links_source_role"
            ),
        )
        op.create_index(
            "ix_document_links_document",
            "document_links",
            ["tenant_id", "document_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()

    # 1. Drop dependent tables first (links, then changes).
    if _has_table(bind, "document_links"):
        op.drop_table("document_links")
    if _has_table(bind, "policy_revision_changes"):
        op.drop_table("policy_revision_changes")

    # 2. Remove source columns and their constraints from policy_revisions.
    # Each piece is dropped only when present so partially upgraded tables
    # downgrade cleanly too.
    if _has_table(bind, "policy_revisions"):
        _drop_revision_source_columns()

    # 3. Drop only the composite targets introduced by this migration. The
    # M3 uniques (uq_policy_revisions_tenant_term_id,
    # uq_policy_revisions_revision_number) and uq_policy_terms_tenant_id
    # must survive the downgrade untouched.
    for name, table, _columns in reversed(_PARENT_INDEXES):
        if name in _existing_indexes(bind, table):
            op.drop_index(name, table_name=table)
