"""record a fingerprint of each generated document

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-10-02

document_fingerprints is an append-only record of every final certificate or
letter PDF the app produces: the SHA-256 of its exact bytes, the hidden
document id stamped into it, its normalized page text and the policy number
(as written, plus its letters-and-digits matching key). It is written at
generation, so a copy saved from a preview viewer is verifiable too. document_issuances gains content_sha256, linking each
delivery to its fingerprint. Earlier documents have no fingerprint.
"""

import sqlalchemy as sa

from alembic import op

revision = "e6f7a8b9c0d1"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None

_ISSUANCE_SHA_INDEX = "ix_document_issuances_content_sha256"


def upgrade() -> None:
    op.create_table(
        "document_fingerprints",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("document_kind", sa.String(), nullable=False),
        sa.Column(
            "policy_id",
            sa.Integer(),
            sa.ForeignKey("policies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("policy_number", sa.String(), nullable=True),
        sa.Column("policy_number_key", sa.String(), nullable=True),
        sa.Column("holder_name", sa.String(), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("document_uid", sa.String(length=64), nullable=True),
        sa.Column("content_text", sa.Text(), nullable=True),
        sa.Column(
            "actor_user_id",
            sa.Integer(),
            sa.ForeignKey("app_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_email", sa.String(), nullable=True),
        sa.CheckConstraint("tenant_id > 0", name="ck_document_fingerprints_tenant_positive"),
        sa.CheckConstraint(
            "length(content_sha256) = 64", name="ck_document_fingerprints_sha256_length"
        ),
    )
    op.create_index(
        "ix_document_fingerprints_sha256",
        "document_fingerprints",
        ["tenant_id", "content_sha256"],
    )
    op.create_index(
        "ix_document_fingerprints_document_uid",
        "document_fingerprints",
        ["tenant_id", "document_uid"],
    )
    op.create_index(
        "ix_document_fingerprints_policy_number_key",
        "document_fingerprints",
        ["tenant_id", "policy_number_key"],
    )
    with op.batch_alter_table("document_issuances") as batch:
        batch.add_column(sa.Column("content_sha256", sa.String(length=64), nullable=True))
        batch.create_index(_ISSUANCE_SHA_INDEX, ["tenant_id", "content_sha256"])


def downgrade() -> None:
    with op.batch_alter_table("document_issuances") as batch:
        batch.drop_index(_ISSUANCE_SHA_INDEX)
        batch.drop_column("content_sha256")
    op.drop_index(
        "ix_document_fingerprints_policy_number_key", table_name="document_fingerprints"
    )
    op.drop_index("ix_document_fingerprints_document_uid", table_name="document_fingerprints")
    op.drop_index("ix_document_fingerprints_sha256", table_name="document_fingerprints")
    op.drop_table("document_fingerprints")
