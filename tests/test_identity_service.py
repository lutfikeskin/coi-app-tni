import core.history_model  # noqa: F401

from core.application.identity_service import IdentityService
from core.database import Account, AccountPartyRole, Customer, CustomerEntity, Party, PartyAlias, Policy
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


def test_partial_party_id_reuses_existing_party_no_duplicate(mock_db_session):
    party = Party(
        tenant_id=1,
        party_type="organization",
        legal_name="Partial Bridge LLC",
        display_name="Partial Bridge LLC",
    )
    account = Account(
        tenant_id=1,
        account_type="commercial",
        display_name="Partial Bridge LLC",
        status="active",
    )
    mock_db_session.add_all([party, account])
    mock_db_session.flush()
    mock_db_session.add(
        AccountPartyRole(
            tenant_id=1,
            account_id=account.id,
            party_id=party.id,
            role_code="named_insured",
            is_primary=True,
        )
    )
    customer = Customer(full_name="Partial Bridge LLC", party_id=party.id, account_id=None)
    mock_db_session.add(customer)
    mock_db_session.flush()
    policy = Policy(
        customer_id=customer.id,
        policy_number="PARTIAL-1",
        carrier_name="Carrier",
        insured_name="Partial Bridge LLC",
        policy_type="commercial_auto",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    identity = IdentityService(mock_db_session)
    resolution = identity.sync_after_customer_link(
        policy,
        {"policy": {"insured_name": "Partial Bridge LLC"}, "classification": {"policy_type": "commercial_auto"}},
        customer=customer,
    )

    assert resolution is not None
    assert resolution.party_id == party.id
    assert resolution.account_id == account.id
    assert mock_db_session.query(Party).count() == 1
    assert mock_db_session.query(Account).count() == 1
