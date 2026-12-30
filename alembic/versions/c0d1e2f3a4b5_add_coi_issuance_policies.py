"""Preserve the ACORD rows of generated and delivered certificates."""

import sqlalchemy as sa

from alembic import op

revision = "c0d1e2f3a4b5"
down_revision = "b9c0d1e2f3a4"
branch_labels = None
depends_on = None


def _snapshot_table(table, parent, target):
    op.create_table(
        table,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column(parent, sa.Integer(), sa.ForeignKey(target, ondelete="CASCADE"), nullable=False),
        sa.Column("slot", sa.String()),
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("policies.id", ondelete="SET NULL")),
        sa.Column("policy_version", sa.Integer()),
        sa.Column(
            "policy_revision_id",
            sa.Integer(),
            sa.ForeignKey("policy_revisions.id", ondelete="SET NULL"),
        ),
        sa.Column("insurer_letter", sa.String(1)),
        sa.Column("carrier_name", sa.String(), nullable=False),
        sa.Column("naic_number", sa.String(), nullable=False),
        sa.Column("policy_number", sa.String(), nullable=False),
        sa.Column("policy_number_key", sa.String()),
        sa.Column("effective_date", sa.Date()),
        sa.Column("expiration_date", sa.Date()),
        sa.Column("limits_json", sa.JSON(), nullable=False),
        sa.Column("addl_insd", sa.String(1), nullable=False),
        sa.Column("subr_wvd", sa.String(1), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("tenant_id > 0", name=f"ck_{table}_tenant"),
        sa.CheckConstraint(
            "slot IN ('gl','auto','ntl','umbrella','wc','cargo','physical_damage')",
            name=f"ck_{table}_slot",
        ),
        sa.CheckConstraint(
            "insurer_letter IN ('A','B','C','D','E','F')", name=f"ck_{table}_letter"
        ),
        sa.CheckConstraint(
            "addl_insd IN ('Y','N','') AND subr_wvd IN ('Y','N','')", name=f"ck_{table}_codes"
        ),
        sa.UniqueConstraint(parent, "slot", name=f"uq_{table}_slot"),
    )
    op.create_index(f"ix_{table}_policy", table, ["tenant_id", "policy_id"])
    op.create_index(f"ix_{table}_number", table, ["tenant_id", "policy_number_key"])


def upgrade():
    _snapshot_table("coi_issuance_policies", "document_issuance_id", "document_issuances.id")
    _snapshot_table("document_fingerprint_policies", "fingerprint_id", "document_fingerprints.id")
    # Old deliveries prove only the anchor. Never infer a slot, version, insurer
    # or limits from the current policy. Prefer the number on the generated PDF.
    op.execute("""
INSERT INTO coi_issuance_policies
    (tenant_id, document_issuance_id, policy_id, policy_number, policy_number_key,
     created_at, carrier_name, naic_number, limits_json, addl_insd, subr_wvd)
SELECT d.tenant_id, d.id, d.policy_id, COALESCE(f.policy_number, p.policy_number, ''),
       f.policy_number_key, d.issued_at, '', '', '{}', '', ''
FROM document_issuances d
JOIN policies p ON p.id = d.policy_id
LEFT JOIN document_fingerprints f ON f.id = (
    SELECT MIN(fp.id) FROM document_fingerprints fp
    WHERE fp.tenant_id = d.tenant_id AND fp.content_sha256 = d.content_sha256
      AND fp.document_kind = d.document_kind AND fp.policy_id = d.policy_id
)
WHERE d.document_kind = 'certificate_of_insurance' AND d.policy_id IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM coi_issuance_policies c WHERE c.document_issuance_id = d.id
  )
""")


def downgrade():
    op.drop_table("document_fingerprint_policies")
    op.drop_table("coi_issuance_policies")
