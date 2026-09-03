"""add document issuance history

Revision ID: q2r3s4t5u6v7
Revises: p1q2r3s4t5u6
Create Date: 2026-09-03

Append-only printed/delivered certificate records. Current additional_interests
rows remain the policy projection; this table counts each issuance.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "q2r3s4t5u6v7"
down_revision: Union[str, Sequence[str], None] = "p1q2r3s4t5u6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "document_issuances" in inspector.get_table_names():
        return

    op.create_table(
        "document_issuances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("policy_id", sa.Integer(), nullable=True),
        sa.Column("customer_id", sa.Integer(), nullable=True),
        sa.Column("additional_interest_id", sa.Integer(), nullable=True),
        sa.Column("holder_name", sa.String(), nullable=False),
        sa.Column("holder_name_key", sa.String(), nullable=False),
        sa.Column("holder_address", sa.String(), nullable=True),
        sa.Column("interest_type", sa.String(), nullable=True),
        sa.Column("document_kind", sa.String(), nullable=False),
        sa.Column("delivery_channel", sa.String(), nullable=False),
        sa.Column("batch_uuid", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(), nullable=True),
        sa.Column("correlation_id", sa.String(), nullable=True),
        sa.Column("source_table", sa.String(), nullable=True),
        sa.CheckConstraint("tenant_id > 0", name="ck_document_issuances_tenant_positive"),
        sa.CheckConstraint(
            "length(document_kind) > 0",
            name="ck_document_issuances_kind_nonempty",
        ),
        sa.CheckConstraint(
            "length(delivery_channel) > 0",
            name="ck_document_issuances_channel_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["policies.id"],
            ondelete="SET NULL",
            name="fk_document_issuances_policy",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            ondelete="SET NULL",
            name="fk_document_issuances_customer",
        ),
        sa.ForeignKeyConstraint(
            ["additional_interest_id"],
            ["additional_interests.id"],
            ondelete="SET NULL",
            name="fk_document_issuances_additional_interest",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["app_users.id"],
            ondelete="SET NULL",
            name="fk_document_issuances_actor",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_document_issuances_policy_issued",
        "document_issuances",
        ["tenant_id", "policy_id", "issued_at"],
    )
    op.create_index(
        "ix_document_issuances_holder_key",
        "document_issuances",
        ["tenant_id", "holder_name_key"],
    )
    op.create_index(
        "ix_document_issuances_batch_uuid",
        "document_issuances",
        ["batch_uuid"],
    )
    op.create_index(
        "ix_document_issuances_correlation_id",
        "document_issuances",
        ["correlation_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_issuances_correlation_id", table_name="document_issuances")
    op.drop_index("ix_document_issuances_batch_uuid", table_name="document_issuances")
    op.drop_index("ix_document_issuances_holder_key", table_name="document_issuances")
    op.drop_index("ix_document_issuances_policy_issued", table_name="document_issuances")
    op.drop_table("document_issuances")
