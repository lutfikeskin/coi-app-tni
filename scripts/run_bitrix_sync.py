#!/usr/bin/env python3
"""Run one Bitrix premium sync cycle against an explicitly named database.

The target is always ``--db-url``; an ambient ``DATABASE_URL`` is ignored so a
production-configured shell cannot redirect a supposedly local run. The
credential-free target identity (backend, host, database) is printed to
stderr before any write.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url

from core.database import get_session, init_sqlite_db
from core.db_config import engine_kwargs, is_postgres_url
from core.platform.config import RuntimeSettings
from core.platform.runtime import AppRuntime

EXIT_ENVIRONMENT = 3


def describe_target(url_text: str) -> str:
    """Backend, host, port and database only; never credentials or query parameters."""
    url = make_url(url_text)
    return URL.create(
        url.drivername, host=url.host, port=url.port, database=url.database
    ).render_as_string(hide_password=True)


def build_engine(url_text: str):
    if is_postgres_url(url_text):
        engine = create_engine(url_text, **engine_kwargs(url_text))
        from core.postgres_schema import verify_postgres_schema

        verify_postgres_schema(engine)
        return engine
    if url_text.startswith("sqlite:"):
        return init_sqlite_db(url_text)
    raise ValueError("unsupported target database URL scheme")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db-url",
        required=True,
        help=(
            "Explicit SQLAlchemy database URL (postgresql+psycopg2://... or sqlite:///...). "
            "There is no ambient DATABASE_URL fallback."
        ),
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable output")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    url_text = (args.db_url or "").strip()
    try:
        target = describe_target(url_text)
    except Exception:
        # Parser errors can echo the URL; keep the message value-free.
        print("error: --db-url is not a valid SQLAlchemy URL", file=sys.stderr)
        return EXIT_ENVIRONMENT

    settings = RuntimeSettings.from_env()
    if not settings.bitrix_webhook_url:
        raise SystemExit("BITRIX_WEBHOOK_URL is required.")

    print(f"Target database: {target}", file=sys.stderr)
    try:
        engine = build_engine(url_text)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ENVIRONMENT

    try:
        runtime = AppRuntime(engine=engine, settings=settings)
        session = get_session(engine)
        try:
            result = runtime.bitrix_sync(session).run_sync(runtime.bitrix_client())
        finally:
            session.close()
    finally:
        engine.dispose()

    payload = {
        "run_id": result.run_id,
        "status": result.status,
        "fetched": result.fetched,
        "updated": result.updated,
        "skipped_protected": result.skipped_protected,
        "metadata_updated": result.metadata_updated,
        "failed": result.failed,
        "messages": result.messages,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Bitrix sync {result.status}: fetched={result.fetched}, "
            f"updated={result.updated}, skipped_protected={result.skipped_protected}, "
            f"metadata_updated={result.metadata_updated}, failed={result.failed}"
        )
        for message in result.messages:
            print(f"  - {message}")
    return 0 if result.failed == 0 and result.status != "failure" else 1


if __name__ == "__main__":
    raise SystemExit(main())
