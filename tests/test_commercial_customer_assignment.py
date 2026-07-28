import core.history_model  # noqa: F401

from datetime import datetime

from core.application.identity_service import IdentityService
from core.database import AccountPartyRole, Customer, Party, Policy
from core.services import PolicyService


def _commercial_payload(number: str, *, customer_id: int | None = None) -> dict:
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": number,
            "carrier_name": "GEICO",
            "insured_name": "Ayaz LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    if customer_id is not None:
        payload["_review_confirm_customer_id"] = customer_id
    return payload


def test_exact_duplicate_can_apply_confirmed_customer_without_history(mock_db_session):
    service = PolicyService(mock_db_session)
    ok, _ = service.save_policy_from_extraction(_commercial_payload("ASSIGN-EXACT-1"))
    assert ok is True
    customer = Customer(full_name="Ari Galli")
    mock_db_session.add(customer)
    mock_db_session.commit()

    history_before = mock_db_session.query(Policy).filter_by(policy_number="ASSIGN-EXACT-1").one().history
    ok, message = service.save_policy_from_extraction(
        _commercial_payload("ASSIGN-EXACT-1", customer_id=customer.id)
    )

    assert ok is True
    assert "customer assignment" in message.lower()
    policy = mock_db_session.query(Policy).filter_by(policy_number="ASSIGN-EXACT-1").one()
    assert policy.customer_id == customer.id
    assert policy.history == history_before


def test_same_named_commercial_policies_create_separate_accounts(mock_db_session):
    service = PolicyService(mock_db_session)

    first_ok, _ = service.save_policy_from_extraction(_commercial_payload("AYAZ-DUP-1"))
    second_ok, _ = service.save_policy_from_extraction(_commercial_payload("AYAZ-DUP-2"))

    assert first_ok is True
    assert second_ok is True
    policies = (
        mock_db_session.query(Policy)
        .filter(Policy.policy_number.in_(("AYAZ-DUP-1", "AYAZ-DUP-2")))
        .order_by(Policy.policy_number)
        .all()
    )
    assert len(policies) == 2
    assert policies[0].account_id != policies[1].account_id
    assert mock_db_session.query(Party).filter_by(
        party_type="organization", legal_name="Ayaz LLC"
    ).count() == 2


def test_missing_named_insured_role_repairs_within_existing_policy_account(mock_db_session):
    service = PolicyService(mock_db_session)
    ok, _ = service.save_policy_from_extraction(_commercial_payload("REPAIR-ACCOUNT-1"))
    assert ok is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="REPAIR-ACCOUNT-1").one()
    original_account_id = policy.account_id
    role = mock_db_session.query(AccountPartyRole).filter_by(
        account_id=original_account_id, role_code="named_insured", ended_at=None
    ).one()
    role.ended_at = datetime.utcnow()
    mock_db_session.commit()

    result = IdentityService(mock_db_session).sync_commercial_named_insured(
        policy, _commercial_payload("REPAIR-ACCOUNT-1"), customer=None
    )
    mock_db_session.commit()

    assert result.account_id == original_account_id
    assert policy.account_id == original_account_id
    assert mock_db_session.query(AccountPartyRole).filter_by(
        account_id=original_account_id, role_code="named_insured", ended_at=None
    ).count() == 1


def test_same_named_people_can_be_stored(mock_db_session):
    mock_db_session.add_all(
        [
            Party(
                tenant_id=1,
                party_type="person",
                legal_name="John Smith",
                display_name="John Smith",
                status="active",
            ),
            Party(
                tenant_id=1,
                party_type="person",
                legal_name="John Smith",
                display_name="John Smith",
                status="active",
            ),
        ]
    )
    mock_db_session.commit()

    assert mock_db_session.query(Party).filter_by(
        party_type="person", legal_name="John Smith"
    ).count() == 2


def test_organization_shaped_customer_cannot_be_confirmed_as_servicing_contact(mock_db_session):
    service = PolicyService(mock_db_session)
    party = Party(
        tenant_id=1,
        party_type="organization",
        legal_name="Ayaz LLC",
        display_name="Ayaz LLC",
        status="active",
    )
    customer = Customer(full_name="Ayaz LLC", party=party)
    mock_db_session.add(customer)
    mock_db_session.commit()

    ok, message = service.save_policy_from_extraction(
        _commercial_payload("REJECT-ORG-CONFIRM-1", customer_id=customer.id)
    )

    assert ok is False
    assert "person/contact" in message
    mock_db_session.refresh(customer)
    assert customer.party_id == party.id
