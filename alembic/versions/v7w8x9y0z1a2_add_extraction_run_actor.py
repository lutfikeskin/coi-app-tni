"""record the acting user on extraction runs

Revision ID: v7w8x9y0z1a2
Revises: u6v7w8x9y0z1

Adds a nullable ``actor_user_id`` to ``extraction_runs`` so the Process
Policies history can be scoped to the operator who uploaded the document.
Existing rows keep NULL and remain visible only to telemetry readers.
"""

import sqlalchemy as sa

from alembic import op

revision = "v7w8x9y0z1a2"
down_revision = "u6v7w8x9y0z1"
branch_labels = None
depends_on = None

_FK_NAME = "fk_extraction_runs_actor_user_id"
_INDEX_NAME = "ix_extraction_runs_actor_started"


def upgrade() -> None:
    with op.batch_alter_table("extraction_runs") as batch_op:
        batch_op.add_column(sa.Column("actor_user_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            _FK_NAME,
            "app_users",
            ["actor_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(_INDEX_NAME, ["actor_user_id", "started_at"])


def downgrade() -> None:
    with op.batch_alter_table("extraction_runs") as batch_op:
        batch_op.drop_index(_INDEX_NAME)
        batch_op.drop_constraint(_FK_NAME, type_="foreignkey")
        batch_op.drop_column("actor_user_id")
