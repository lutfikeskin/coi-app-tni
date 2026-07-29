"""Shared argparse and engine resolution for backfill scripts."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy.orm import sessionmaker

from core.database import init_db


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default="insurance_data.db",
        help="SQLite database path",
    )
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable report")


def resolve_engine(db: Path | str):
    """Initialize schema and return the SQLAlchemy engine for a SQLite path."""
    db_path = Path(db).resolve()
    engine = init_db(str(db_path))
    return engine, db_path


def emit_summary(summary: dict, *, apply: bool, as_json: bool) -> None:
    if as_json:
        print(json.dumps(summary, indent=2))
        return
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"{mode}: {summary}")


def run_backfill_main(
    description: str,
    backfill_fn: Callable,
    *,
    emit: Callable[[dict, bool, bool], None] | None = None,
    allow_apply: bool = True,
) -> None:
    parser = argparse.ArgumentParser(description=description)
    add_common_arguments(parser)
    args = parser.parse_args()

    if args.apply and not allow_apply:
        parser.error("This diagnostic is read-only; --apply is not supported.")

    engine, _ = resolve_engine(args.db)
    session = sessionmaker(bind=engine)()
    try:
        summary = backfill_fn(session, apply=args.apply)
    finally:
        session.close()

    (emit or emit_summary)(summary, args.apply, args.json)
