"""Servicing contact summary: contact points first, legacy customer columns second."""

from __future__ import annotations

from datetime import datetime

from core.application.dto.policies import PolicySearchQuery
from core.application.party_contacts import PartyContactService
from core.application.policy_query import PolicyQueryService
from core.application.policy_service_support import (
    policy_contact_email,
    servicing_contact_summary,
)
from core.contact_points import contact_point_inputs
from core.database import Customer, Party, Policy

T0 = datetime(2026, 9, 29, 12, 0, 0)


def _customer(session, *, email=None, phone=None, with_party=True) -> Customer:
    party = (
        Party(
            tenant_id=1,
            party_type="person",
            legal_name="Dana Reyes",
            display_name="Dana Reyes",
            status="active",
        )
        if with_party
        else None
    )
    customer = Customer(
        full_name="Dana Reyes", primary_email=email, primary_phone=phone, party=party
    )
    session.add(customer)
    session.flush()
    return customer


def _points(session, customer, phones=(), emails=(), source="bitrix", complete=True):
    PartyContactService(session).sync_source_points(
        tenant_id=1,
        party_id=customer.party_id,
        source=source,
        points=contact_point_inputs(list(phones), list(emails)),
        seen_at=T0,
        complete=complete,
    )
    session.expire(customer.party, ["contact_points"])


def test_summary_prefers_contact_points_then_legacy_columns(mock_db_session):
    customer = _customer(mock_db_session, email="legacy@fleet.example", phone="555-000-1111")
    assert servicing_contact_summary(customer).phone == "555-000-1111"

    _points(mock_db_session, customer, phones=[("555-201-7788", "WORK"), ("555-201-0000", None)])
    summary = servicing_contact_summary(customer)

    assert summary.phone == "555-201-7788"
    assert summary.email == "legacy@fleet.example"  # no email point yet
    assert [(p.kind, p.value, p.is_primary) for p in summary.points] == [
        ("phone", "555-201-7788", True),
        ("phone", "555-201-0000", False),
    ]
    assert servicing_contact_summary(None) is None


def test_summary_ignores_ended_points(mock_db_session):
    customer = _customer(mock_db_session)
    _points(mock_db_session, customer, emails=[("old@fleet.example", None)])
    _points(mock_db_session, customer, emails=[("new@fleet.example", None)])

    summary = servicing_contact_summary(customer)

    assert summary.email == "new@fleet.example"
    assert [p.value for p in summary.points] == ["new@fleet.example"]


def test_coi_email_order_is_bitrix_deal_then_contact_point_then_legacy(mock_db_session):
    customer = _customer(mock_db_session, email="legacy@fleet.example")
    policy = Policy(policy_number="POL-1", customer=customer)
    mock_db_session.add(policy)
    mock_db_session.flush()
    assert policy_contact_email(policy) == "legacy@fleet.example"

    _points(mock_db_session, customer, emails=[("dana@fleet.example", "WORK")])
    assert policy_contact_email(policy) == "dana@fleet.example"

    policy.bitrix_contact_email = " deal@fleet.example "
    assert policy_contact_email(policy) == "deal@fleet.example"


def test_policy_search_matches_servicing_contact_phone_and_email(mock_db_session):
    customer = _customer(mock_db_session)
    _points(
        mock_db_session,
        customer,
        phones=[("(555) 201-7788", None)],
        emails=[("Dana@Fleet.example", None)],
    )
    mock_db_session.add_all(
        [
            Policy(policy_number="MATCH-1", customer=customer),
            Policy(policy_number="OTHER-1"),
        ]
    )
    mock_db_session.commit()
    service = PolicyQueryService(mock_db_session)

    for term in ("555-201-7788", "+1 555 201 7788", "dana@fleet.EXAMPLE"):
        result = service.list_policy_summaries(PolicySearchQuery(query=term, page=1, page_size=25))
        assert [item.policy_number for item in result.items] == ["MATCH-1"], term

    ended = service.list_policy_summaries(
        PolicySearchQuery(query="555-999-0000", page=1, page_size=25)
    )
    assert ended.items == ()
