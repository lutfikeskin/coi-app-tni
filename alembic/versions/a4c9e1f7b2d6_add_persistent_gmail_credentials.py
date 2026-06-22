"""add persistent Gmail OAuth credentials and Google subjects

Revision ID: a4c9e1f7b2d6
Revises: f8b2c4d6e9a1
"""

from alembic import op
import sqlalchemy as sa


revision = "a4c9e1f7b2d6"
down_revision = "f8b2c4d6e9a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("app_users") as batch_op:
        batch_op.add_column(sa.Column("google_subject", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("google_issuer", sa.String(), nullable=True))
        batch_op.create_index("ix_app_users_google_subject", ["google_subject"], unique=True)

    op.create_table(
        "gmail_oauth_credentials",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("app_user_id", sa.Integer(), nullable=False),
        sa.Column("authorized_email", sa.String(), nullable=False),
        sa.Column("google_subject", sa.String(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.LargeBinary(), nullable=False),
        sa.Column("granted_scopes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("last_refreshed_at", sa.DateTime(), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(), nullable=True),
        sa.Column("invalid_reason", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["app_user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("app_user_id"),
    )
    op.create_index(
        "ix_gmail_oauth_credentials_app_user_id",
        "gmail_oauth_credentials",
        ["app_user_id"],
        unique=True,
    )
    op.create_index(
        "ix_gmail_oauth_credentials_authorized_email",
        "gmail_oauth_credentials",
        ["authorized_email"],
    )
    op.create_index(
        "ix_gmail_oauth_credentials_google_subject",
        "gmail_oauth_credentials",
        ["google_subject"],
    )


def downgrade() -> None:
    op.drop_index("ix_gmail_oauth_credentials_google_subject", table_name="gmail_oauth_credentials")
    op.drop_index("ix_gmail_oauth_credentials_authorized_email", table_name="gmail_oauth_credentials")
    op.drop_index("ix_gmail_oauth_credentials_app_user_id", table_name="gmail_oauth_credentials")
    op.drop_table("gmail_oauth_credentials")
    with op.batch_alter_table("app_users") as batch_op:
        batch_op.drop_index("ix_app_users_google_subject")
        batch_op.drop_column("google_issuer")
        batch_op.drop_column("google_subject")
