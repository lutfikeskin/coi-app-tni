"""Policy ledger premium sort and customer certificate summary on PostgreSQL."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from core.application.dto.policies import PolicySearchQuery
from core.application.policy_query import PolicyQueryService
from core.database import Customer, DocumentIssuance, Policy

pytestmark = pytest.mark.postgres


def test_premium_sort_casts_only_numeric_usd_amounts_on_postgres(postgres_engine):
    Session = sessionmaker(bind=postgres_engine)
    token = uuid4().hex[:12]
    amounts = {
        "A": ("$1,000.00", "1000", "USD"),
        "B": ("$250.50", "250.50", None),
        # Older record without a stored amount, a value PostgreSQL cannot cast,
        # and another currency: all listed last, and none may break the query.
        "C": ("$99,999.00", None, None),
        "D": ("1.000.00", "1.000.00", "USD"),
        "E": ("€5,000", "5000", "EUR"),
    }
    with Session() as session:
        for suffix, (premium, amount, currency) in amounts.items():
            session.add(
                Policy(
                    policy_number=f"PSORT-{token}-{suffix}",
                    insured_name=f"Premium Sort {token}",
                    premium=premium,
                    premium_amount=amount,
                    premium_currency=currency,
                )
            )
        session.commit()

    try:
        with Session() as session:
            service = PolicyQueryService(session)

            def order(sort: str) -> list[str]:
                result = service.list_policy_summaries(PolicySearchQuery(query=token, sort=sort))
                return [item.policy_number.rsplit("-", 1)[1] for item in result.items]

            ascending = order("premium_asc")
            descending = order("premium_desc")

        assert ascending[:2] == ["B", "A"]
        assert set(ascending[2:]) == {"C", "D", "E"}
        assert descending[:2] == ["A", "B"]
        assert set(descending[2:]) == {"C", "D", "E"}
    finally:
        with Session() as session:
            session.query(Policy).filter(Policy.policy_number.like(f"PSORT-{token}-%")).delete(
                synchronize_session=False
            )
            session.commit()


def test_customer_certificates_are_counted_on_postgres(postgres_engine):
    Session = sessionmaker(bind=postgres_engine)
    token = uuid4().hex[:12]
    now = datetime.utcnow()
    with Session() as session:
        customer = Customer(full_name=f"Certificate Customer {token}")
        policy = Policy(policy_number=f"PCERT-{token}", insured_name="Cert Insured")
        policy.customer = customer
        session.add_all([customer, policy])
        session.flush()
        for holder, days, kind in (
            ("Recent", 2, "certificate_of_insurance"),
            ("Older", 400, "certificate_of_insurance"),
            ("Not a COI", 1, "cancellation_request"),
        ):
            session.add(
                DocumentIssuance(
                    tenant_id=1,
                    issued_at=now - timedelta(days=days),
                    policy_id=policy.id,
                    customer_id=customer.id,
                    holder_name=holder,
                    holder_name_key=holder.lower(),
                    document_kind=kind,
                    delivery_channel="single_pdf",
                )
            )
        session.commit()
        customer_id, policy_id = int(customer.id), int(policy.id)

    try:
        with Session() as session:
            detail = PolicyQueryService(session).get_customer_detail_dto(customer_id, tenant_id=1)
        assert detail is not None
        assert detail.certificate_count == 2
        assert detail.certificates_last_year == 1
        assert [row.holder_name for row in detail.recent_certificates] == ["Recent", "Older"]
    finally:
        with Session() as session:
            session.query(DocumentIssuance).filter(DocumentIssuance.policy_id == policy_id).delete(
                synchronize_session=False
            )
            session.query(Policy).filter(Policy.id == policy_id).delete(synchronize_session=False)
            session.query(Customer).filter(Customer.id == customer_id).delete(
                synchronize_session=False
            )
            session.commit()
