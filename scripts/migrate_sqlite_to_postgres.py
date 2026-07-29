#!/usr/bin/env python3
"""Inventory or migrate one immutable SQLite backup into empty PostgreSQL."""

from __future__ import annotations

import argparse
import json
import os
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
    inventory_source,
    migrate_source,
)


def _source_arguments(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path, help="Version-2 unified backup ZIP")
    source.add_argument("--sqlite", type=Path, help="Raw SQLite compatibility input")


def _write_report(report: dict, output: Path | None) -> None:
    payload = json.dumps(report, indent=2, sort_keys=True)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
    print(payload)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely convert one authoritative SQLite backup to PostgreSQL."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help="Read-only source validation")
    _source_arguments(inventory)
    inventory.add_argument("--json-out", type=Path)

    migrate = commands.add_parser("migrate", help="Transactional empty-target conversion")
    _source_arguments(migrate)
    migrate.add_argument("--target-url", default="", help="Defaults to DATABASE_URL")
    migrate.add_argument("--expected-sha256", required=True)
    migrate.add_argument("--require-empty", action="store_true")
    migrate.add_argument("--json-out", type=Path)
    migrate.add_argument(
        "--holders-path",
        type=Path,
        default=None,
        help="Ignored runtime destination for coi_holders.json",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "inventory":
            report = inventory_source(bundle_path=args.bundle, sqlite_path=args.sqlite)
            _write_report(report, args.json_out)
            return 0 if report["ok"] else 2

        if not args.require_empty:
            raise LegacyMigrationError(
                "Migration requires --require-empty; populated-target merges are prohibited."
            )
        target_url = (args.target_url or resolve_database_url()).strip()
        if not is_postgres_url(target_url):
            raise LegacyMigrationError("Target must be PostgreSQL.")
        holders_path = args.holders_path or Path(
            (os.environ.get("COI_HOLDERS_PATH") or ".migration_work/runtime/coi_holders.json")
        )
        engine = create_engine(target_url, **engine_kwargs(target_url))
        try:
            report = migrate_source(
                engine,
                bundle_path=args.bundle,
                sqlite_path=args.sqlite,
                expected_sha256=args.expected_sha256,
                require_empty=True,
                holders_path=holders_path,
            )
        finally:
            engine.dispose()
        _write_report(report, args.json_out)
        return 0
    except SQLAlchemyError:
        print(
            "Migration refused: PostgreSQL rejected the migration; the target transaction was rolled back.",
            file=sys.stderr,
        )
        return 2
    except (LegacyMigrationError, OSError, RuntimeError, ValueError) as exc:
        print(f"Migration refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
