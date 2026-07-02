"""Compare SQLite source and PostgreSQL target after migration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Account, Customer, Party, Policy
from core.db_config import is_postgres_url, resolve_database_url

CRITICAL_METRICS = (
    "policies",
    "customers",
    "parties",
    "accounts",
    "orphan_policies",
)


def collect_metrics(engine) -> dict:
    session = sessionmaker(bind=engine)()
    try:
        return {
            "policies": session.query(Policy).count(),
            "customers": session.query(Customer).count(),
            "parties": session.query(Party).count(),
            "accounts": session.query(Account).count(),
            "orphan_policies": session.query(Policy).filter(Policy.customer_id.is_(None)).count(),
            "policies_with_premium": session.query(Policy)
            .filter(Policy.premium_amount.isnot(None))
            .count(),
        }
    finally:
        session.close()


def reconcile(sqlite_path: Path, postgres_url: str) -> dict:
    sqlite_engine = create_engine(f"sqlite:///{sqlite_path.resolve()}")
    postgres_engine = create_engine(postgres_url, pool_pre_ping=True)

    source = collect_metrics(sqlite_engine)
    target = collect_metrics(postgres_engine)

    mismatches: list[dict] = []
    for key in CRITICAL_METRICS:
        if source.get(key) != target.get(key):
            mismatches.append(
                {
                    "metric": key,
                    "sqlite": source.get(key),
                    "postgres": target.get(key),
                }
            )

    return {
        "sqlite": source,
        "postgres": target,
        "critical_mismatches": mismatches,
        "ok": len(mismatches) == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile SQLite vs PostgreSQL counts")
    parser.add_argument("--sqlite", type=Path, default=Path("insurance_data.db"))
    parser.add_argument(
        "--target-url",
        default="",
        help="Postgres DATABASE_URL (defaults to DATABASE_URL env)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.sqlite.is_file():
        print(f"SQLite file not found: {args.sqlite}", file=sys.stderr)
        return 1

    target_url = (args.target_url or resolve_database_url()).strip()
    if not is_postgres_url(target_url):
        print("Target must be PostgreSQL (set DATABASE_URL).", file=sys.stderr)
        return 1

    report = reconcile(args.sqlite, target_url)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("SQLite:", report["sqlite"])
        print("Postgres:", report["postgres"])
        if report["ok"]:
            print("Reconciliation OK — no critical mismatches.")
        else:
            print("Critical mismatches:")
            for item in report["critical_mismatches"]:
                print(f"  {item['metric']}: sqlite={item['sqlite']} postgres={item['postgres']}")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
