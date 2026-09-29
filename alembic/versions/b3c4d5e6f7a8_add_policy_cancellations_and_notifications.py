"""add policy cancellation events, notifications, and Bitrix user links

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-09-29
"""

import sqlalchemy as sa

from alembic import op

revision = "b3c4d5e6f7a8"
down_revision = "a2b3c4d5e6f7"
branch_labels = None
depends_on = None

_CANCELLATION_CHECKS = (
    ("ck_policy_cancellation_events_tenant_positive", "tenant_id > 0"),
    (
        "ck_policy_cancellation_events_type",
        "event_type IN ('canceled', 'reinstated', 'pending_dismissed')",
    ),
    ("ck_policy_cancellation_events_source", "source IN ('manual', 'bitrix')"),
    (
        "ck_policy_cancellation_events_side",
        "canceled_by IS NULL OR canceled_by IN ('insured', 'carrier')",
    ),
    ("ck_policy_cancellation_events_comment_nonempty", "length(trim(comment)) > 0"),
    (
        "ck_policy_cancellation_events_canceled_fields",
        "event_type <> 'canceled' OR (canceled_by IS NOT NULL AND reason_code IS NOT NULL "
        "AND effective_date IS NOT NULL)",
    ),
    (
        "ck_policy_cancellation_events_reinstated_fields",
        "event_type <> 'reinstated' OR effective_date IS NOT NULL",
    ),
    ("ck_policy_cancellation_events_key_nonempty", "length(idempotency_key) > 0"),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "policy_cancellation_events" not in tables:
        op.create_table(
            "policy_cancellation_events",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("policy_id", sa.Integer(), nullable=False),
            sa.Column("event_type", sa.String(length=24), nullable=False),
            sa.Column("canceled_by", sa.String(length=16), nullable=True),
            sa.Column("reason_code", sa.String(length=48), nullable=True),
            sa.Column("effective_date", sa.Date(), nullable=True),
            sa.Column("comment", sa.Text(), nullable=False),
            sa.Column("source", sa.String(length=16), nullable=False),
            sa.Column("bitrix_deal_id", sa.String(length=32), nullable=True),
            sa.Column("bitrix_reason_text", sa.Text(), nullable=True),
            sa.Column("actor_user_id", sa.Integer(), nullable=True),
            sa.Column("idempotency_key", sa.String(length=160), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["policy_id"],
                ["policies.id"],
                ondelete="RESTRICT",
                name="fk_policy_cancellation_events_policy",
            ),
            sa.ForeignKeyConstraint(
                ["actor_user_id"],
                ["app_users.id"],
                ondelete="SET NULL",
                name="fk_policy_cancellation_events_actor_user",
            ),
            *(sa.CheckConstraint(expr, name=name) for name, expr in _CANCELLATION_CHECKS),
        )
        op.create_index(
            "uq_policy_cancellation_events_key",
            "policy_cancellation_events",
            ["tenant_id", "idempotency_key"],
            unique=True,
        )
        op.create_index(
            "ix_policy_cancellation_events_policy",
            "policy_cancellation_events",
            ["tenant_id", "policy_id", "created_at"],
        )
        op.create_index(
            "ix_policy_cancellation_events_actor_user",
            "policy_cancellation_events",
            ["actor_user_id"],
        )

    if "notifications" not in tables:
        op.create_table(
            "notifications",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("recipient_user_id", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=48), nullable=False),
            sa.Column("object_type", sa.String(length=32), nullable=True),
            sa.Column("object_id", sa.String(length=64), nullable=True),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("body", sa.String(length=500), nullable=True),
            sa.Column("link_path", sa.String(length=300), nullable=True),
            sa.Column("dedupe_key", sa.String(length=200), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("read_at", sa.DateTime(), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(
                ["recipient_user_id"],
                ["app_users.id"],
                ondelete="CASCADE",
                name="fk_notifications_recipient_user",
            ),
            sa.CheckConstraint("tenant_id > 0", name="ck_notifications_tenant_positive"),
            sa.CheckConstraint("length(kind) > 0", name="ck_notifications_kind_nonempty"),
            sa.CheckConstraint("length(title) > 0", name="ck_notifications_title_nonempty"),
            sa.CheckConstraint(
                "link_path IS NULL OR link_path LIKE '/%'",
                name="ck_notifications_link_path_local",
            ),
        )
        op.create_index(
            "uq_notifications_recipient_dedupe",
            "notifications",
            ["recipient_user_id", "dedupe_key"],
            unique=True,
        )
        op.create_index(
            "ix_notifications_recipient_inbox",
            "notifications",
            ["recipient_user_id", "read_at", "created_at"],
        )

    user_cols = {c["name"] for c in inspector.get_columns("app_users")}
    if "bitrix_user_id" not in user_cols:
        op.add_column("app_users", sa.Column("bitrix_user_id", sa.String(length=32), nullable=True))
        op.create_index(
            "uq_app_users_bitrix_user_id",
            "app_users",
            ["bitrix_user_id"],
            unique=True,
            postgresql_where=sa.text("bitrix_user_id IS NOT NULL"),
            sqlite_where=sa.text("bitrix_user_id IS NOT NULL"),
        )

    policy_cols = {c["name"] for c in inspector.get_columns("policies")}
    if "bitrix_sales_manager_id" not in policy_cols:
        op.add_column(
            "policies", sa.Column("bitrix_sales_manager_id", sa.String(length=32), nullable=True)
        )
        op.create_index(
            "ix_policies_bitrix_sales_manager_id", "policies", ["bitrix_sales_manager_id"]
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    policy_indexes = {ix["name"] for ix in inspector.get_indexes("policies")}
    if "ix_policies_bitrix_sales_manager_id" in policy_indexes:
        op.drop_index("ix_policies_bitrix_sales_manager_id", table_name="policies")
    if "bitrix_sales_manager_id" in {c["name"] for c in inspector.get_columns("policies")}:
        with op.batch_alter_table("policies") as batch:
            batch.drop_column("bitrix_sales_manager_id")
    user_indexes = {ix["name"] for ix in inspector.get_indexes("app_users")}
    if "uq_app_users_bitrix_user_id" in user_indexes:
        op.drop_index("uq_app_users_bitrix_user_id", table_name="app_users")
    if "bitrix_user_id" in {c["name"] for c in inspector.get_columns("app_users")}:
        with op.batch_alter_table("app_users") as batch:
            batch.drop_column("bitrix_user_id")
    for table_name in ("notifications", "policy_cancellation_events"):
        if inspector.has_table(table_name):
            op.drop_table(table_name)
