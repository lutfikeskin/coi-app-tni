"""Backfill policy transactions from endorsements."""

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
from core.application.policy_transactions import PolicyTransactionService
from core.database import Policy, PolicyEndorsement, PolicyTransaction, init_db


def backfill_policy_transactions(session, *, apply: bool) -> dict:
    lifecycle = PolicyLifecycleService(session)
    txn_service = PolicyTransactionService(session)
    summary = {"endorsements_total": 0, "transactions_created": 0, "transactions_skipped": 0}

    endorsements = session.query(PolicyEndorsement).order_by(PolicyEndorsement.id).all()
    summary["endorsements_total"] = len(endorsements)

    for endorsement in endorsements:
        if not endorsement.parent_policy_id:
            continue
        parent = session.get(Policy, endorsement.parent_policy_id)
        if not parent:
            continue
        lifecycle.ensure_master_and_term(parent)
        session.flush()
        existing_count = (
            session.query(PolicyTransaction)
            .filter_by(policy_term_id=parent.policy_term_id, transaction_type="endorsement")
            .count()
        )
        if existing_count > 0:
            summary["transactions_skipped"] += 1
            continue
        txn_service.record_endorsement(parent, endorsement)
        summary["transactions_created"] += 1

    if apply:
        session.commit()
    else:
        session.rollback()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill policy transactions from endorsements")
    parser.add_argument("--db", type=Path, default=Path("insurance_data.db"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    engine = create_engine(f"sqlite:///{args.db.resolve()}")
    init_db(str(args.db.resolve()))
    session = sessionmaker(bind=engine)()
    try:
        summary = backfill_policy_transactions(session, apply=args.apply)
    finally:
        session.close()

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(("APPLY" if args.apply else "DRY-RUN"), summary)


if __name__ == "__main__":
    main()
