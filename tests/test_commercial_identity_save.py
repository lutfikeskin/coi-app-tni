import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers

from core.customer_resolver import CustomerResolver
from core.database import Account, AccountPartyRole, Customer, Party, Policy
from tests.policy_app import PolicyService


def _commercial_extraction(policy_number: str, insured_name: str, business_name: str | None = None):
    policy = {
        "policy_number": policy_number,
        "carrier_name": "GEICO",
        "insured_name": insured_name,
        "effective_date": "2026-03-04",
        "expiration_date": "2027-03-04",
    }
    if business_name:
        policy["business_name"] = business_name
    return {
        "classification": {"policy_type": "commercial_auto"},
        "policy": policy,
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }


def test_commercial_organization_save_creates_unassigned_named_insured_account(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _commercial_extraction("ORG-1001", "2U EXPRESS INC", "2U EXPRESS INC")

    success, message = svc.save_policy_from_extraction(payload)

    assert success is True, message
    saved_policy = mock_db_session.query(Policy).filter_by(policy_number="ORG-1001").one()
    account = mock_db_session.get(Account, saved_policy.account_id)
    party = mock_db_session.query(Party).filter_by(legal_name="2U EXPRESS INC").one()

    assert saved_policy.customer_id is None
    assert account is not None
    assert account.display_name == "2U EXPRESS INC"
    assert party.party_type == "organization"
    assert mock_db_session.query(AccountPartyRole).filter_by(
        account_id=account.id,
        party_id=party.id,
        role_code="named_insured",
    ).one()
    assert mock_db_session.query(Customer).count() == 0


def test_save_without_insured_name_is_blocked(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _commercial_extraction("ORG-EMPTY", "")
    payload["policy"]["insured_name"] = ""

    success, message = svc.save_policy_from_extraction(payload)

    assert success is False
    assert "named insured" in message.lower()
    assert mock_db_session.query(Customer).count() == 0
