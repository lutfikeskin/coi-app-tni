"""Backfill ``PolicyRevision #1`` rows from current Policy projections (M5).

Binds an explicit target database URL; there is no ambient default target and
the schema is never created or modified here (Alembic owns schema). Defaults
to dry-run; pass ``--apply`` to write. Output is aggregate counts only — no
identifiers, policy numbers, VINs, names, addresses, hashes, raw values, or
exception text.

Exit codes:
    0  completed (including zero eligible policies)
    2  aborted (preflight failure, conflicting revision state, or database
       error; nothing was committed)
    3  usage/environment failure before any database work
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.application.policy_revision_backfill import PolicyRevisionBackfillService
from core.db_config import is_postgres_url


EXIT_COMPLETED = 0
EXIT_ABORTED = 2
EXIT_ENVIRONMENT = 3


class _UsageError(Exception):
    """Internal signal replacing argparse's default stderr echo."""


class _SanitizedArgumentParser(argparse.ArgumentParser):
    """Parser that never echoes user-supplied values on usage errors.

    argparse's default ``error()`` writes the offending argument text (for
    example an unrecognized positional argument containing a database URL)
    to stderr. That must not happen here, so errors surface as a bare
    exception and ``main`` emits a fixed aggregate-safe message.
    """

    def error(self, message):  # noqa: ARG002 - message may embed secrets
        raise _UsageError()


def build_parser() -> argparse.ArgumentParser:
    parser = _SanitizedArgumentParser(
        description=(
            "Idempotent PolicyRevision #1 backfill from the current Policy "
            "projection. Dry-run by default; --apply writes."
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
        "--apply",
        action="store_true",
        help="Create missing baseline revisions (default: dry-run).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the aggregate report as JSON.",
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
        print(
            "error: an explicit --db-url target is required",
            file=sys.stderr,
        )
        return EXIT_ENVIRONMENT
    if is_postgres_url(url) is False and not url.startswith("sqlite"):
        # Unknown dialects are rejected before any connection attempt.
        print("error: unsupported target database URL scheme", file=sys.stderr)
        return EXIT_ENVIRONMENT

    try:
        engine = create_engine(url)
    except Exception:
        # Malformed supported-scheme URLs can raise ArgumentError whose text
        # embeds the URL itself; keep output aggregate-safe.
        print(
            "error: unable to construct a database engine for the requested target",
            file=sys.stderr,
        )
        return EXIT_ENVIRONMENT

    try:
        with sessionmaker(bind=engine)() as session:
            report = PolicyRevisionBackfillService(session).run(apply=args.apply)
    except Exception:
        # Aggregate-safe failure only: no exception text may reach output,
        # because driver errors can embed connection strings and row data.
        print(
            "error: backfill aborted by an unexpected failure; "
            "treat the outcome as aborted and uncommitted",
            file=sys.stderr,
        )
        return EXIT_ABORTED
    finally:
        engine.dispose()

    payload = report.to_dict()
    if args.json:
        import json

        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        mode = "APPLY" if args.apply else "DRY-RUN"
        counts = " ".join(
            f"{key}={value}"
            for key, value in sorted(payload.items())
            if key not in {"mode", "status"} and value
        )
        print(f"{mode}: status={payload['status']} {counts}".rstrip())

    return EXIT_COMPLETED if payload["status"] == "completed" else EXIT_ABORTED


if __name__ == "__main__":
    raise SystemExit(main())
