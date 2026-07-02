import core.history_model  # noqa: F401

from core.application.identity_service import IdentityService
from core.database import Account, Customer, CustomerEntity, Party, PartyAlias, Policy
from core.services import PolicyService


def test_identity_service_creates_organization_account_on_save(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "ID-ORG-1",
            "carrier_name": "GEICO",
            "insured_name": "2U EXPRESS INC",
            "business_name": "2U EXPRESS INC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    success, _ = svc.save_policy_from_extraction(payload)
    assert success is True

    customer = mock_db_session.query(Customer).one()
    account = mock_db_session.query(Account).one()
    party = mock_db_session.query(Party).one()
    policy = mock_db_session.query(Policy).one()

    assert customer.account_id == account.id
    assert customer.party_id == party.id
    assert policy.account_id == account.id
    assert account.account_type == "commercial"
    assert party.party_type == "organization"


def test_identity_service_add_party_alias_dedupes(mock_db_session):
    party = Party(
        tenant_id=1,
        party_type="organization",
        legal_name="Acme LLC",
        display_name="Acme LLC",
    )
    mock_db_session.add(party)
    mock_db_session.flush()

    identity = IdentityService(mock_db_session)
    identity.add_party_alias(party.id, "Acme Logistics", "dba", source="manual")
    identity.add_party_alias(party.id, "Acme Logistics", "dba", source="manual")
    mock_db_session.commit()

    aliases = mock_db_session.query(PartyAlias).filter_by(party_id=party.id).all()
    assert len(aliases) == 1
