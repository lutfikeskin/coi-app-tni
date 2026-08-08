"""add candidate entity identity

Revision ID: r4s5t6u7v8w9
Revises: q3r4s5t6u7v8
Create Date: 2026-08-08

M07R-C: nullable entity_type / entity_key / ordinal on extraction_candidates
plus additive non-unique index for document/field/entity lookup. Forward-only;
no backfill. No uniqueness on identity columns.
"""

from alembic import op
import sqlalchemy as sa


revision = "r4s5t6u7v8w9"
down_revision = "q3r4s5t6u7v8"
branch_labels = None
depends_on = None

_ENTITY_INDEX = "ix_extraction_candidates_document_field_entity"


def upgrade():
    with op.batch_alter_table("extraction_candidates") as batch:
        batch.add_column(sa.Column("entity_type", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("entity_key", sa.Text(), nullable=True))
        batch.add_column(sa.Column("ordinal", sa.Integer(), nullable=True))
        batch.create_index(
            _ENTITY_INDEX,
            ["document_id", "field_name", "entity_type", "entity_key"],
        )


def downgrade():
    with op.batch_alter_table("extraction_candidates") as batch:
        batch.drop_index(_ENTITY_INDEX)
        batch.drop_column("ordinal")
        batch.drop_column("entity_key")
        batch.drop_column("entity_type")
