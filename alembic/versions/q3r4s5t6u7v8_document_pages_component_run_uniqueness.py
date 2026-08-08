"""document pages component run uniqueness

Revision ID: q3r4s5t6u7v8
Revises: p2q3r4s5t6u7
Create Date: 2026-08-08

M07R-B: page uniqueness becomes (tenant_id, document_id, component_run_id,
page_number); document_pages.component_run_id is NOT NULL. Orphan pages with
NULL component_run_id (and their regions) are removed before the nullability
change. Downgrade restores the old unique only when no duplicate
(document_id, page_number) pairs exist.
"""

from alembic import op
import sqlalchemy as sa


revision = "q3r4s5t6u7v8"
down_revision = "p2q3r4s5t6u7"
branch_labels = None
depends_on = None

_NEW_UNIQUE = "uq_document_pages_tenant_document_component_run_page"
_OLD_UNIQUE = "uq_document_pages_document_page"


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    uniques = {item["name"] for item in inspector.get_unique_constraints("document_pages")}

    if _OLD_UNIQUE in uniques:
        with op.batch_alter_table("document_pages") as batch:
            batch.drop_constraint(_OLD_UNIQUE, type_="unique")

    # D-M07RB-5: remove orphan observational pages/regions before NOT NULL.
    op.execute(
        sa.text(
            """
            DELETE FROM document_regions
            WHERE page_id IN (
                SELECT id FROM document_pages WHERE component_run_id IS NULL
            )
            """
        )
    )
    op.execute(sa.text("DELETE FROM document_pages WHERE component_run_id IS NULL"))

    with op.batch_alter_table("document_pages") as batch:
        batch.alter_column(
            "component_run_id",
            existing_type=sa.Integer(),
            nullable=False,
        )
        batch.create_unique_constraint(
            _NEW_UNIQUE,
            ["tenant_id", "document_id", "component_run_id", "page_number"],
        )


def downgrade():
    bind = op.get_bind()
    duplicate_count = bind.execute(
        sa.text(
            """
            SELECT COUNT(*) FROM (
                SELECT document_id, page_number
                FROM document_pages
                GROUP BY document_id, page_number
                HAVING COUNT(*) > 1
            ) AS duplicates
            """
        )
    ).scalar()
    if int(duplicate_count or 0) > 0:
        raise RuntimeError(
            "Cannot downgrade q3r4s5t6u7v8: document_pages has duplicate "
            "(document_id, page_number) rows. Collapse representation history "
            "manually before restoring uq_document_pages_document_page."
        )

    with op.batch_alter_table("document_pages") as batch:
        batch.drop_constraint(_NEW_UNIQUE, type_="unique")
        batch.alter_column(
            "component_run_id",
            existing_type=sa.Integer(),
            nullable=True,
        )
        batch.create_unique_constraint(_OLD_UNIQUE, ["document_id", "page_number"])
