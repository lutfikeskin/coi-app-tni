"""record a fingerprint of each issued document

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-10-02

Each issuance stores the SHA-256 of the exact PDF delivered, the hidden
document id stamped into it, its normalized page text, and a snapshot of the
policy number (a deleted policy clears policy_id, not this). Admins can then
check a copy sent back later: an exact hash match is the issued document, and
any other copy is compared with the issued text. Earlier issuances keep NULLs.
"""

import sqlalchemy as sa

from alembic import op

revision = "e6f7a8b9c0d1"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None

_SHA_INDEX = "ix_document_issuances_content_sha256"
_UID_INDEX = "ix_document_issuances_document_uid"
_POLICY_NUMBER_INDEX = "ix_document_issuances_policy_number"


def upgrade() -> None:
    with op.batch_alter_table("document_issuances") as batch:
        batch.add_column(sa.Column("content_sha256", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("document_uid", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("content_text", sa.Text(), nullable=True))
        batch.add_column(sa.Column("policy_number", sa.String(), nullable=True))
        batch.create_index(_SHA_INDEX, ["tenant_id", "content_sha256"])
        batch.create_index(_UID_INDEX, ["tenant_id", "document_uid"])
        batch.create_index(_POLICY_NUMBER_INDEX, ["tenant_id", "policy_number"])


def downgrade() -> None:
    with op.batch_alter_table("document_issuances") as batch:
        batch.drop_index(_POLICY_NUMBER_INDEX)
        batch.drop_index(_UID_INDEX)
        batch.drop_index(_SHA_INDEX)
        batch.drop_column("policy_number")
        batch.drop_column("content_text")
        batch.drop_column("document_uid")
        batch.drop_column("content_sha256")
