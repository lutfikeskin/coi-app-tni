from datetime import datetime

import pytest

import core.history_model  # noqa: F401
from core.application.identity_service import IdentityService, ReviewIdentityDecision
from core.application.policy_persistence import PolicyPersistenceService
from core.database import AccountAssignmentDecision, AccountPartyRole, Customer, Party, Policy
from tests.policy_app import PolicyService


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

    history_before = (
        mock_db_session.query(Policy).filter_by(policy_number="ASSIGN-EXACT-1").one().history
    )
    ok, message = service.save_policy_from_extraction(
        _commercial_payload("ASSIGN-EXACT-1"),
        review_identity=ReviewIdentityDecision(confirm_customer_id=customer.id),
    )

    assert ok is True
    assert "customer assignment" in message.lower()
    policy = mock_db_session.query(Policy).filter_by(policy_number="ASSIGN-EXACT-1").one()
    assert policy.customer_id == customer.id
    assert policy.history == history_before


def test_explicit_queue_assignment_uses_ids_and_records_decision(mock_db_session):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("QUEUE-ASSIGN-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="QUEUE-ASSIGN-1").one()
    person = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Ari Galli",
        display_name="Ari Galli",
        status="active",
    )
    customer = Customer(full_name="Ari Galli", party=person)
    mock_db_session.add(customer)
    mock_db_session.commit()

    decision = PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=customer.id,
        account_id=None,
        expected_version=policy.version,
        idempotency_key="queue-assignment-1",
        tenant_id=1,
    )
    mock_db_session.commit()

    assert decision.customer_id == customer.id
    assert decision.account_id == policy.account_id
    assert mock_db_session.get(Policy, policy.id).customer_id == customer.id
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(
            account_id=policy.account_id,
            party_id=customer.party_id,
            role_code="servicing_contact",
            ended_at=None,
        )
        .count()
        == 1
    )

    # Replay checks idempotency before stale policy version validation.
    replay = PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=customer.id,
        account_id=policy.account_id,
        expected_version=policy.version - 1,
        idempotency_key="queue-assignment-1",
        tenant_id=1,
    )
    assert replay.id == decision.id

    with pytest.raises(ValueError, match="Idempotency key"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="queue-assignment-1",
            tenant_id=1,
        )
    with pytest.raises(Exception, match="changed after"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=customer.id,
            account_id=policy.account_id,
            expected_version=policy.version - 1,
            idempotency_key="queue-assignment-different-key",
            tenant_id=1,
        )


def test_assignment_failure_rolls_back_decision_role_and_policy(mock_db_session, monkeypatch):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("ROLLBACK-ASSIGN-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="ROLLBACK-ASSIGN-1").one()
    original_version = policy.version
    person = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Ari Galli",
        display_name="Ari Galli",
        status="active",
    )
    customer = Customer(full_name="Ari Galli", party=person)
    mock_db_session.add(customer)
    mock_db_session.commit()

    identity = IdentityService(mock_db_session)
    monkeypatch.setattr(
        identity,
        "_record_policy_event",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("injected audit failure")),
    )
    with pytest.raises(RuntimeError, match="injected audit failure"):
        identity.resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=customer.id,
            account_id=policy.account_id,
            expected_version=original_version,
            idempotency_key="rollback-assignment-1",
            tenant_id=1,
        )
    mock_db_session.rollback()
    mock_db_session.expire_all()

    restored = mock_db_session.get(Policy, policy.id)
    assert restored.customer_id is None
    assert restored.version == original_version
    assert (
        mock_db_session.query(AccountAssignmentDecision).filter_by(policy_id=policy.id).count() == 0
    )
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(
            account_id=policy.account_id,
            party_id=customer.party_id,
            role_code="servicing_contact",
            ended_at=None,
        )
        .count()
        == 0
    )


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
    assert (
        mock_db_session.query(Party)
        .filter_by(party_type="organization", legal_name="Ayaz LLC")
        .count()
        == 2
    )


def test_missing_named_insured_role_repairs_within_existing_policy_account(mock_db_session):
    service = PolicyService(mock_db_session)
    ok, _ = service.save_policy_from_extraction(_commercial_payload("REPAIR-ACCOUNT-1"))
    assert ok is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="REPAIR-ACCOUNT-1").one()
    original_account_id = policy.account_id
    role = (
        mock_db_session.query(AccountPartyRole)
        .filter_by(account_id=original_account_id, role_code="named_insured", ended_at=None)
        .one()
    )
    role.ended_at = datetime.utcnow()
    mock_db_session.commit()

    result = IdentityService(mock_db_session).sync_commercial_named_insured(
        policy, _commercial_payload("REPAIR-ACCOUNT-1"), customer=None
    )
    mock_db_session.commit()

    assert result.account_id == original_account_id
    assert policy.account_id == original_account_id
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(account_id=original_account_id, role_code="named_insured", ended_at=None)
        .count()
        == 1
    )


