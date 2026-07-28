"""prevent duplicate active account party roles

Revision ID: l8g9h0i1j2k3
Revises: k7f8g9h0i1j2
Create Date: 2026-07-28
"""

from datetime import datetime
from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision: str = "l8g9h0i1j2k3"
down_revision: Union[str, Sequence[str], None] = "k7f8g9h0i1j2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "uq_account_party_role_active"


def upgrade() -> None:
    bind = op.get_bind()
    roles = sa.table(
        "account_party_roles",
        sa.column("id"),
        sa.column("tenant_id"),
        sa.column("account_id"),
        sa.column("party_id"),
        sa.column("role_code"),
        sa.column("effective_at"),
        sa.column("ended_at"),
    )
    audit = sa.table(
        "audit_events",
        sa.column("event_uuid"),
        sa.column("timestamp"),
        sa.column("action"),
        sa.column("category"),
        sa.column("outcome"),
        sa.column("object_type"),
        sa.column("object_id"),
        sa.column("metadata_json", sa.JSON()),
    )
    duplicate_groups = bind.execute(
        sa.select(
            roles.c.tenant_id, roles.c.account_id, roles.c.party_id, roles.c.role_code
        )
        .where(roles.c.ended_at.is_(None))
        .group_by(roles.c.tenant_id, roles.c.account_id, roles.c.party_id, roles.c.role_code)
        .having(sa.func.count(roles.c.id) > 1)
    ).all()
    now = datetime.utcnow()
    execution_marker = str(uuid4())
    migration_ended_at = now.isoformat()
    for tenant_id, account_id, party_id, role_code in duplicate_groups:
        rows = bind.execute(
            sa.select(roles.c.id)
            .where(
                roles.c.tenant_id == tenant_id,
                roles.c.account_id == account_id,
                roles.c.party_id == party_id,
                roles.c.role_code == role_code,
                roles.c.ended_at.is_(None),
            )
            .order_by(roles.c.effective_at.asc(), roles.c.id.asc())
        ).all()
        kept_id = int(rows[0].id)
        ended_ids = [int(row.id) for row in rows[1:]]
        if not ended_ids:
            continue
        bind.execute(roles.update().where(roles.c.id.in_(ended_ids)).values(ended_at=now))
        bind.execute(
            audit.insert().values(
                event_uuid=str(uuid4()),
                timestamp=now,
                action="account_party_role_duplicate_remediated",
                category="migration",
                outcome="success",
                object_type="account_party_role",
                object_id=str(kept_id),
                metadata_json={
                    "migration_revision": revision,
                    "execution_marker": execution_marker,
                    "kept_role_id": kept_id,
                    "ended_roles": [
                        {
                            "id": role_id,
                            "original_ended_at": None,
                            "migration_ended_at": migration_ended_at,
                        }
                        for role_id in ended_ids
                    ],
                    "tenant_id": tenant_id,
                    "account_id": account_id,
                    "party_id": party_id,
                    "role_code": role_code,
                },
            )
        )
    existing = {index["name"] for index in sa.inspect(bind).get_indexes("account_party_roles")}
    if _INDEX not in existing:
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX uq_account_party_role_active "
                "ON account_party_roles (tenant_id, account_id, party_id, role_code) "
                "WHERE ended_at IS NULL"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    # Drop first: restoring duplicate active roles cannot satisfy the partial
    # unique index created by this revision.
    existing = {index["name"] for index in sa.inspect(bind).get_indexes("account_party_roles")}
    if _INDEX in existing:
        op.drop_index(_INDEX, table_name="account_party_roles")

    audit = sa.table(
        "audit_events",
        sa.column("action"),
        sa.column("category"),
        sa.column("metadata_json", sa.JSON()),
    )
    roles = sa.table(
        "account_party_roles",
        sa.column("id"),
        sa.column("ended_at"),
    )
    events = bind.execute(
        sa.select(audit.c.metadata_json).where(
            audit.c.action == "account_party_role_duplicate_remediated",
            audit.c.category == "migration",
        )
    ).all()
    for row in events:
        metadata = row.metadata_json
        if not isinstance(metadata, dict) or metadata.get("migration_revision") != revision:
            continue
        # Restore only rows still carrying this migration's exact end timestamp.
        # A later operator decision must survive downgrade.
        for ended_role in metadata.get("ended_roles") or ():
            if not isinstance(ended_role, dict):
                continue
            try:
                role_id = int(ended_role["id"])
                migration_end = datetime.fromisoformat(str(ended_role["migration_ended_at"]))
            except (KeyError, TypeError, ValueError):
                continue
            original_end = ended_role.get("original_ended_at")
            bind.execute(
                roles.update()
                .where(roles.c.id == role_id, roles.c.ended_at == migration_end)
                .values(ended_at=original_end)
            )
