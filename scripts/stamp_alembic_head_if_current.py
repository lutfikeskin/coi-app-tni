"""Stamp Alembic head when init_db() already applied the enterprise schema."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import inspect

from core.database import init_sqlite_db
from core.postgres_schema import repository_heads

# Milestone 4 revision-provenance structures that compatibility
# initialization cannot fully create on an existing policy_revisions table.
REVISION_SOURCE_FOREIGN_KEYS = (
    "fk_policy_revisions_source_document",
    "fk_policy_revisions_source_extraction_run",
)
REVISION_SOURCE_CHECK = "ck_policy_revisions_source_run_implies_document"

ENTERPRISE_TABLES = (
    "parties",
    "accounts",
    "policy_masters",
    "policy_terms",
    "policy_revisions",
    "documents",
    "policy_revision_changes",
    "document_links",
    "extracted_fields",
    "extraction_runs",
    "policy_transactions",
    "policy_links",
    "external_premium_snapshots",
    "integration_sync_runs",
    "web_sessions",
    "web_auth_attempts",
    "jobs",
    "job_outbox",
    "artifacts",
    "document_issuances",
    "coi_issuance_policies",
    "document_fingerprint_policies",
    "coi_holders",
    "external_references",
    "party_contact_points",
    "policy_cancellation_events",
    "notifications",
    "bitrix_deal_index",
)

ALEMBIC_HEAD_REVISION = repository_heads()[0]


def revision_provenance_complete(inspector) -> bool:
    """Return True when policy_revisions carries the M4 source constraints.

    Compatibility initialization can add the nullable source columns and
    their query indexes without the composite foreign keys or check
    constraint; such a partial schema must not be stamped or reported as
    current head. ``alembic upgrade head`` repairs it to full parity.
    """
    if not inspector.has_table("policy_revisions"):
        return False
    foreign_keys = {fk.get("name") for fk in inspector.get_foreign_keys("policy_revisions")}
    checks = {c["name"] for c in inspector.get_check_constraints("policy_revisions")}
    return set(REVISION_SOURCE_FOREIGN_KEYS) <= foreign_keys and (REVISION_SOURCE_CHECK in checks)


def schema_matches_head(engine) -> bool:
    """Return True when the schema is complete for Alembic head."""
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    if not all(table in table_names for table in ENTERPRISE_TABLES):
        return False
    if "agent_actions" in table_names:
        if "bitrix_bot_cards" not in table_names:
            return False
        unique_keys = list(inspector.get_unique_constraints("agent_actions"))
        unique_keys.extend(
            index
            for index in inspector.get_indexes("agent_actions")
            if index["unique"] and index.get("dialect_options", {}).get("sqlite_where") is None
        )
        if not any(key["column_names"] == ["tenant_id", "id"] for key in unique_keys):
            return False
    return revision_provenance_complete(inspector)


def stamp_head_if_current(db_path: str | Path, *, dry_run: bool = False) -> bool:
    """Stamp Alembic head when schema already matches; return True if stamped."""
    if "://" in str(db_path):
        raise ValueError("This compatibility stamp command accepts SQLite files only.")
    db_path = Path(db_path)
    engine = init_sqlite_db(db_path)
    try:
        if not schema_matches_head(engine):
            return False
    finally:
        engine.dispose()

    if dry_run:
        print(f"Would stamp Alembic head ({ALEMBIC_HEAD_REVISION}) for {db_path}")
        return True

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.resolve()}"
    subprocess.run(
        [sys.executable, "-m", "alembic", "stamp", "head"],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        env=env,
    )
    print(f"Stamped Alembic head for {db_path}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stamp Alembic head when SQLite schema already matches enterprise head.",
    )
    parser.add_argument("--db", default="insurance_data.db", help="SQLite database path")
    parser.add_argument("--dry-run", action="store_true", help="Print action without stamping")
    args = parser.parse_args(argv)

    if stamp_head_if_current(args.db, dry_run=args.dry_run):
        return 0
    print("Schema does not match Alembic head; run alembic upgrade head instead.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
