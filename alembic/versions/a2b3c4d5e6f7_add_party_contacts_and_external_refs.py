"""add external_references and party_contact_points

Revision ID: a2b3c4d5e6f7
Revises: z1a2b3c4d5e6
Create Date: 2026-09-29
"""

import sqlalchemy as sa

from alembic import op

revision = "a2b3c4d5e6f7"
down_revision = "z1a2b3c4d5e6"
branch_labels = None
depends_on = None

_PARENT_INDEXES = (
    ("uq_parties_tenant_id", "parties"),
    ("uq_accounts_tenant_id", "accounts"),
)


def _existing_indexes(bind, table_name: str) -> set[str]:
    return {index["name"] for index in sa.inspect(bind).get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    # Tenant-safe composite foreign key targets, built as plain unique indexes
    # (not constraints) so PostgreSQL does not rewrite the parent tables.
    for index_name, table_name in _PARENT_INDEXES:
        if table_name in tables and index_name not in _existing_indexes(bind, table_name):
            op.create_index(index_name, table_name, ["tenant_id", "id"], unique=True)

    if "external_references" not in tables:
        op.create_table(
            "external_references",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("source_system", sa.String(length=32), nullable=False),
            sa.Column("external_type", sa.String(length=32), nullable=False),
            sa.Column("external_id", sa.String(length=64), nullable=False),
            sa.Column("party_id", sa.Integer(), nullable=True),
            sa.Column("account_id", sa.Integer(), nullable=True),
            sa.Column("first_seen_at", sa.DateTime(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["tenant_id", "party_id"],
                ["parties.tenant_id", "parties.id"],
                ondelete="RESTRICT",
                name="fk_external_references_party_tenant",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "account_id"],
                ["accounts.tenant_id", "accounts.id"],
                ondelete="RESTRICT",
                name="fk_external_references_account_tenant",
            ),
            sa.CheckConstraint("tenant_id > 0", name="ck_external_references_tenant_positive"),
            sa.CheckConstraint(
                "length(source_system) > 0", name="ck_external_references_source_nonempty"
            ),
            sa.CheckConstraint(
                "length(external_type) > 0", name="ck_external_references_type_nonempty"
            ),
            sa.CheckConstraint(
                "length(external_id) > 0", name="ck_external_references_id_nonempty"
            ),
            sa.CheckConstraint(
                "(party_id IS NULL) <> (account_id IS NULL)",
                name="ck_external_references_one_target",
            ),
        )
        op.create_index(
            "uq_external_references_source",
            "external_references",
            ["tenant_id", "source_system", "external_type", "external_id"],
            unique=True,
        )
        op.create_index(
            "ix_external_references_party", "external_references", ["tenant_id", "party_id"]
        )
        op.create_index(
            "ix_external_references_account", "external_references", ["tenant_id", "account_id"]
        )

    if "party_contact_points" not in tables:
        op.create_table(
            "party_contact_points",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("party_id", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=16), nullable=False),
            sa.Column("value", sa.String(length=320), nullable=False),
            sa.Column("normalized_value", sa.String(length=320), nullable=False),
            sa.Column("label", sa.String(length=32), nullable=True),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("source", sa.String(length=32), nullable=False),
            sa.Column("first_seen_at", sa.DateTime(), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["tenant_id", "party_id"],
                ["parties.tenant_id", "parties.id"],
                ondelete="CASCADE",
                name="fk_party_contact_points_party_tenant",
            ),
            sa.CheckConstraint("tenant_id > 0", name="ck_party_contact_points_tenant_positive"),
            sa.CheckConstraint("kind IN ('phone', 'email')", name="ck_party_contact_points_kind"),
            sa.CheckConstraint("length(value) > 0", name="ck_party_contact_points_value_nonempty"),
            sa.CheckConstraint(
                "length(normalized_value) > 0",
                name="ck_party_contact_points_normalized_nonempty",
            ),
            sa.CheckConstraint(
                "length(source) > 0", name="ck_party_contact_points_source_nonempty"
            ),
        )
        op.create_index(
            "uq_party_contact_points_active",
            "party_contact_points",
            ["tenant_id", "party_id", "kind", "normalized_value", "source"],
            unique=True,
            postgresql_where=sa.text("ended_at IS NULL"),
            sqlite_where=sa.text("ended_at IS NULL"),
        )
        op.create_index(
            "uq_party_contact_points_primary",
            "party_contact_points",
            ["tenant_id", "party_id", "kind"],
            unique=True,
            postgresql_where=sa.text("is_primary AND ended_at IS NULL"),
            sqlite_where=sa.text("is_primary = 1 AND ended_at IS NULL"),
        )
        op.create_index(
            "ix_party_contact_points_lookup",
            "party_contact_points",
            ["tenant_id", "kind", "normalized_value"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table_name in ("party_contact_points", "external_references"):
        if inspector.has_table(table_name):
            op.drop_table(table_name)
    # Drop the parent indexes only after the tables that require them are gone.
    for index_name, table_name in _PARENT_INDEXES:
        if index_name in _existing_indexes(bind, table_name):
            op.drop_index(index_name, table_name=table_name)
