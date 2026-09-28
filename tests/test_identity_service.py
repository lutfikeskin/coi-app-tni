from datetime import datetime

import pytest
from sqlalchemy.exc import IntegrityError

import core.history_model  # noqa: F401
from core.application.identity_service import IdentityService
from core.database import (
    Account,
    AccountPartyRole,
    Customer,
    CustomerEntity,
    Party,
    PartyAlias,
    Policy,
)
from tests.policy_app import PolicyService


def test_commercial_save_creates_named_insured_account_without_customer(mock_db_session):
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

    assert mock_db_session.query(Customer).count() == 0
    account = mock_db_session.query(Account).one()
    party = mock_db_session.query(Party).one()
    policy = mock_db_session.query(Policy).one()

    assert policy.customer_id is None
    assert policy.account_id == account.id
    assert account.account_type == "commercial"
    assert party.party_type == "organization"
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(account_id=account.id, party_id=party.id, role_code="named_insured")
        .one()
    )


def test_confirmed_customer_is_servicing_contact_on_commercial_account(mock_db_session):
    svc = PolicyService(mock_db_session)
    ari = Customer(full_name="Ari Galli")
    mock_db_session.add(ari)
    mock_db_session.commit()
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "ARI-AYAZ-1",
            "carrier_name": "GEICO",
            "insured_name": "Ayaz LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "_review_confirm_customer_id": ari.id,
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    success, _ = svc.save_policy_from_extraction(payload)
    assert success is True

    policy = mock_db_session.query(Policy).filter_by(policy_number="ARI-AYAZ-1").one()
    account = mock_db_session.get(Account, policy.account_id)
    assert policy.customer_id == ari.id
    assert account is not None and account.display_name == "Ayaz LLC"
    assert ari.account_id is None
    contact_party = mock_db_session.get(Party, ari.party_id)
    assert contact_party is not None and contact_party.party_type == "person"
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(
            account_id=account.id,
            party_id=contact_party.id,
            role_code="servicing_contact",
        )
        .one()
    )


def test_commercial_save_rejects_business_as_new_servicing_customer(mock_db_session):
    svc = PolicyService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "REJECT-BUSINESS-1",
            "carrier_name": "GEICO",
            "insured_name": "Ayaz LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
        },
        "_review_create_customer_name": "Ayaz LLC",
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }

    success, message = svc.save_policy_from_extraction(payload)

    assert success is False
    assert "person/contact" in message
    assert mock_db_session.query(Customer).count() == 0


def test_apply_review_identity_confirms_without_payload_flags(mock_db_session):
    svc = PolicyService(mock_db_session)
    assert (
        svc.save_policy_from_extraction(
            {
                "classification": {"policy_type": "commercial_auto"},
                "policy": {
                    "policy_number": "APPLY-ID-1",
                    "carrier_name": "GEICO",
                    "insured_name": "Ayaz LLC",
                    "effective_date": "2026-03-04",
                    "expiration_date": "2027-03-04",
                },
                "vehicles": [],
                "drivers": [],
                "coverages": [],
            }
        )[0]
        is True
    )
    policy = mock_db_session.query(Policy).filter_by(policy_number="APPLY-ID-1").one()
    ari = Customer(full_name="Ari Galli")
    mock_db_session.add(ari)
    mock_db_session.commit()

    ok, error = IdentityService(mock_db_session).apply_review_identity(
        policy=policy,
        confirm_customer_id=ari.id,
        deny_customer_match=False,
        create_customer_name="",
    )
    mock_db_session.commit()

    assert ok is True
    assert error is None
    assert policy.customer_id == ari.id
    assert "_review_confirm_customer_id" not in {
        key for key in dir(policy) if key.startswith("_review")
    }


def test_unmatched_personal_policy_stays_unassigned_without_explicit_create(mock_db_session):
    svc = PolicyService(mock_db_session)
    success, _ = svc.save_policy_from_extraction(
        {
            "classification": {"policy_type": "personal_auto"},
            "policy": {
                "policy_number": "UNASSIGNED-PERSON-1",
                "carrier_name": "GEICO",
                "insured_name": "Unknown Person",
                "effective_date": "2026-03-04",
                "expiration_date": "2027-03-04",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
        }
    )

    assert success is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="UNASSIGNED-PERSON-1").one()
    assert policy.customer_id is None
    assert mock_db_session.query(Customer).count() == 0


