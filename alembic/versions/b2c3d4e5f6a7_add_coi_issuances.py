"""add COI delivery issuance ledger

Revision ID: b2c3d4e5f6a7
Revises: d0e1f2a3b4c5
"""

from alembic import op
import sqlalchemy as sa


revision = "b2c3d4e5f6a7"
down_revision = "d0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coi_issuances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("policy_id", sa.Integer(), nullable=True),
        sa.Column("customer_id", sa.Integer(), nullable=True),
        sa.Column("additional_interest_id", sa.Integer(), nullable=True),
        sa.Column("policy_number", sa.String(), nullable=True),
        sa.Column("insured_name", sa.String(), nullable=True),
        sa.Column("holder_name", sa.String(), nullable=False),
        sa.Column("holder_name_key", sa.String(), nullable=False),
        sa.Column("holder_address", sa.String(), nullable=True),
        sa.Column("interest_type", sa.String(), nullable=False),
        sa.Column("delivery_channel", sa.String(), nullable=False),
        sa.Column("batch_uuid", sa.String(length=36), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_email", sa.String(), nullable=True),
        sa.Column("correlation_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["policy_id"], ["policies.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["additional_interest_id"],
            ["additional_interests.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_coi_issuances_issued_at", "coi_issuances", ["issued_at"])
    op.create_index("ix_coi_issuances_holder_name_key", "coi_issuances", ["holder_name_key"])
    op.create_index("ix_coi_issuances_interest_type", "coi_issuances", ["interest_type"])
    op.create_index("ix_coi_issuances_delivery_channel", "coi_issuances", ["delivery_channel"])
    op.create_index("ix_coi_issuances_batch_uuid", "coi_issuances", ["batch_uuid"])
    op.create_index("ix_coi_issuances_correlation_id", "coi_issuances", ["correlation_id"])
    op.create_index(
        "ix_coi_issuances_holder_key_issued",
        "coi_issuances",
        ["holder_name_key", "issued_at"],
    )
    op.create_index(
        "ix_coi_issuances_policy_issued",
        "coi_issuances",
        ["policy_id", "issued_at"],
    )


def downgrade() -> None:
    op.drop_table("coi_issuances")
