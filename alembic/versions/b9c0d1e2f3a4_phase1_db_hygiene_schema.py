"""Phase 1 DB hygiene: multi-term policy uniqueness, tenant columns, FK/search indexes, BIGINT premiums, JSONB snapshot.

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-11-24

- Drops global UNIQUE(policy_number) on policies so renewals sharing a policy
  number across PolicyTerms, group/master certificates, and multi-tenant
  isolation work without collision.
- Adds policies.policy_number_normalized (backfilled via uppercase alphanumeric
  stripping), partial unique uq_policies_policy_term_id (WHERE policy_term_id
  IS NOT NULL), and unique uq_policy_terms_master_sequence on
  policy_terms(policy_master_id, term_sequence).
- Adds tenant_id (INTEGER NOT NULL DEFAULT 1) and tenant-scoped indexes to the
  10 core policy and identity tables.
- Adds missing FK and search indexes across policy, child, document, and
  party/account relationship tables.
- Adds nullable master_policy_number and certificate_number to policy_terms
  and policies, widens written_premium_cents and premium_delta_cents to BIGINT,
  and upgrades policy_revisions.canonical_snapshot to JSONB on PostgreSQL.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b9c0d1e2f3a4"
down_revision: str | Sequence[str] | None = "a8b9c0d1e2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQLITE_NAMING_CONVENTION = {
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}

_TENANT_ONLY_TABLES: tuple[str, ...] = (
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

_STANDARD_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    # policies: tenant, normalized policy number, master/certificate, FK & search
    ("ix_policies_tenant_id", "policies", ["tenant_id"]),
    (
        "ix_policies_tenant_policy_number_normalized",
        "policies",
        ["tenant_id", "policy_number_normalized"],
    ),
    ("ix_policies_policy_number_normalized", "policies", ["policy_number_normalized"]),
    (
        "ix_policies_tenant_master_certificate",
        "policies",
        ["tenant_id", "master_policy_number", "certificate_number"],
    ),
    ("ix_policies_customer_id", "policies", ["customer_id"]),
    ("ix_policies_account_id", "policies", ["account_id"]),
    ("ix_policies_policy_master_id", "policies", ["policy_master_id"]),
    ("ix_policies_policy_term_id", "policies", ["policy_term_id"]),
    ("ix_policies_insured_name", "policies", ["insured_name"]),
    # policy_terms & policy_transactions
    ("ix_policy_terms_policy_master_id", "policy_terms", ["policy_master_id"]),
    (
        "ix_policy_terms_tenant_master_certificate",
        "policy_terms",
        ["tenant_id", "master_policy_number", "certificate_number"],
    ),
    ("ix_policy_transactions_policy_term_id", "policy_transactions", ["policy_term_id"]),
    # policy child tables
    ("ix_vehicles_policy_id", "vehicles", ["policy_id"]),
    ("ix_vehicles_vin", "vehicles", ["vin"]),
    ("ix_vehicles_tenant_policy", "vehicles", ["tenant_id", "policy_id"]),
    ("ix_drivers_policy_id", "drivers", ["policy_id"]),
    ("ix_drivers_tenant_policy", "drivers", ["tenant_id", "policy_id"]),
    ("ix_coverages_policy_id", "coverages", ["policy_id"]),
    ("ix_coverages_vehicle_id", "coverages", ["vehicle_id"]),
    ("ix_coverages_tenant_policy", "coverages", ["tenant_id", "policy_id"]),
    ("ix_additional_interests_policy_id", "additional_interests", ["policy_id"]),
    (
        "ix_additional_interests_tenant_policy",
        "additional_interests",
        ["tenant_id", "policy_id"],
    ),
    # customers & customer_entities
    ("ix_customers_tenant_id", "customers", ["tenant_id"]),
    ("ix_customer_entities_customer_id", "customer_entities", ["customer_id"]),
    (
        "ix_customer_entities_tenant_customer",
        "customer_entities",
        ["tenant_id", "customer_id"],
    ),
    # endorsements, relationships, history
    ("ix_policy_endorsements_parent_policy_id", "policy_endorsements", ["parent_policy_id"]),
    (
        "ix_policy_endorsements_tenant_parent_policy",
        "policy_endorsements",
        ["tenant_id", "parent_policy_id"],
    ),
    ("ix_policy_relationships_policy_id", "policy_relationships", ["policy_id"]),
    (
        "ix_policy_relationships_related_policy_id",
        "policy_relationships",
        ["related_policy_id"],
    ),
    (
        "ix_policy_relationships_tenant_policy",
        "policy_relationships",
        ["tenant_id", "policy_id"],
    ),
    ("ix_policy_history_policy_id", "policy_history", ["policy_id"]),
    ("ix_policy_history_tenant_policy", "policy_history", ["tenant_id", "policy_id"]),
    # documents, extracted_fields, party/account roles
    ("ix_documents_policy_id", "documents", ["policy_id"]),
    ("ix_documents_policy_term_id", "documents", ["policy_term_id"]),
    ("ix_extracted_fields_document_id", "extracted_fields", ["document_id"]),
    ("ix_party_aliases_party_id", "party_aliases", ["party_id"]),
    ("ix_account_party_roles_party_id", "account_party_roles", ["party_id"]),
    ("ix_account_party_roles_account_id", "account_party_roles", ["account_id"]),
)


def _normalize_policy_number(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    normalized = re.sub(r"[^A-Z0-9]", "", cleaned.upper())
    return normalized or None


def _existing_columns(bind, table_name: str) -> set[str]:
    return {col["name"] for col in sa.inspect(bind).get_columns(table_name)}


def _existing_indexes(bind, table_name: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(bind).get_indexes(table_name)}


def _create_index_if_missing(
    bind,
    name: str,
    table_name: str,
    columns: list[str],
    *,
    unique: bool = False,
    **kwargs,
) -> None:
    if name not in _existing_indexes(bind, table_name):
        op.create_index(name, table_name, columns, unique=unique, **kwargs)


def _drop_index_if_exists(bind, name: str, table_name: str) -> None:
    if name in _existing_indexes(bind, table_name):
        op.drop_index(name, table_name=table_name)


def _batch_rewrite_with_sqlite_fk_safety(apply) -> None:
    """Run SQLite batch table rewrites safely even under PRAGMA foreign_keys=ON."""
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        apply()
        return

    context = op.get_context()
    was_enabled = False
    restored = False
    violations: list = []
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
                restored = bool(bind.exec_driver_sql("PRAGMA foreign_keys").scalar())
            violations = bind.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if was_enabled and not restored:
            raise RuntimeError(
                "could not restore SQLite foreign key enforcement after batch table rewrite"
            )
        if violations:
            raise RuntimeError(
                f"PRAGMA foreign_key_check reported {len(violations)} violation(s) after rewrite"
            )


def _policy_number_unique_constraints(bind) -> list[dict]:
    inspector = sa.inspect(bind)
    return [
        uq
        for uq in inspector.get_unique_constraints("policies")
        if list(uq.get("column_names") or []) == ["policy_number"]
    ]


def _policy_number_unique_indexes(bind) -> list[dict]:
    inspector = sa.inspect(bind)
    return [
        idx
        for idx in inspector.get_indexes("policies")
        if idx.get("unique") and list(idx.get("column_names") or []) == ["policy_number"]
    ]


def _upgrade_policies_table(bind) -> None:
    existing_cols = _existing_columns(bind, "policies")
    column_factories = [
        (
            "tenant_id",
            lambda: sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        ),
        (
            "policy_number_normalized",
            lambda: sa.Column("policy_number_normalized", sa.String(), nullable=True),
        ),
        (
            "master_policy_number",
            lambda: sa.Column("master_policy_number", sa.String(), nullable=True),
        ),
        (
            "certificate_number",
            lambda: sa.Column("certificate_number", sa.String(), nullable=True),
        ),
    ]
    missing_factories = [factory for name, factory in column_factories if name not in existing_cols]

    if bind.dialect.name == "sqlite":
        for idx in _policy_number_unique_indexes(bind):
            if idx.get("name"):
                op.drop_index(idx["name"], table_name="policies")

        unique_constraints = _policy_number_unique_constraints(bind)
        if unique_constraints:

            def _rewrite_policies() -> None:
                with op.batch_alter_table(
                    "policies",
                    naming_convention=_SQLITE_NAMING_CONVENTION,
                    recreate="always",
                ) as batch_op:
                    for uq in unique_constraints:
                        constraint_name = uq.get("name") or "uq_policies_policy_number"
                        batch_op.drop_constraint(constraint_name, type_="unique")
                    for factory in missing_factories:
                        batch_op.add_column(factory())

            _batch_rewrite_with_sqlite_fk_safety(_rewrite_policies)
        else:
            for factory in missing_factories:
                op.add_column("policies", factory())
    else:
        for uq in _policy_number_unique_constraints(bind):
            if uq.get("name"):
                op.drop_constraint(uq["name"], "policies", type_="unique")
        for idx in _policy_number_unique_indexes(bind):
            if idx.get("name"):
                op.drop_index(idx["name"], table_name="policies")
        for factory in missing_factories:
            op.add_column("policies", factory())

    rows = bind.execute(
        sa.text(
            "SELECT id, policy_number FROM policies "
            "WHERE policy_number IS NOT NULL AND policy_number_normalized IS NULL"
        )
    ).fetchall()
    for row_id, policy_number in rows:
        normalized = _normalize_policy_number(policy_number)
        if normalized is not None:
            bind.execute(
                sa.text(
                    "UPDATE policies SET policy_number_normalized = :normalized WHERE id = :id"
                ),
                {"normalized": normalized, "id": row_id},
            )


def _upgrade_policy_terms_and_transactions(bind) -> None:
    term_cols = _existing_columns(bind, "policy_terms")
    missing_term_factories = [
        factory
        for name, factory in (
            (
                "master_policy_number",
                lambda: sa.Column("master_policy_number", sa.String(), nullable=True),
            ),
            (
                "certificate_number",
                lambda: sa.Column("certificate_number", sa.String(), nullable=True),
            ),
        )
        if name not in term_cols
    ]

    if bind.dialect.name == "sqlite":

        def _rewrite_terms_and_txns() -> None:
            with op.batch_alter_table("policy_terms") as batch_op:
                for factory in missing_term_factories:
                    batch_op.add_column(factory())
                batch_op.alter_column(
                    "written_premium_cents",
                    existing_type=sa.Integer(),
                    type_=sa.BigInteger(),
                    existing_nullable=True,
                )
            with op.batch_alter_table("policy_transactions") as batch_op:
                batch_op.alter_column(
                    "premium_delta_cents",
                    existing_type=sa.Integer(),
                    type_=sa.BigInteger(),
                    existing_nullable=True,
                )

        _batch_rewrite_with_sqlite_fk_safety(_rewrite_terms_and_txns)
        # Ensure the composite FK target index on policy_terms survives SQLite batch recreation.
        _create_index_if_missing(
            bind,
            "uq_policy_terms_tenant_id",
            "policy_terms",
            ["tenant_id", "id"],
            unique=True,
        )
    else:
        for factory in missing_term_factories:
            op.add_column("policy_terms", factory())
        op.alter_column(
            "policy_terms",
            "written_premium_cents",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=True,
        )
        op.alter_column(
            "policy_transactions",
            "premium_delta_cents",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=True,
        )


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Policies: drop global UNIQUE(policy_number), add tenant/normalized/master-cert columns,
    #    and deterministically backfill policy_number_normalized.
    _upgrade_policies_table(bind)

    # 2. Add tenant_id (NOT NULL DEFAULT 1) to remaining 9 core policy & identity tables.
    for table_name in _TENANT_ONLY_TABLES:
        if "tenant_id" not in _existing_columns(bind, table_name):
            op.add_column(
                table_name,
                sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
            )

    # 3. Add master/certificate columns on policy_terms and widen premium cents to BIGINT.
    _upgrade_policy_terms_and_transactions(bind)

    # 4. Upgrade policy_revisions.canonical_snapshot to JSONB on PostgreSQL (no-op on SQLite).
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "policy_revisions",
            "canonical_snapshot",
            existing_type=sa.JSON(),
            type_=postgresql.JSONB(astext_type=sa.Text()),
            existing_nullable=False,
            postgresql_using="canonical_snapshot::jsonb",
        )

    # 5. Unique & partial-unique constraints/indexes.
    _create_index_if_missing(
        bind,
        "uq_policies_policy_term_id",
        "policies",
        ["policy_term_id"],
        unique=True,
        postgresql_where=sa.text("policy_term_id IS NOT NULL"),
        sqlite_where=sa.text("policy_term_id IS NOT NULL"),
    )
    _create_index_if_missing(
        bind,
        "uq_policy_terms_master_sequence",
        "policy_terms",
        ["policy_master_id", "term_sequence"],
        unique=True,
    )

    # 6. Tenant, normalized policy number, master/certificate, and FK/search indexes.
    for index_name, table_name, columns in _STANDARD_INDEXES:
        _create_index_if_missing(bind, index_name, table_name, columns, unique=False)


def downgrade() -> None:
    bind = op.get_bind()

    # 1. Drop all indexes created in upgrade().
    for index_name, table_name, _ in reversed(_STANDARD_INDEXES):
        _drop_index_if_exists(bind, index_name, table_name)
    _drop_index_if_exists(bind, "uq_policy_terms_master_sequence", "policy_terms")
    _drop_index_if_exists(bind, "uq_policies_policy_term_id", "policies")

    # 2. Revert policy_revisions.canonical_snapshot on PostgreSQL.
    if bind.dialect.name == "postgresql":
        op.alter_column(
            "policy_revisions",
            "canonical_snapshot",
            existing_type=postgresql.JSONB(astext_type=sa.Text()),
            type_=sa.JSON(),
            existing_nullable=False,
            postgresql_using="canonical_snapshot::json",
        )

    # 3. Revert policy_transactions & policy_terms column types and master/certificate columns.
    if bind.dialect.name == "sqlite":

        def _revert_terms_and_txns() -> None:
            with op.batch_alter_table("policy_transactions") as batch_op:
                batch_op.alter_column(
                    "premium_delta_cents",
                    existing_type=sa.BigInteger(),
                    type_=sa.Integer(),
                    existing_nullable=True,
                )
            term_cols = _existing_columns(bind, "policy_terms")
            with op.batch_alter_table("policy_terms") as batch_op:
                batch_op.alter_column(
                    "written_premium_cents",
                    existing_type=sa.BigInteger(),
                    type_=sa.Integer(),
                    existing_nullable=True,
                )
                if "certificate_number" in term_cols:
                    batch_op.drop_column("certificate_number")
                if "master_policy_number" in term_cols:
                    batch_op.drop_column("master_policy_number")

        _batch_rewrite_with_sqlite_fk_safety(_revert_terms_and_txns)
        _create_index_if_missing(
            bind,
            "uq_policy_terms_tenant_id",
            "policy_terms",
            ["tenant_id", "id"],
            unique=True,
        )
    else:
        op.alter_column(
            "policy_transactions",
            "premium_delta_cents",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=True,
        )
        op.alter_column(
            "policy_terms",
            "written_premium_cents",
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            existing_nullable=True,
        )
        term_cols = _existing_columns(bind, "policy_terms")
        if "certificate_number" in term_cols:
            op.drop_column("policy_terms", "certificate_number")
        if "master_policy_number" in term_cols:
            op.drop_column("policy_terms", "master_policy_number")

    # 4. Drop tenant_id from the 9 non-policies tables.
    for table_name in reversed(_TENANT_ONLY_TABLES):
        if "tenant_id" in _existing_columns(bind, table_name):
            if bind.dialect.name == "sqlite":

                def _drop_tenant_col(tbl: str = table_name) -> None:
                    with op.batch_alter_table(tbl) as batch_op:
                        batch_op.drop_column("tenant_id")

                _batch_rewrite_with_sqlite_fk_safety(_drop_tenant_col)
            else:
                op.drop_column(table_name, "tenant_id")

    # 5. Revert policies columns and restore global UNIQUE(policy_number).
    policy_cols = _existing_columns(bind, "policies")
    drop_cols = [
        col
        for col in (
            "certificate_number",
            "master_policy_number",
            "policy_number_normalized",
            "tenant_id",
        )
        if col in policy_cols
    ]
    if bind.dialect.name == "sqlite":

        def _revert_policies() -> None:
            with op.batch_alter_table("policies", recreate="always") as batch_op:
                for col in drop_cols:
                    batch_op.drop_column(col)
                batch_op.create_unique_constraint("policies_policy_number_key", ["policy_number"])

        _batch_rewrite_with_sqlite_fk_safety(_revert_policies)
    else:
        for col in drop_cols:
            op.drop_column("policies", col)
        op.create_unique_constraint("policies_policy_number_key", "policies", ["policy_number"])