def test_active_account_party_role_is_unique_but_ended_role_is_retained(mock_db_session):
    party = Party(
        tenant_id=1, party_type="person", legal_name="Ari Galli", display_name="Ari Galli"
    )
    account = Account(
        tenant_id=1, account_type="commercial", display_name="Ayaz LLC", status="active"
    )
    mock_db_session.add_all([party, account])
    mock_db_session.flush()
    role = AccountPartyRole(
        tenant_id=1,
        account_id=account.id,
        party_id=party.id,
        role_code="servicing_contact",
    )
    mock_db_session.add(role)
    mock_db_session.commit()

    mock_db_session.add(
        AccountPartyRole(
            tenant_id=1,
            account_id=account.id,
            party_id=party.id,
            role_code="servicing_contact",
        )
    )
    with pytest.raises(IntegrityError):
        mock_db_session.commit()
    mock_db_session.rollback()

    role.ended_at = datetime.utcnow()
    mock_db_session.add(
        AccountPartyRole(
            tenant_id=1,
            account_id=account.id,
            party_id=party.id,
            role_code="servicing_contact",
        )
    )
    mock_db_session.commit()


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
        {
            "policy": {"insured_name": "Partial Bridge LLC"},
            "classification": {"policy_type": "commercial_auto"},
        },
        customer=customer,
    )

    assert resolution is not None
    assert resolution.party_id == party.id
    assert resolution.account_id == account.id
    assert mock_db_session.query(Party).count() == 1
    assert mock_db_session.query(Account).count() == 1


def test_repair_customer_personal_name_happy_path(mock_db_session):
    from core.audit import AuditActor
    from core.database import AuditEvent

    customer = Customer(
        full_name="TEMP PLACEHOLDER",
        needs_real_name_entry=True,
        version=1,
    )
    mock_db_session.add(customer)
    mock_db_session.commit()

    actor = AuditActor(user_id=1, email="ops@example.com", role="admin")
    identity = IdentityService(mock_db_session, actor=actor)
    updated = identity.repair_customer_personal_name(
        customer.id,
        "  Jane Operator  ",
        expected_version=1,
    )
    mock_db_session.commit()

    assert updated.full_name == "Jane Operator"
    assert updated.needs_real_name_entry is False
    assert updated.version == 2
    entities = mock_db_session.query(CustomerEntity).filter_by(customer_id=customer.id).all()
    assert any(e.entity_name == "Jane Operator" and e.entity_type == "personal" for e in entities)
    event = (
        mock_db_session.query(AuditEvent).filter_by(action="customer.personal_name_repaired").one()
    )
    assert event.outcome == "success"
    assert event.category == "database"
    assert event.object_id == str(customer.id)


def test_repair_customer_personal_name_rejects_blank_and_stale(mock_db_session):
    from core.application.errors import ApplicationValidationError, StaleVersionError

    customer = Customer(full_name="Needs Name", needs_real_name_entry=True, version=3)
    mock_db_session.add(customer)
    mock_db_session.commit()

    identity = IdentityService(mock_db_session)
    try:
        identity.repair_customer_personal_name(customer.id, "   ", expected_version=3)
        assert False, "expected ApplicationValidationError"
    except ApplicationValidationError:
        pass

    try:
        identity.repair_customer_personal_name(customer.id, "Real Name", expected_version=2)
        assert False, "expected StaleVersionError"
    except StaleVersionError:
        pass

    mock_db_session.refresh(customer)
    assert customer.full_name == "Needs Name"
    assert customer.version == 3


def test_add_customer_alternate_entity_happy_and_invalid(mock_db_session):
    from core.application.errors import ApplicationValidationError, ResourceNotFoundError
    from core.audit import AuditActor
    from core.database import AuditEvent

    customer = Customer(full_name="Alex Driver", version=1)
    mock_db_session.add(customer)
    mock_db_session.commit()

    actor = AuditActor(user_id=2, email="ops@example.com", role="operator")
    identity = IdentityService(mock_db_session, actor=actor)
    updated = identity.add_customer_alternate_entity(
        customer.id,
        "Alex Logistics LLC",
        "business",
        expected_version=1,
    )
    mock_db_session.commit()

    assert updated.version == 2
    entity = (
        mock_db_session.query(CustomerEntity)
        .filter_by(customer_id=customer.id, entity_name="Alex Logistics LLC")
        .one()
    )
    assert entity.entity_type == "business"
    assert entity.source == "manual"
    mock_db_session.query(AuditEvent).filter_by(action="customer.alternate_entity_added").one()

    try:
        identity.add_customer_alternate_entity(
            customer.id,
            "Bad Type Co",
            "franchise",
            expected_version=2,
        )
        assert False, "expected ApplicationValidationError"
    except ApplicationValidationError:
        pass

    try:
        identity.add_customer_alternate_entity(
            999999,
            "Missing",
            "dba",
            expected_version=1,
        )
        assert False, "expected ResourceNotFoundError"
    except ResourceNotFoundError:
        pass


