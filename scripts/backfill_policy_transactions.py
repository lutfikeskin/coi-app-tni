"""Backfill policy transactions from endorsements."""

from __future__ import annotations

from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_transactions import PolicyTransactionService
from core.database import Policy, PolicyEndorsement, PolicyTransaction
from scripts._backfill_cli import run_backfill_main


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
    run_backfill_main("Backfill policy transactions from endorsements", backfill_policy_transactions)


if __name__ == "__main__":
    main()
