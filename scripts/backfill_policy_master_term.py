"""Backfill policy master/term rows from legacy policies."""

from __future__ import annotations

from core.application.policy_lifecycle import PolicyLifecycleService
from core.database import Policy
from scripts._backfill_cli import run_backfill_main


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
    run_backfill_main("Backfill policy master/term tables", backfill_policy_master_term)


if __name__ == "__main__":
    main()
