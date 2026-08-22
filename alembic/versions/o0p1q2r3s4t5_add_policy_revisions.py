"""add immutable policy revisions

Revision ID: o0p1q2r3s4t5
Revises: n0o1p2q3r4s5
Create Date: 2026-07-30
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "o0p1q2r3s4t5"
down_revision: Union[str, Sequence[str], None] = "n0o1p2q3r4s5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TERM_INDEX = "uq_policy_terms_tenant_id"


def _existing_indexes(bind, table_name: str) -> set[str]:
    return {index["name"] for index in sa.inspect(bind).get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Tenant-safe parent target required by the composite term foreign key.
    if "policy_terms" in tables and _TERM_INDEX not in _existing_indexes(bind, "policy_terms"):
        op.create_index(_TERM_INDEX, "policy_terms", ["tenant_id", "id"], unique=True)

    if "policy_revisions" in tables:
        return

    op.create_table(
        "policy_revisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("policy_term_id", sa.Integer(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("previous_revision_id", sa.Integer(), nullable=True),
        sa.Column("snapshot_schema_version", sa.String(), nullable=False),
        sa.Column("canonical_snapshot", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("change_kind", sa.String(), nullable=False),
        sa.Column("effective_at", sa.DateTime(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(), nullable=False),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_system", sa.String(), nullable=True),
        sa.Column("source_occurred_at", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("source_correlation_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "policy_term_id"],
            ["policy_terms.tenant_id", "policy_terms.id"],
            ondelete="RESTRICT",
            name="fk_policy_revisions_term_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "policy_term_id", "previous_revision_id"],
            [
                "policy_revisions.tenant_id",
                "policy_revisions.policy_term_id",
                "policy_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_policy_revisions_previous_revision",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["app_users.id"],
            ondelete="SET NULL",
            name="fk_policy_revisions_actor_user",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "policy_term_id",
            "id",
            name="uq_policy_revisions_tenant_term_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "policy_term_id",
            "revision_number",
            name="uq_policy_revisions_revision_number",
        ),
        sa.CheckConstraint(
            "tenant_id > 0", name="ck_policy_revisions_tenant_positive"
        ),
        sa.CheckConstraint(
            "revision_number > 0", name="ck_policy_revisions_number_positive"
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64 AND content_hash = lower(content_hash)",
            name="ck_policy_revisions_hash_format",
        ),
        sa.CheckConstraint(
            "length(snapshot_schema_version) > 0",
            name="ck_policy_revisions_schema_version_nonempty",
        ),
        sa.CheckConstraint(
            "length(source_kind) > 0",
            name="ck_policy_revisions_source_nonempty",
        ),
        sa.CheckConstraint(
            "length(change_kind) > 0",
            name="ck_policy_revisions_change_nonempty",
        ),
        sa.CheckConstraint(
            "previous_revision_id IS NULL OR previous_revision_id <> id",
            name="ck_policy_revisions_no_self_predecessor",
        ),
    )
    op.create_index(
        "ix_policy_revisions_previous",
        "policy_revisions",
        ["previous_revision_id"],
    )
    op.create_index(
        "ix_policy_revisions_actor_user",
        "policy_revisions",
        ["actor_user_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("policy_revisions"):
        op.drop_table("policy_revisions")
    # Drop the index only after the table that requires it is gone.
    if _TERM_INDEX in _existing_indexes(bind, "policy_terms"):
        op.drop_index(_TERM_INDEX, table_name="policy_terms")
