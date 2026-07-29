#!/usr/bin/env python3
"""Strict ID/count/hash-safe reconciliation for a completed legacy migration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url
from core.legacy_postgres_migration import (
    LegacyMigrationError,
    prepare_source,
    reconcile_source,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Reconcile a legacy source and PostgreSQL target")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path)
    source.add_argument("--sqlite", type=Path)
    parser.add_argument("--target-url", default="", help="Defaults to DATABASE_URL")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--json-out", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        target_url = (args.target_url or resolve_database_url()).strip()
        if not is_postgres_url(target_url):
            raise LegacyMigrationError("Target must be PostgreSQL.")
        engine = create_engine(target_url, **engine_kwargs(target_url))
        try:
            with prepare_source(bundle_path=args.bundle, sqlite_path=args.sqlite) as source:
                report = reconcile_source(source, engine, strict=args.strict)
        finally:
            engine.dispose()
        payload = json.dumps(report, indent=2, sort_keys=True)
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(payload + "\n", encoding="utf-8")
        if args.json or not args.json_out:
            print(payload)
        return 0 if report["ok"] or not args.strict else 2
    except SQLAlchemyError:
        print("Reconciliation refused: PostgreSQL query failed.", file=sys.stderr)
        return 2
    except (LegacyMigrationError, OSError, RuntimeError, ValueError) as exc:
        print(f"Reconciliation refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