def test_assignment_rejects_untrusted_or_mismatched_tenant(mock_db_session):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("TENANT-ASSIGN-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="TENANT-ASSIGN-1").one()

    with pytest.raises(ValueError, match="trusted tenant"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="tenant-none",
            tenant_id=None,
        )
    with pytest.raises(ValueError, match="outside the active tenant"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="tenant-wrong",
            tenant_id=2,
        )


def test_assignment_idempotency_race_returns_matching_decision(mock_db_session, monkeypatch):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("RACE-ASSIGN-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="RACE-ASSIGN-1").one()
    person = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Ari Galli",
        display_name="Ari Galli",
        status="active",
    )
    customer = Customer(full_name="Ari Galli", party=person)
    mock_db_session.add(customer)
    mock_db_session.commit()

    persistence = PolicyPersistenceService(mock_db_session)
    first = persistence.resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=customer.id,
        account_id=policy.account_id,
        expected_version=policy.version,
        idempotency_key="race-assignment-1",
        tenant_id=1,
    )
    mock_db_session.commit()
    policy = mock_db_session.get(Policy, policy.id)

    real_query = mock_db_session.query
    state = {"skipped": False}

    class _MissThenReal:
        def __init__(self, query):
            self._query = query

        def filter_by(self, **kwargs):
            filtered = self._query.filter_by(**kwargs)
            if not state["skipped"] and kwargs.get("idempotency_key") == "race-assignment-1":
                state["skipped"] = True

                class _Empty:
                    def one_or_none(self_inner):
                        return None

                return _Empty()
            return filtered

    def selective_query(model):
        query = real_query(model)
        if model is AccountAssignmentDecision:
            return _MissThenReal(query)
        return query

    monkeypatch.setattr(mock_db_session, "query", selective_query)
    replay = PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=customer.id,
        account_id=policy.account_id,
        expected_version=policy.version,
        idempotency_key="race-assignment-1",
        tenant_id=1,
    )
    assert replay.id == first.id


def test_assignment_creates_person_and_separate_account(mock_db_session):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("CREATE-ASSIGN-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="CREATE-ASSIGN-1").one()
    original_account_id = policy.account_id

    decision = PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=None,
        account_id=None,
        expected_version=policy.version,
        idempotency_key="create-person-account-1",
        tenant_id=1,
        create_first_name="Ari",
        create_last_name="Galli",
        create_separate_account=True,
    )
    mock_db_session.commit()

    policy = mock_db_session.get(Policy, policy.id)
    customer = mock_db_session.get(Customer, decision.customer_id)
    assert customer is not None
    assert customer.full_name == "Ari Galli"
    assert customer.party is not None
    assert customer.party.party_type == "person"
    assert policy.customer_id == customer.id
    assert policy.account_id != original_account_id
    assert decision.account_id == policy.account_id
    assert decision.action == "create_person_and_separate_account"
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(
            account_id=policy.account_id,
            role_code="named_insured",
            ended_at=None,
        )
        .count()
        == 1
    )
    assert (
        mock_db_session.query(AccountPartyRole)
        .filter_by(
            account_id=policy.account_id,
            party_id=customer.party_id,
            role_code="servicing_contact",
            ended_at=None,
        )
        .count()
        == 1
    )

    with pytest.raises(ValueError, match="first and last"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="create-person-incomplete",
            tenant_id=1,
            create_first_name="Ari",
            create_last_name="",
        )
    with pytest.raises(ValueError, match="person/contact"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="create-person-org",
            tenant_id=1,
            create_first_name="Ayaz",
            create_last_name="LLC",
        )


def test_resolve_customer_assignment_requires_first_and_last_name(mock_db_session):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("ASSIGN-NAME-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="ASSIGN-NAME-1").one()

    with pytest.raises(ValueError, match="first and last"):
        PolicyPersistenceService(mock_db_session).resolve_customer_assignment(
            policy_id=policy.id,
            customer_id=None,
            account_id=policy.account_id,
            expected_version=policy.version,
            idempotency_key="assign-name-incomplete",
            tenant_id=1,
            create_first_name="Ari",
            create_last_name="",
        )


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

    assert (
        mock_db_session.query(Party).filter_by(party_type="person", legal_name="John Smith").count()
        == 2
    )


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


def test_extra_evidence_is_recorded_without_changing_the_idempotency_fingerprint(
    mock_db_session,
):
    service = PolicyService(mock_db_session)
    assert service.save_policy_from_extraction(_commercial_payload("EVIDENCE-1"))[0] is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="EVIDENCE-1").one()
    identity = IdentityService(mock_db_session)

    decision = identity.resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=None,
        account_id=None,
        expected_version=policy.version,
        idempotency_key="bitrix-contact:1:7001",
        tenant_id=1,
        create_first_name="Dana",
        create_last_name="Reyes",
        evidence_categories=["bitrix_deal_contact"],
    )
    mock_db_session.commit()
    assert decision.evidence_categories == ["operator_created_person", "bitrix_deal_contact"]

    # A replay without the extra evidence is the same request.
    replay = identity.resolve_customer_assignment(
        policy_id=policy.id,
        customer_id=None,
        account_id=None,
        expected_version=policy.version,
        idempotency_key="bitrix-contact:1:7001",
        tenant_id=1,
        create_first_name="Dana",
        create_last_name="Reyes",
    )
    assert replay.id == decision.id
    assert mock_db_session.query(Customer).filter_by(full_name="Dana Reyes").count() == 1


def test_ensure_customer_for_party_reuses_or_creates_the_bridge(mock_db_session):
    identity = IdentityService(mock_db_session)
    person = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Dana Reyes",
        display_name="Dana Reyes",
        status="active",
    )
    company = Party(
        tenant_id=1,
        party_type="organization",
        legal_name="Acme LLC",
        display_name="Acme LLC",
        status="active",
    )
    foreign = Party(
        tenant_id=2, party_type="person", legal_name="Other", display_name="Other", status="active"
    )
    mock_db_session.add_all([person, company, foreign])
    mock_db_session.flush()

    created = identity.ensure_customer_for_party(tenant_id=1, party_id=person.id)
    again = identity.ensure_customer_for_party(tenant_id=1, party_id=person.id)

    assert again.id == created.id
    assert (created.full_name, created.party_id) == ("Dana Reyes", person.id)
    for party in (company, foreign):
        with pytest.raises(ValueError, match="active person"):
            identity.ensure_customer_for_party(tenant_id=1, party_id=party.id)
