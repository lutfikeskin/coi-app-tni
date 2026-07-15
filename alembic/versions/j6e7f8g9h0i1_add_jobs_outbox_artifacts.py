"""add durable jobs outbox and artifact metadata

Revision ID: j6e7f8g9h0i1
Revises: i5d6e7f8g9h0
Create Date: 2026-07-14
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "j6e7f8g9h0i1"
down_revision: Union[str, Sequence[str], None] = "i5d6e7f8g9h0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_uuid", sa.String(length=36), nullable=False),
        sa.Column("job_type", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("request_json", sa.JSON(), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("progress_current", sa.Integer(), server_default="0", nullable=False),
        sa.Column("progress_total", sa.Integer(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_token", sa.String(length=36), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("cancellation_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("result_summary_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("attempt_count >= 0", name="ck_jobs_attempt_count_nonnegative"),
        sa.CheckConstraint("progress_current >= 0", name="ck_jobs_progress_current_nonnegative"),
        sa.CheckConstraint("progress_total IS NULL OR progress_total >= progress_current", name="ck_jobs_progress_bounds"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("actor_user_id", "idempotency_key", name="uq_jobs_actor_idempotency"),
        sa.UniqueConstraint("job_uuid"),
    )
    op.create_index("ix_jobs_job_uuid", "jobs", ["job_uuid"], unique=True)
    op.create_index("ix_jobs_job_type", "jobs", ["job_type"], unique=False)
    op.create_index("ix_jobs_status", "jobs", ["status"], unique=False)
    op.create_index("ix_jobs_claim", "jobs", ["status", "available_at", "created_at"], unique=False)
    op.create_index("ix_jobs_lease_expiry", "jobs", ["lease_expires_at"], unique=False)
    op.create_index("ix_jobs_actor_created", "jobs", ["actor_user_id", "created_at"], unique=False)

    op.create_table(
        "job_outbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_uuid", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("topic", sa.String(length=100), server_default="job.execute", nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_token", sa.String(length=36), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("last_error_code", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("attempt_count >= 0", name="ck_job_outbox_attempt_count_nonnegative"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "topic", name="uq_job_outbox_job_topic"),
        sa.UniqueConstraint("message_uuid"),
    )
    op.create_index("ix_job_outbox_message_uuid", "job_outbox", ["message_uuid"], unique=True)
    op.create_index("ix_job_outbox_job_id", "job_outbox", ["job_id"], unique=False)
    op.create_index("ix_job_outbox_status", "job_outbox", ["status"], unique=False)
    op.create_index("ix_job_outbox_dispatch", "job_outbox", ["status", "available_at", "created_at"], unique=False)
    op.create_index("ix_job_outbox_lease_expiry", "job_outbox", ["lease_expires_at"], unique=False)

    op.create_table(
        "artifacts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("artifact_uuid", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("result_slot", sa.String(length=50), server_default="result", nullable=False),
        sa.Column("kind", sa.String(length=100), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="ready", nullable=False),
        sa.Column("storage_backend", sa.String(length=50), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("byte_count", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("policy_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("ready_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("delete_error_code", sa.String(length=100), nullable=True),
        sa.CheckConstraint("byte_count >= 0", name="ck_artifacts_byte_count_nonnegative"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["policy_id"], ["policies.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_uuid"),
        sa.UniqueConstraint("job_id", "result_slot", name="uq_artifacts_job_result_slot"),
        sa.UniqueConstraint("storage_backend", "storage_key", name="uq_artifacts_storage_identity"),
    )
    op.create_index("ix_artifacts_artifact_uuid", "artifacts", ["artifact_uuid"], unique=True)
    op.create_index("ix_artifacts_status", "artifacts", ["status"], unique=False)
    op.create_index("ix_artifacts_job_status", "artifacts", ["job_id", "status"], unique=False)
    op.create_index("ix_artifacts_expiry", "artifacts", ["status", "expires_at"], unique=False)


def downgrade() -> None:
    op.drop_table("artifacts")
    op.drop_table("job_outbox")
    op.drop_table("jobs")
