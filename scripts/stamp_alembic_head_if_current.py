"""Stamp Alembic head when init_db() already applied the enterprise schema."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

from core.database import init_db
from core.postgres_schema import repository_heads

ENTERPRISE_TABLES = (
    "parties",
    "accounts",
    "policy_masters",
    "policy_terms",
    "policy_revisions",
    "documents",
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
)

ALEMBIC_HEAD_REVISION = repository_heads()[0]


def schema_matches_head(engine) -> bool:
    """Return True when all enterprise tables expected at Alembic head exist."""
    table_names = set(inspect(engine).get_table_names())
    return all(table in table_names for table in ENTERPRISE_TABLES)


def stamp_head_if_current(db_path: str | Path, *, dry_run: bool = False) -> bool:
    """Stamp Alembic head when schema already matches; return True if stamped."""
    if "://" in str(db_path):
        raise ValueError("This compatibility stamp command accepts SQLite files only.")
    db_path = Path(db_path)
    engine = init_db(str(db_path))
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
