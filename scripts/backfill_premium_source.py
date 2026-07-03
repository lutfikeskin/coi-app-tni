#!/usr/bin/env python3
"""Backfill policy premium_source for legacy rows.

Default is dry-run. Pass --apply to commit changes.
"""

from __future__ import annotations

import argparse
import json

from core.database import Policy
from core.premium_metadata import (
    PREMIUM_SOURCE_EXTRACTION,
    PREMIUM_SOURCE_LEGACY,
    infer_backfill_premium_source,
    parse_premium_parts,
)
from scripts._backfill_cli import add_common_arguments, resolve_engine
from sqlalchemy.orm import sessionmaker


def backfill_policy_premium_source(policy: Policy, apply: bool) -> dict:
    inferred = infer_backfill_premium_source(policy)
    before = policy.premium_source
    action = "unchanged"
    if inferred and inferred != before:
        action = "updated"
        if apply:
            policy.premium_source = inferred
            if not policy.premium_amount and policy.premium:
                amount, currency = parse_premium_parts(policy.premium)
                policy.premium_amount = amount or None
                policy.premium_currency = currency or None
    elif not (policy.premium or "").strip():
        action = "empty_premium"

    return {
        "policy_number": policy.policy_number,
        "premium": policy.premium,
        "before_source": before,
        "after_source": inferred if action == "updated" else before,
        "action": action,
        "inferred_source": inferred,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_common_arguments(parser)
    args = parser.parse_args()

    engine, _ = resolve_engine(args.db)
    session = sessionmaker(bind=engine)()

    rows = []
    counts: dict[str, int] = {}

    try:
        for policy in session.query(Policy).all():
            row = backfill_policy_premium_source(policy, apply=args.apply)
            rows.append(row)
            counts[row["action"]] = counts.get(row["action"], 0) + 1

        if args.apply:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    report = {
        "apply": args.apply,
        "counts": counts,
        "extraction": counts.get("updated", 0)
        if any(r.get("inferred_source") == PREMIUM_SOURCE_EXTRACTION for r in rows)
        else 0,
        "legacy": sum(1 for r in rows if r.get("inferred_source") == PREMIUM_SOURCE_LEGACY),
        "rows": rows,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Mode: {'apply' if args.apply else 'dry-run'}")
        for key, value in sorted(counts.items()):
            print(f"  {key}: {value}")
        print(f"  inferred extraction: {report['extraction']}")
        print(f"  inferred legacy: {report['legacy']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
