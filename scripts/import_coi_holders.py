#!/usr/bin/env python3
"""Idempotent import of the legacy holder seed file into the coi_holders table.

Usage:

    python scripts/import_coi_holders.py --db-url <sqlalchemy-url> --path holders.json --tenant-id 1 --dry-run
    python scripts/import_coi_holders.py --db-url <sqlalchemy-url> --path holders.json --tenant-id 1

The target must be given explicitly; there is no ambient DATABASE_URL
fallback. Holders are matched on the same identity the UI merge uses
(case-folded name per tenant); existing rows are skipped. Output is counts
only and never contains holder names, addresses, or emails.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.database import CoiHolder
from core.db_config import engine_kwargs, is_postgres_url
from modules.coi.holders import (
    DEFAULT_HOLDERS_PATH,
    _coerce_holder_record,
    _read_holders_file,
)

EXIT_COMPLETED = 0
EXIT_ABORTED = 2
EXIT_ENVIRONMENT = 3


@dataclass
class HolderImportReport:
    """Aggregate counts only; safe to print and log."""

    records: int = 0
    invalid: int = 0
    duplicate_in_file: int = 0
    existing: int = 0
    imported: int = 0
    dry_run: bool = False

    def to_dict(self) -> dict[str, int | bool]:
        return asdict(self)


def import_holders(
    session: Session,
    path: str | Path | None = None,
    *,
    tenant_id: int = 1,
    dry_run: bool = False,
) -> HolderImportReport:
    """Insert seed holders that the tenant does not have yet; commit unless dry-run."""
    report = HolderImportReport(dry_run=dry_run)
    holders_path = Path(path) if path is not None else DEFAULT_HOLDERS_PATH
    if not holders_path.is_file():
        raise FileNotFoundError("holder file not found")
    raw_records = _read_holders_file(holders_path)
    report.records = len(raw_records)

    # Later entries win on a case-insensitive name, mirroring load_coi_holders().
    by_key: dict[str, dict[str, str]] = {}
    for raw in raw_records:
        record = _coerce_holder_record(raw) if isinstance(raw, dict) else None
        if record is None:
            report.invalid += 1
            continue
        key = record["name"].casefold()
        if key in by_key:
            report.duplicate_in_file += 1
        by_key[key] = record

    existing_keys = {
        key for (key,) in session.query(CoiHolder.name_key).filter_by(tenant_id=tenant_id)
    }
    for key, record in by_key.items():
        if key in existing_keys:
            report.existing += 1
            continue
        report.imported += 1
        if dry_run:
            continue
        session.add(
            CoiHolder(
                tenant_id=tenant_id,
                name_key=key,
                name=record["name"],
                address=record["address"],
                city=record["city"],
                state=record["state"],
                zip=record["zip"],
                email=record["email"],
            )
        )
    if dry_run:
        session.rollback()
    else:
        session.commit()
    return report


class _UsageError(Exception):
    """Internal signal replacing argparse's default stderr echo."""


class _SanitizedArgumentParser(argparse.ArgumentParser):
    """Parser that never echoes user-supplied values (such as a URL) on errors."""

    def error(self, message):
        raise _UsageError()


def build_parser() -> argparse.ArgumentParser:
    parser = _SanitizedArgumentParser(
        description=(
            "Idempotent import of the legacy coi_holders.json seed into the "
            "coi_holders table. Prints counts only."
        )
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help=(
            "Explicit SQLAlchemy target URL (e.g. postgresql+psycopg2://...). "
            "Required; there is no ambient or environment-variable default."
        ),
    )
    parser.add_argument(
        "--path",
        default=None,
        help="Holder seed file (default: data/coi_holders.json).",
    )
    parser.add_argument("--tenant-id", type=int, default=1, help="Target tenant (default 1).")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report counts without writing.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError:
        print("error: invalid command-line arguments", file=sys.stderr)
        return EXIT_ENVIRONMENT

    url = (args.db_url or "").strip()
    if not url:
        print("error: an explicit --db-url target is required", file=sys.stderr)
        return EXIT_ENVIRONMENT
    if not is_postgres_url(url) and not url.startswith("sqlite"):
        print("error: unsupported target database URL scheme", file=sys.stderr)
        return EXIT_ENVIRONMENT
    if args.tenant_id <= 0:
        print("error: --tenant-id must be positive", file=sys.stderr)
        return EXIT_ENVIRONMENT
    if not (args.path or "").strip():
        print("error: an explicit --path holder file is required", file=sys.stderr)
        return EXIT_ENVIRONMENT
    if not Path(args.path).is_file():
        print("error: the holder file does not exist", file=sys.stderr)
        return EXIT_ENVIRONMENT

    try:
        engine = create_engine(url, **engine_kwargs(url))
    except Exception:
        # Driver errors can embed the URL; keep output aggregate-safe.
        print(
            "error: unable to construct a database engine for the requested target",
            file=sys.stderr,
        )
        return EXIT_ENVIRONMENT

    try:
        with sessionmaker(bind=engine)() as session:
            report = import_holders(
                session,
                args.path,
                tenant_id=args.tenant_id,
                dry_run=args.dry_run,
            )
    except Exception:
        # No exception text: driver messages can embed connection strings or rows.
        print(
            "error: holder import aborted by an unexpected failure; nothing was committed",
            file=sys.stderr,
        )
        return EXIT_ABORTED
    finally:
        engine.dispose()

    mode = "DRY-RUN" if args.dry_run else "APPLY"
    counts = " ".join(
        f"{key}={value}" for key, value in sorted(report.to_dict().items()) if key != "dry_run"
    )
    print(f"{mode}: {counts}")
    return EXIT_COMPLETED


if __name__ == "__main__":
    raise SystemExit(main())
