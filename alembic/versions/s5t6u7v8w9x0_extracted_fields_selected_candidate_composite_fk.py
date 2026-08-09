"""add tenant-safe selected candidate foreign key to extracted fields"""

from alembic import op
import sqlalchemy as sa


revision = "s5t6u7v8w9x0"
down_revision = "r4s5t6u7v8w9"
branch_labels = None
depends_on = None


_SELECTED_CANDIDATE_FK = "fk_extracted_fields_selected_candidate"
_SELECTED_CANDIDATE_INDEX = "ix_extracted_fields_selected_candidate_id"
_TENANT_UNIQUE = "uq_extracted_fields_tenant_id"


def upgrade():
    # Add the column as nullable so legacy rows can be populated from their
    # document's tenant before the NOT NULL constraint is introduced.
    with op.batch_alter_table("extracted_fields") as batch:
        batch.add_column(sa.Column("tenant_id", sa.Integer(), nullable=True))

    op.execute(
        sa.text(
            "UPDATE extracted_fields "
            "SET tenant_id = ("
            "    SELECT documents.tenant_id "
            "    FROM documents "
            "    WHERE documents.id = extracted_fields.document_id"
            ") "
            "WHERE tenant_id IS NULL"
        )
    )
    remaining = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM extracted_fields WHERE tenant_id IS NULL")
    ).scalar_one()
    if remaining:
        raise RuntimeError(
            "M07R-D could not backfill extracted_fields.tenant_id "
            f"for {remaining} row(s)"
        )

    with op.batch_alter_table("extracted_fields") as batch:
        batch.alter_column(
            "tenant_id",
            existing_type=sa.Integer(),
            nullable=False,
        )
        batch.drop_index(_SELECTED_CANDIDATE_INDEX)
        batch.drop_constraint(_SELECTED_CANDIDATE_FK, type_="foreignkey")
        batch.create_unique_constraint(_TENANT_UNIQUE, ["tenant_id", "id"])
        batch.create_foreign_key(
            _SELECTED_CANDIDATE_FK,
            "extraction_candidates",
            ["tenant_id", "document_id", "selected_candidate_id"],
            ["tenant_id", "document_id", "id"],
            ondelete="RESTRICT",
        )
        batch.create_index(_SELECTED_CANDIDATE_INDEX, ["selected_candidate_id"])


def downgrade():
    with op.batch_alter_table("extracted_fields") as batch:
        batch.drop_index(_SELECTED_CANDIDATE_INDEX)
        batch.drop_constraint(_SELECTED_CANDIDATE_FK, type_="foreignkey")
        batch.drop_constraint(_TENANT_UNIQUE, type_="unique")
        batch.drop_column("tenant_id")
        batch.create_foreign_key(
            _SELECTED_CANDIDATE_FK,
            "extraction_candidates",
            ["selected_candidate_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.create_index(_SELECTED_CANDIDATE_INDEX, ["selected_candidate_id"])
