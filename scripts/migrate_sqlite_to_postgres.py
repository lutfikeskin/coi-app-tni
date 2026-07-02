#!/usr/bin/env python3
"""One-time SQLite → PostgreSQL data migration."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine

from core.database import Base
from core.db_config import is_postgres_url, resolve_database_url
from core.db_import import merge_database_from_file


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate SQLite insurance_data.db into PostgreSQL.")
    parser.add_argument("--sqlite", type=Path, default=Path("insurance_data.db"))
    parser.add_argument(
        "--target-url",
        default="",
        help="Postgres DATABASE_URL (defaults to DATABASE_URL env)",
    )
    args = parser.parse_args()

    if not args.sqlite.is_file():
        print(f"SQLite file not found: {args.sqlite}", file=sys.stderr)
        return 1

    target_url = (args.target_url or resolve_database_url()).strip()
    if not is_postgres_url(target_url):
        print("Target must be PostgreSQL (set DATABASE_URL).", file=sys.stderr)
        return 1

    target_engine = create_engine(target_url, pool_pre_ping=True)
    Base.metadata.create_all(target_engine)

    result = merge_database_from_file(target_engine, args.sqlite)
    print(
        f"Imported {result.imported_policies} policies, "
        f"{result.imported_customers} customers; "
        f"skipped {result.skipped_duplicates} duplicates."
    )
    if result.errors:
        print("Errors:", file=sys.stderr)
        for err in result.errors[:20]:
            print(f"  - {err}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
