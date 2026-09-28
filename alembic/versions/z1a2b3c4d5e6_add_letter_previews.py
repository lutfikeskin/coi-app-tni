"""add letter_previews for owner-bound, expiring cancellation and No Loss PDFs

Revision ID: z1a2b3c4d5e6
Revises: y0z1a2b3c4d5
"""

import sqlalchemy as sa

from alembic import op

revision = "z1a2b3c4d5e6"
down_revision = "y0z1a2b3c4d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "letter_previews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("preview_uuid", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("byte_count", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "policy_id",
            sa.Integer(),
            sa.ForeignKey("policies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("insured_name", sa.String(), nullable=False, server_default=""),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("kind IN ('cancellation', 'no_loss')", name="ck_letter_previews_kind"),
        sa.CheckConstraint("byte_count >= 0", name="ck_letter_previews_byte_count_nonnegative"),
        sa.UniqueConstraint("preview_uuid", name="uq_letter_previews_uuid"),
        sa.UniqueConstraint("storage_key", name="uq_letter_previews_storage_key"),
    )
    op.create_index(
        "ix_letter_previews_owner_kind", "letter_previews", ["created_by_user_id", "kind"]
    )
    op.create_index("ix_letter_previews_expiry", "letter_previews", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_letter_previews_expiry", table_name="letter_previews")
    op.drop_index("ix_letter_previews_owner_kind", table_name="letter_previews")
    op.drop_table("letter_previews")
