"""Persist manually added certificate holders."""

from alembic import op
import sqlalchemy as sa

revision = "s4t5u6v7w8x9"
down_revision = "r3s4t5u6v7w8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "coi_holders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("name_key", sa.String(), nullable=False),
        *(sa.Column(field, sa.String(), nullable=False) for field in ("address", "city", "state", "zip", "email")),
        sa.UniqueConstraint("tenant_id", "name_key", name="uq_coi_holders_tenant_name"),
        sa.CheckConstraint("tenant_id > 0", name="ck_coi_holders_tenant_positive"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_coi_holders_name_nonempty"),
    )


def downgrade() -> None:
    op.drop_table("coi_holders")
