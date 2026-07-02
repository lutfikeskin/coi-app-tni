#!/usr/bin/env python3
"""Backfill policy NAIC codes from carrier registry.

Default is dry-run. Pass --apply to commit changes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import Policy, init_db  # noqa: E402
from utils.naic_utils import normalize_naic, normalize_policy_naic_fields  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402


def backfill_policy_naic(policy: Policy, apply: bool) -> dict:
    before = policy.naic_number
    payload = {
        "naic_number": policy.naic_number,
        "carrier_name": policy.carrier_name,
        "underwriter_name": policy.underwriter_name,
    }
    normalize_policy_naic_fields(payload)
    after = payload.get("naic_number")

    if after == before:
        action = "unchanged"
    elif after:
        action = "resolved"
    else:
        action = "unresolved"

    if apply and after != before:
        policy.naic_number = after

    return {
        "policy_number": policy.policy_number,
        "carrier_name": policy.carrier_name,
        "underwriter_name": policy.underwriter_name,
        "before_naic": before,
        "after_naic": after,
        "action": action,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="insurance_data.db", help="SQLite database path")
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable report")
    args = parser.parse_args()

    engine = init_db(args.db)
    Session = sessionmaker(bind=engine)
    session = Session()

    rows = []
    counts = {"resolved": 0, "unchanged": 0, "unresolved": 0}

    try:
        policies = session.query(Policy).all()
        for policy in policies:
            row = backfill_policy_naic(policy, apply=args.apply)
            rows.append(row)
            counts[row["action"]] = counts.get(row["action"], 0) + 1

        if args.apply:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    report = {
        "dry_run": not args.apply,
        "summary": counts,
        "policies": rows if args.json else None,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "APPLY" if args.apply else "DRY-RUN"
        print(f"NAIC backfill ({mode}) on {args.db}")
        for key, val in counts.items():
            print(f"  {key}: {val}")
        unresolved = [r for r in rows if r["action"] == "unresolved"]
        if unresolved:
            print(f"\nUnresolved ({len(unresolved)}):")
            for row in unresolved[:20]:
                print(f"  - {row['policy_number']}: {row['carrier_name']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
