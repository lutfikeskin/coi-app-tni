#!/usr/bin/env python3
"""Run one Bitrix premium sync cycle against the local database."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import get_session, init_db  # noqa: E402
from core.platform.config import RuntimeSettings  # noqa: E402
from core.platform.runtime import AppRuntime  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="insurance_data.db", help="SQLite database path")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable output")
    args = parser.parse_args()

    settings = RuntimeSettings.from_env()
    if not settings.bitrix_webhook_url:
        raise SystemExit("BITRIX_WEBHOOK_URL is required.")

    engine = init_db(args.db)
    runtime = AppRuntime(engine=engine, settings=settings)
    session = get_session(engine)
    try:
        result = runtime.bitrix_sync(session).run_sync(runtime.bitrix_client())
    finally:
        session.close()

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