def _saved_commercial_policy(session, number: str) -> Policy:
    assert (
        PolicyService(session).save_policy_from_extraction(
            {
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
        )[0]
        is True
    )
    return session.query(Policy).filter_by(policy_number=number).one()


@pytest.mark.parametrize(
    ("party_kwargs", "label"),
    [
        ({"tenant_id": 2}, "other tenant"),
        ({"status": "inactive"}, "inactive party"),
        ({"party_type": "organization"}, "organization party"),
    ],
)
def test_apply_review_identity_rejects_customer_outside_tenant_or_inactive(
    mock_db_session, party_kwargs, label
):
    policy = _saved_commercial_policy(mock_db_session, f"REVIEW-TENANT-{label[:3]}")
    values = {
        "tenant_id": 1,
        "party_type": "person",
        "legal_name": "Ari Galli",
        "display_name": "Ari Galli",
        "status": "active",
    }
    values.update(party_kwargs)
    foreign = Customer(full_name="Ari Galli", party=Party(**values))
    mock_db_session.add(foreign)
    mock_db_session.commit()

    ok, error = IdentityService(mock_db_session).apply_review_identity(
        policy=policy,
        confirm_customer_id=foreign.id,
        deny_customer_match=False,
        create_customer_name="",
        tenant_id=1,
    )

    assert ok is False
    assert error in {
        "Selected servicing customer was not found.",
        "Servicing customer must be a person/contact, not a business name.",
    }
    assert policy.customer_id is None


def test_apply_review_identity_rejects_when_policy_is_outside_the_caller_tenant(mock_db_session):
    policy = _saved_commercial_policy(mock_db_session, "REVIEW-TENANT-MISMATCH")
    person = Party(
        tenant_id=2,
        party_type="person",
        legal_name="Ari Galli",
        display_name="Ari Galli",
        status="active",
    )
    customer = Customer(full_name="Ari Galli", party=person)
    mock_db_session.add(customer)
    mock_db_session.commit()

    ok, error = IdentityService(mock_db_session).apply_review_identity(
        policy=policy,
        confirm_customer_id=customer.id,
        deny_customer_match=False,
        create_customer_name="",
        tenant_id=2,
    )

    assert ok is False
    assert error == "Selected servicing customer was not found."
    assert policy.customer_id is None


def test_apply_review_identity_gives_legacy_customer_a_person_party_in_policy_tenant(
    mock_db_session,
):
    policy = _saved_commercial_policy(mock_db_session, "REVIEW-LEGACY-1")
    legacy = Customer(full_name="Ari Galli")
    mock_db_session.add(legacy)
    mock_db_session.commit()
    assert legacy.party_id is None

    ok, error = IdentityService(mock_db_session).apply_review_identity(
        policy=policy,
        confirm_customer_id=legacy.id,
        deny_customer_match=False,
        create_customer_name="",
    )
    mock_db_session.commit()

    assert (ok, error) == (True, None)
    assert policy.customer_id == legacy.id
    party = mock_db_session.get(Party, legacy.party_id)
    assert party is not None
    assert (party.party_type, party.status, int(party.tenant_id)) == ("person", "active", 1)


def test_customer_link_bridge_stays_in_the_policy_tenant(mock_db_session):
    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-TENANT-2")
    policy.policy_master.tenant_id = 2  # the policy lives in tenant 2
    mock_db_session.flush()
    customer = Customer(full_name="Nia Okafor")
    mock_db_session.add(customer)
    mock_db_session.commit()

    resolution = IdentityService(mock_db_session).sync_after_customer_link(
        policy, {"policy": {}, "classification": {}}, customer=customer
    )
    mock_db_session.commit()

    assert resolution is not None
    party = mock_db_session.get(Party, resolution.party_id)
    account = mock_db_session.get(Account, resolution.account_id)
    role = (
        mock_db_session.query(AccountPartyRole)
        .filter_by(account_id=account.id, party_id=party.id)
        .one()
    )
    assert (int(party.tenant_id), int(account.tenant_id), int(role.tenant_id)) == (2, 2, 2)


def test_partial_bridge_creates_the_account_in_the_party_tenant(mock_db_session):
    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-PARTIAL-2")
    policy.policy_master.tenant_id = 2  # the policy lives in tenant 2
    mock_db_session.flush()
    party = Party(
        tenant_id=2,
        party_type="person",
        legal_name="Rae Lin",
        display_name="Rae Lin",
        status="active",
    )
    customer = Customer(full_name="Rae Lin", party=party)
    mock_db_session.add(customer)
    mock_db_session.commit()

    resolution = IdentityService(mock_db_session).sync_after_customer_link(
        policy, {"policy": {}, "classification": {}}, customer=customer
    )
    mock_db_session.commit()

    assert resolution is not None and resolution.party_id == party.id
    account = mock_db_session.get(Account, resolution.account_id)
    role = mock_db_session.query(AccountPartyRole).filter_by(account_id=account.id).one()
    assert (int(account.tenant_id), int(role.tenant_id)) == (2, 2)


def test_partial_bridge_refuses_a_party_from_another_tenant(mock_db_session):
    from core.application.errors import ApplicationValidationError

    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-CROSS-1")
    policy.policy_master.tenant_id = 2
    party = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Ivo Sand",
        display_name="Ivo Sand",
        status="active",
    )
    customer = Customer(full_name="Ivo Sand", party=party)
    mock_db_session.add(customer)
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError, match="another tenant"):
        IdentityService(mock_db_session).sync_after_customer_link(
            policy, {"policy": {}, "classification": {}}, customer=customer
        )
    assert mock_db_session.query(Account).filter_by(tenant_id=2).count() == 0


