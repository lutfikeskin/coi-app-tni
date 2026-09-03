"""Import Streamlit-era ``coi_issuances`` rows into ``document_issuances``.

Binds an explicit target URL. Defaults to dry-run; pass ``--apply`` to write.
Output is aggregate counts only.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from core.application.document_issuances import (
    LEGACY_SOURCE_TABLE,
    import_legacy_issuance_rows,
)
from core.db_config import engine_kwargs, is_postgres_url
from core.legacy_postgres_migration import LegacyMigrationError, _source_rows, prepare_source
from core.postgres_schema import verify_postgres_schema


EXIT_COMPLETED = 0
EXIT_ABORTED = 2
EXIT_ENVIRONMENT = 3


class _UsageError(Exception):
    """Internal signal replacing argparse's default stderr echo."""


class _SanitizedArgumentParser(argparse.ArgumentParser):
    def error(self, message):  # noqa: ARG002
        raise _UsageError()


def build_parser() -> argparse.ArgumentParser:
    parser = _SanitizedArgumentParser(
        description="Import legacy printed certificate rows into document_issuances."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path)
    source.add_argument("--sqlite", type=Path)
    parser.add_argument("--db-url", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser


def _load_source_rows(connection: sqlite3.Connection) -> list[dict]:
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (LEGACY_SOURCE_TABLE,),
        )
    }
    if LEGACY_SOURCE_TABLE not in tables:
        return []
    return list(_source_rows(connection, LEGACY_SOURCE_TABLE))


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

    engine = None
    try:
        engine = create_engine(url, **engine_kwargs(url))
        if is_postgres_url(url):
            verify_postgres_schema(engine)
        with prepare_source(bundle_path=args.bundle, sqlite_path=args.sqlite) as source:
            connection = sqlite3.connect(f"file:{source.sqlite_path.resolve()}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            try:
                rows = _load_source_rows(connection)
            finally:
                connection.close()
            with sessionmaker(bind=engine)() as session:
                report = import_legacy_issuance_rows(session, rows, apply=args.apply)
                if args.apply:
                    session.commit()
                    if is_postgres_url(url):
                        maximum = session.execute(
                            text("SELECT MAX(id) FROM document_issuances")
                        ).scalar()
                        sequence = session.execute(
                            text("SELECT pg_get_serial_sequence('document_issuances', 'id')")
                        ).scalar()
                        if sequence and maximum is not None:
                            session.execute(
                                text("SELECT setval(:sequence, :maximum, true)"),
                                {"sequence": sequence, "maximum": int(maximum)},
                            )
                            session.commit()
                else:
                    session.rollback()
        report["ok"] = True
        report["applied"] = bool(args.apply)
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else report)
        return EXIT_COMPLETED
    except LegacyMigrationError:
        print("error: source bundle could not be read", file=sys.stderr)
        return EXIT_ABORTED
    except Exception:
        print("error: document issuance import failed", file=sys.stderr)
        return EXIT_ABORTED
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
