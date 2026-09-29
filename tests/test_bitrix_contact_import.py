"""Bitrix deal contacts become servicing contacts through preview then apply."""

from __future__ import annotations

from datetime import datetime

import pytest

import core.history_model  # noqa: F401
from core.application.external_references import ExternalReferenceService
from core.application.party_contacts import PartyContactService
from core.contact_points import contact_point_inputs
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    AuditEvent,
    Customer,
    ExternalReference,
    Party,
    PartyContactPoint,
    Policy,
)
from integrations.bitrix.contact_import import (
    ADOPTABLE,
    CONFLICT,
    NO_DEAL,
    READY_EXISTING,
    READY_NEW,
    REFRESH,
    REVIEW,
    BitrixContactImportService,
)
from tests.bitrix_contact_fakes import FakeBitrixContacts
from tests.policy_app import PolicyService

DANA = {
    "NAME": "Dana",
    "LAST_NAME": "Reyes",
    "PHONE": [
        {"VALUE": "555-201-7788", "VALUE_TYPE": "WORK"},
        {"VALUE": "555-201-0000", "VALUE_TYPE": "MOBILE"},
    ],
    "EMAIL": [{"VALUE": "dana@example.com", "VALUE_TYPE": "WORK"}],
}


def _commercial(session, number: str, *, deal_id: str | None) -> Policy:
    ok, message = PolicyService(session).save_policy_from_extraction(
        {
            "classification": {"policy_type": "commercial_auto"},
            "policy": {
                "policy_number": number,
                "carrier_name": "GEICO",
                "insured_name": f"{number} Trucking LLC",
                "effective_date": "2026-03-04",
                "expiration_date": "2027-03-04",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
        }
    )
    assert ok, message
    policy = session.query(Policy).filter_by(policy_number=number).one()
    policy.bitrix_deal_id = deal_id
    session.commit()
    return policy


def _personal(session, number: str, *, deal_id: str) -> Policy:
    account = Account(tenant_id=1, account_type="personal", display_name="P", status="active")
    session.add(account)
    session.flush()
    policy = Policy(policy_number=number, bitrix_deal_id=deal_id, account_id=account.id)
    session.add(policy)
    session.commit()
    return policy


def _person_customer(session, name: str) -> Customer:
    party = Party(
        tenant_id=1, party_type="person", legal_name=name, display_name=name, status="active"
    )
    customer = Customer(full_name=name, party=party)
    session.add(customer)
    session.flush()
    return customer


def _link(session, party_id: int, contact_id: str) -> None:
    ExternalReferenceService(session).link_party(
        tenant_id=1,
        party_id=party_id,
        source_system="bitrix",
        external_type="contact",
        external_id=contact_id,
        seen_at=datetime(2026, 9, 1),
    )


def _preview(session, fake):
    return BitrixContactImportService(session).fetch_preview(fake.client(), tenant_id=1)


def _by_number(preview) -> dict[str, object]:
    return {row.policy_number: row for row in preview.rows}


def _apply(session, preview, *, adopt=frozenset()):
    return BitrixContactImportService(session).apply(
        preview, tenant_id=1, selected_adoptions=set(adopt), correlation_id="corr-1"
    )


def test_preview_classifies_every_branch(mock_db_session):
    s = mock_db_session
    _commercial(s, "NEW-1", deal_id="101")
    _commercial(s, "NODEAL-1", deal_id=None)
    _commercial(s, "MISSING-1", deal_id="404")
    _commercial(s, "NOCONTACT-1", deal_id="103")
    _commercial(s, "BADNAME-1", deal_id="104")
    _commercial(s, "GONE-1", deal_id="105")
    _personal(s, "PERSONAL-1", deal_id="106")
    for i in range(6):
        _commercial(s, f"SHARED-{i}", deal_id=f"2{i}0")
    existing = _person_customer(s, "Kim Lee")
    _link(s, existing.party_id, "7007")
    _commercial(s, "EXISTING-1", deal_id="107")

    refresh = _commercial(s, "REFRESH-1", deal_id="108")
    refresh.customer_id = existing.id
    other = _person_customer(s, "Pat Doe")
    _link(s, other.party_id, "7999")
    conflict = _commercial(s, "CONFLICT-1", deal_id="109")
    conflict.customer_id = other.id
    adopt_customer = _person_customer(s, "Dana Reyes")
    adopt = _commercial(s, "ADOPT-1", deal_id="101")
    adopt.customer_id = adopt_customer.id
    elsewhere_customer = _person_customer(s, "Sam Roe")
    elsewhere = _commercial(s, "ELSEWHERE-1", deal_id="107")
    elsewhere.customer_id = elsewhere_customer.id
    legacy = Customer(full_name="Legacy Customer")
    s.add(legacy)
    s.flush()
    legacy_policy = _commercial(s, "LEGACY-1", deal_id="101")
    legacy_policy.customer_id = legacy.id
    s.commit()

    deals = {
        "101": {"contactId": 7001, "contactIds": [7001]},
        "103": {"contactId": None, "contactIds": []},
        "104": {"contactId": 7004, "contactIds": [7004]},
        "105": {"contactId": 7005, "contactIds": [7005]},
        "106": {"contactId": 7001, "contactIds": [7001]},
        "107": {"contactId": 7007, "contactIds": [7007]},
        "108": {"contactId": 7007, "contactIds": [7007]},
        "109": {"contactId": 7009, "contactIds": [7009]},
        **{f"2{i}0": {"contactId": 7020, "contactIds": [7020]} for i in range(6)},
    }
    contacts = {
        "7001": DANA,
        "7004": {"NAME": "Acme", "LAST_NAME": "Trucking LLC"},
        "7007": {"NAME": "Kim", "LAST_NAME": "Lee"},
        "7009": {"NAME": "Pat", "LAST_NAME": "Doe"},
        "7020": {"NAME": "Broker", "LAST_NAME": "Office"},
    }
    rows = _by_number(_preview(s, FakeBitrixContacts(deals, contacts)))

    expected = {
        "NEW-1": (READY_NEW, None),
        "NODEAL-1": (NO_DEAL, None),
        "MISSING-1": (REVIEW, "deal_missing_in_bitrix"),
        "NOCONTACT-1": (REVIEW, "no_contact"),
        "BADNAME-1": (REVIEW, "contact_name_unusable"),
        "GONE-1": (REVIEW, "contact_missing_in_bitrix"),
        "PERSONAL-1": (REVIEW, "account_not_commercial"),
        "SHARED-0": (REVIEW, "contact_shared"),
        "EXISTING-1": (READY_EXISTING, None),
        "REFRESH-1": (REFRESH, None),
        "CONFLICT-1": (CONFLICT, "linked_to_other_contact"),
        "ADOPT-1": (ADOPTABLE, None),
        "ELSEWHERE-1": (REVIEW, "contact_linked_elsewhere"),
        "LEGACY-1": (REVIEW, "customer_without_person_party"),
    }
    assert {number: (rows[number].status, rows[number].reason) for number in expected} == expected
    assert rows["NEW-1"].primary_phone == "555-201-7788"
    assert rows["NEW-1"].primary_email == "dana@example.com"
    assert rows["ADOPT-1"].name_differs is False
    assert rows["REFRESH-1"].name_differs is False


def test_apply_creates_one_person_for_policies_sharing_a_contact(mock_db_session):
    s = mock_db_session
    first = _commercial(s, "NEW-1", deal_id="101")
    second = _commercial(s, "NEW-2", deal_id="102")
    fake = FakeBitrixContacts(
        {
            "101": {"contactId": 7001, "contactIds": [7001]},
            "102": {"contactId": 7001, "contactIds": [7001]},
        },
        {"7001": DANA},
    )
    preview = _preview(s, fake)
    assert [row.status for row in preview.rows] == [READY_NEW, READY_NEW]

    result = _apply(s, preview)

    assert (result.linked_new, result.linked_existing, result.skipped) == (1, 1, [])
    people = s.query(Customer).filter_by(full_name="Dana Reyes").all()
    assert len(people) == 1
    person = people[0]
    assert {s.get(Policy, first.id).customer_id, s.get(Policy, second.id).customer_id} == {
        person.id
    }
    reference = s.query(ExternalReference).one()
    assert (reference.external_id, reference.party_id) == ("7001", person.party_id)
    decisions = s.query(AccountAssignmentDecision).order_by(AccountAssignmentDecision.id).all()
    assert [d.evidence_categories for d in decisions] == [
        ["operator_created_person", "bitrix_deal_contact"],
        ["operator_selected_ids", "bitrix_deal_contact"],
    ]
    assert {d.idempotency_key for d in decisions} == {
        f"bitrix-contact:{first.id}:7001",
        f"bitrix-contact:{second.id}:7001",
    }
    assert (
        s.query(AccountPartyRole)
        .filter_by(party_id=person.party_id, role_code="servicing_contact", ended_at=None)
        .count()
        == 2
    )
    points = PartyContactService(s).active_points(tenant_id=1, party_id=person.party_id)
    assert {(p.kind, p.normalized_value, p.is_primary) for p in points} == {
        ("phone", "+15552017788", True),
        ("phone", "+15552010000", False),
        ("email", "dana@example.com", True),
    }
    audits = s.query(AuditEvent).filter_by(action="integration.bitrix_contact_linked").all()
    assert len(audits) == 2
    encoded = str([a.metadata_json for a in audits])
    for secret in ("Dana", "Reyes", "555", "dana@example.com", "7001"):
        assert secret not in encoded

    again = _preview(s, fake)
    assert [row.status for row in again.rows] == [REFRESH, REFRESH]
    counts_before = (
        s.query(AccountAssignmentDecision).count(),
        s.query(PartyContactPoint).count(),
        s.query(Customer).count(),
    )
    second_result = _apply(s, again)
    assert (second_result.applied, second_result.unchanged) == (0, 2)
    assert (
        s.query(AccountAssignmentDecision).count(),
        s.query(PartyContactPoint).count(),
        s.query(Customer).count(),
    ) == counts_before


def test_apply_skips_a_policy_that_changed_after_the_preview(mock_db_session):
    s = mock_db_session
    policy = _commercial(s, "NEW-1", deal_id="101")
    fake = FakeBitrixContacts({"101": {"contactId": 7001, "contactIds": [7001]}}, {"7001": DANA})
    preview = _preview(s, fake)
    s.get(Policy, policy.id).version += 1
    s.commit()

    result = _apply(s, preview)

    assert result.applied == 0
    assert [(pid, reason) for pid, reason, _ in result.skipped] == [(policy.id, "stale")]
    assert s.query(Customer).count() == 0
    assert s.query(ExternalReference).count() == 0


def test_bitrix_failure_marks_rows_lookup_failed_and_writes_nothing(mock_db_session):
    s = mock_db_session
    _commercial(s, "NEW-1", deal_id="101")
    fake = FakeBitrixContacts({"101": {"contactId": 7001, "contactIds": [7001]}}, {"7001": DANA})
    fake.fail_methods.add("crm.contact.list")

    preview = _preview(s, fake)

    assert preview.complete is False
    assert [(row.status, row.reason) for row in preview.rows] == [(REVIEW, "lookup_failed")]
    assert _apply(s, preview).applied == 0
    assert s.query(Customer).count() == 0


def test_adoption_applies_only_when_selected_and_conflicts_never_write(mock_db_session):
    s = mock_db_session
    customer = _person_customer(s, "Dana Reyes")
    adopt = _commercial(s, "ADOPT-1", deal_id="101")
    adopt.customer_id = customer.id
    other = _person_customer(s, "Pat Doe")
    _link(s, other.party_id, "7999")
    conflict = _commercial(s, "CONFLICT-1", deal_id="109")
    conflict.customer_id = other.id
    s.commit()
    fake = FakeBitrixContacts(
        {
            "101": {"contactId": 7001, "contactIds": [7001]},
            "109": {"contactId": 7009, "contactIds": [7009]},
        },
        {
            "7001": DANA,
            "7009": {"NAME": "Pat", "LAST_NAME": "Doe", "PHONE": [{"VALUE": "555-333-4444"}]},
        },
    )

    unselected = _apply(s, _preview(s, fake))
    assert unselected.applied == 0
    assert s.query(PartyContactPoint).count() == 0

    selected = _apply(s, _preview(s, fake), adopt={adopt.id})
    assert selected.adopted == 1
    assert s.get(Policy, adopt.id).customer_id == customer.id
    assert s.query(AccountAssignmentDecision).count() == 0
    assert {ref.external_id for ref in s.query(ExternalReference)} == {"7001", "7999"}
    assert s.query(PartyContactPoint).filter_by(party_id=other.party_id).count() == 0


def test_refresh_keeps_manual_contact_points(mock_db_session):
    s = mock_db_session
    customer = _person_customer(s, "Dana Reyes")
    policy = _commercial(s, "REFRESH-1", deal_id="101")
    policy.customer_id = customer.id
    _link(s, customer.party_id, "7001")
    PartyContactService(s).sync_source_points(
        tenant_id=1,
        party_id=customer.party_id,
        source="manual",
        points=contact_point_inputs([("555-999-0000", None)], []),
        seen_at=datetime(2026, 9, 1),
        complete=True,
    )
    s.commit()
    fake = FakeBitrixContacts({"101": {"contactId": 7001, "contactIds": [7001]}}, {"7001": DANA})

    result = _apply(s, _preview(s, fake))

    assert result.refreshed == 1
    active = PartyContactService(s).active_points(tenant_id=1, party_id=customer.party_id)
    manual = [p for p in active if p.source == "manual"]
    assert [(p.normalized_value, p.is_primary) for p in manual] == [("+15559990000", True)]
    assert {p.normalized_value for p in active if p.source == "bitrix"} == {
        "+15552017788",
        "+15552010000",
        "dana@example.com",
    }
    assert (
        s.query(AuditEvent).filter_by(action="integration.bitrix_contact_points_updated").count()
        == 1
    )


def test_no_bitrix_call_happens_inside_an_open_transaction(mock_db_session):
    s = mock_db_session
    _commercial(s, "NEW-1", deal_id="101")

    def assert_no_transaction(method, payload):
        assert not s.in_transaction(), method

    fake = FakeBitrixContacts(
        {"101": {"contactId": 7001, "contactIds": [7001]}},
        {"7001": DANA},
        on_call=assert_no_transaction,
    )
    preview = _preview(s, fake)
    assert [row.status for row in preview.rows] == [READY_NEW]
    assert {method for method, _ in fake.calls} == {"crm.item.list", "crm.contact.list"}


@pytest.mark.parametrize("tenant_id", [2])
def test_preview_ignores_policies_of_another_tenant(mock_db_session, tenant_id):
    s = mock_db_session
    _commercial(s, "NEW-1", deal_id="101")
    fake = FakeBitrixContacts({"101": {"contactId": 7001, "contactIds": [7001]}}, {"7001": DANA})
    preview = BitrixContactImportService(s).fetch_preview(fake.client(), tenant_id=tenant_id)
    assert preview.rows == ()