def test_partial_bridge_refuses_an_account_from_another_tenant(mock_db_session):
    from core.application.errors import ApplicationValidationError

    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-CROSS-2")
    policy.policy_master.tenant_id = 2
    account = Account(tenant_id=1, account_type="personal", display_name="Old", status="active")
    mock_db_session.add(account)
    mock_db_session.flush()
    customer = Customer(full_name="Old Account", account_id=account.id)
    mock_db_session.add(customer)
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError, match="another tenant"):
        IdentityService(mock_db_session).sync_after_customer_link(
            policy, {"policy": {}, "classification": {}}, customer=customer
        )
    assert mock_db_session.query(Party).filter_by(tenant_id=2).count() == 0


def test_commercial_contact_party_from_another_tenant_is_refused(mock_db_session):
    from core.application.errors import ApplicationValidationError

    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-CROSS-3")
    policy.policy_master.tenant_id = 2
    account = mock_db_session.get(Account, policy.account_id)
    account.tenant_id = 2
    for role in account.roles:
        role.tenant_id = 2
        role.party.tenant_id = 2
    party = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Uma Ro",
        display_name="Uma Ro",
        status="active",
    )
    customer = Customer(full_name="Uma Ro", party=party)
    mock_db_session.add(customer)
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError, match="another tenant"):
        IdentityService(mock_db_session).sync_commercial_named_insured(
            policy, {"policy": {}, "classification": {}}, customer=customer
        )
    assert (
        mock_db_session.query(AccountPartyRole).filter_by(role_code="servicing_contact").count()
        == 0
    )


def test_reused_bridge_role_pointing_at_another_tenant_is_refused(mock_db_session):
    from core.application.errors import ApplicationValidationError

    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-CROSS-4")
    policy.policy_master.tenant_id = 2
    party = Party(
        tenant_id=2,
        party_type="person",
        legal_name="Kai Mo",
        display_name="Kai Mo",
        status="active",
    )
    old_account = Account(tenant_id=1, account_type="personal", display_name="Kai", status="active")
    mock_db_session.add_all([party, old_account])
    mock_db_session.flush()
    mock_db_session.add(
        AccountPartyRole(
            tenant_id=1,
            account_id=old_account.id,
            party_id=party.id,
            role_code="named_insured",
            is_primary=True,
        )
    )
    customer = Customer(full_name="Kai Mo", party=party)
    mock_db_session.add(customer)
    mock_db_session.commit()

    with pytest.raises(ApplicationValidationError, match="another tenant"):
        IdentityService(mock_db_session).sync_after_customer_link(
            policy, {"policy": {}, "classification": {}}, customer=customer
        )
    mock_db_session.rollback()
    assert customer.account_id is None


def test_complete_bridge_from_another_tenant_is_refused(mock_db_session):
    from core.application.errors import ApplicationValidationError

    policy = _saved_commercial_policy(mock_db_session, "BRIDGE-CROSS-5")
    policy.policy_master.tenant_id = 2
    party = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Lea Vos",
        display_name="Lea Vos",
        status="active",
    )
    account = Account(tenant_id=1, account_type="personal", display_name="Lea", status="active")
    mock_db_session.add_all([party, account])
    mock_db_session.flush()
    customer = Customer(full_name="Lea Vos", party_id=party.id, account_id=account.id)
    mock_db_session.add(customer)
    mock_db_session.commit()
    previous_account = policy.account_id

    with pytest.raises(ApplicationValidationError, match="another tenant"):
        IdentityService(mock_db_session).sync_after_customer_link(
            policy, {"policy": {}, "classification": {}}, customer=customer
        )
    assert policy.account_id == previous_account
