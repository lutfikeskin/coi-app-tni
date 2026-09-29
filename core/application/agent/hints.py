"""Page hints: facts worth a look, computed from records without a model call."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from core import business_time
from core.application.policy_lifecycle import resolve_policy_status
from core.database import Customer, Policy

MAX_HINTS = 4


def _hint(text: str, question: str) -> dict[str, str]:
    return {"text": text, "question": question}


def policy_hints(policy: Policy, today: date | None = None) -> list[dict[str, str]]:
    today = today or business_time.today()
    hints = []
    status = resolve_policy_status(policy, today=today)
    if status == "active" and policy.expiration_date:
        days = (policy.expiration_date - today).days
        if 0 <= days <= 30:
            hints.append(
                _hint(
                    f"Expires in {days} days",
                    "This policy expires soon. What should I check before renewal?",
                )
            )
    if status == "expired":
        hints.append(_hint("Expired", "Is there a newer policy for this insured?"))
    if not policy.customer_id:
        hints.append(_hint("No customer linked", "Which customer should this policy belong to?"))
    if not (policy.insured_address and policy.insured_city and policy.insured_zip):
        hints.append(
            _hint(
                "Insured address incomplete",
                "Which insured address fields are missing on this policy?",
            )
        )
    if not policy.naic_number:
        hints.append(_hint("NAIC not recorded", "What is missing on this policy's record?"))
    if not policy.bitrix_responsible_agent_name:
        hints.append(_hint("No responsible agent", "Who handles this account in Bitrix?"))
    return hints[:MAX_HINTS]


def customer_hints(
    session: Session, customer: Customer, today: date | None = None
) -> list[dict[str, str]]:
    today = today or business_time.today()
    hints = []
    policies = session.query(Policy).filter(Policy.customer_id == customer.id).all()
    soon = [
        policy
        for policy in policies
        if resolve_policy_status(policy, today=today) == "active"
        and policy.expiration_date
        and 0 <= (policy.expiration_date - today).days <= 30
    ]
    if soon:
        hints.append(
            _hint(
                f"{len(soon)} policy expiring within 30 days",
                "Which of this customer's policies expire soon?",
            )
        )
    if not customer.primary_email:
        hints.append(
            _hint("No email on file", "What contact details do we have for this customer?")
        )
    if customer.needs_real_name_entry:
        hints.append(_hint("Name needs review", "What names appear on this customer's policies?"))
    return hints[:MAX_HINTS]


def page_hints(session: Session, resource_type: str, resource_id: int) -> list[dict[str, Any]]:
    if resource_type == "policy":
        policy = session.get(Policy, resource_id)
        return policy_hints(policy) if policy is not None else []
    if resource_type == "customer":
        customer = session.get(Customer, resource_id)
        return customer_hints(session, customer) if customer is not None else []
    return []
