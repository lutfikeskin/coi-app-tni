import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers

from core.customer_resolver import CustomerResolver
from core.database import Customer, Policy
from core.services import PolicyService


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


def test_commercial_organization_save_links_customer_without_real_name_flag(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _commercial_extraction("ORG-1001", "2U EXPRESS INC", "2U EXPRESS INC")

    success, message = svc.save_policy_from_extraction(payload)

    assert success is True, message
    customer = mock_db_session.query(Customer).one()
    saved_policy = mock_db_session.query(Policy).filter_by(policy_number="ORG-1001").one()

    assert customer.full_name == "2U EXPRESS INC"
    assert customer.needs_real_name_entry is False
    assert saved_policy.customer_id == customer.id
    assert any(entity.entity_type == "organization" for entity in customer.entities)


def test_save_without_insured_name_is_blocked(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = _commercial_extraction("ORG-EMPTY", "")
    payload["policy"]["insured_name"] = ""

    success, message = svc.save_policy_from_extraction(payload)

    assert success is False
    assert "named insured" in message.lower()
    assert mock_db_session.query(Customer).count() == 0
