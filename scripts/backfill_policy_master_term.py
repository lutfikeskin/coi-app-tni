"""Backfill policy master/term rows from legacy policies."""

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

from core.application.policy_lifecycle import PolicyLifecycleService
from core.database import Policy, init_db


def backfill_policy_master_term(session, *, apply: bool) -> dict:
    lifecycle = PolicyLifecycleService(session)
    summary = {"policies_total": 0, "policies_linked": 0, "masters_created": 0, "terms_created": 0}

    policies = session.query(Policy).order_by(Policy.id).all()
    summary["policies_total"] = len(policies)

    for policy in policies:
        before_master = policy.policy_master_id
        before_term = policy.policy_term_id
        lifecycle.ensure_master_and_term(policy)
        if policy.policy_master_id:
            summary["policies_linked"] += 1
        if not before_master and policy.policy_master_id:
            summary["masters_created"] += 1
        if not before_term and policy.policy_term_id:
            summary["terms_created"] += 1

    if apply:
        session.commit()
    else:
        session.rollback()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill policy master/term tables")
    parser.add_argument("--db", type=Path, default=Path("insurance_data.db"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    engine = create_engine(f"sqlite:///{args.db.resolve()}")
    init_db(str(args.db.resolve()))
    session = sessionmaker(bind=engine)()
    try:
        summary = backfill_policy_master_term(session, apply=args.apply)
    finally:
        session.close()

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        mode = "APPLY" if args.apply else "DRY-RUN"
        print(f"{mode}: {summary}")


if __name__ == "__main__":
    main()
