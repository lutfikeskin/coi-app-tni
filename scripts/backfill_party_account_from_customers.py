"""Backfill party/account identity rows from legacy customers."""

from __future__ import annotations

from core.application.identity_service import IdentityService
from core.database import Customer, Policy
from core.insured_entity import is_organization_name
from scripts._backfill_cli import run_backfill_main


def backfill_party_accounts(session, *, apply: bool) -> dict:
    identity = IdentityService(session)
    summary = {
        "customers_total": 0,
        "customers_linked": 0,
        "customers_skipped": 0,
        "policies_linked": 0,
    }

    customers = session.query(Customer).order_by(Customer.id).all()
    summary["customers_total"] = len(customers)

    for customer in customers:
        if customer.party_id and customer.account_id:
            summary["customers_skipped"] += 1
            continue

        policy = (
            session.query(Policy)
            .filter(Policy.customer_id == customer.id)
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
            .first()
        )
        policy_type = (policy.policy_type if policy else "") or ""
        insured_name = (policy.insured_name if policy else "") or customer.full_name
        business_name = (policy.business_name if policy else "") or ""
        if not policy_type and (
            is_organization_name(insured_name) or is_organization_name(business_name)
        ):
            policy_type = "commercial_auto"

        extraction_result = {
            "classification": {"policy_type": policy_type or "commercial_auto"},
            "policy": {
                "insured_name": insured_name,
                "business_name": business_name,
            },
        }
        stub_policy = policy or Policy(
            customer_id=customer.id,
            policy_number=f"BACKFILL-{customer.id}",
            insured_name=insured_name,
            business_name=business_name,
            policy_type=policy_type or "commercial_auto",
        )
        identity.sync_after_customer_link(stub_policy, extraction_result, customer=customer)
        if policy:
            policy.account_id = customer.account_id
            summary["policies_linked"] += 1
        summary["customers_linked"] += 1

    if apply:
        session.commit()
    else:
        session.rollback()

    return summary


def main() -> None:
    run_backfill_main("Backfill party/account identity tables", backfill_party_accounts)


if __name__ == "__main__":
    main()
