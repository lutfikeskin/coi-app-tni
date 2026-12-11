"""Phase 1 Stage 2 regression tests: term authority, tenant-scoped duplicates, premium cents, delete cleanup."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError

import core.history_model  # noqa: F401
from core.application.policy_cancellations import PolicyCancellationService
from core.application.policy_lifecycle import (
    PolicyLifecycleService,
    parse_written_premium_cents,
)
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.database import (
    Account,
    AccountAssignmentDecision,
    AccountPartyRole,
    AdditionalInterest,
    Base,
    Coverage,
    Customer,
    Driver,
    Party,
    Policy,
    PolicyCancellationEvent,
    PolicyEndorsement,
    PolicyLink,
    PolicyMaster,
    PolicyRelationship,
    PolicyTerm,
    PolicyTransaction,
    Vehicle,
    get_session,
)
from core.duplicate_detection import DuplicateDetectionService


def _enable_sqlite_foreign_keys(engine) -> None:
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _fk_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    _enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    return engine, get_session(engine)


def _extraction_payload(
    *,
    policy_number: str,
    carrier_name: str = "Progressive",
    naic_number: str | None = "24260",
    insured_name: str = "Acme Freight LLC",
    policy_type: str = "commercial_auto",
    effective_date: str = "2026-01-01",
    expiration_date: str = "2027-01-01",
    premium: str | None = "$12,500.50",
    tenant_id: int | None = None,
    master_policy_number: str | None = None,
    certificate_number: str | None = None,
) -> dict:
    policy_block: dict = {
        "policy_number": policy_number,
        "carrier_name": carrier_name,
        "naic_number": naic_number,
        "insured_name": insured_name,
        "effective_date": effective_date,
        "expiration_date": expiration_date,
    }
    if premium is not None:
        policy_block["premium"] = premium
    if master_policy_number is not None:
        policy_block["master_policy_number"] = master_policy_number
    if certificate_number is not None:
        policy_block["certificate_number"] = certificate_number
    payload: dict = {
        "classification": {
            "policy_type": policy_type,
            "document_type": "policy_declaration",
        },
        "policy": policy_block,
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }
    if tenant_id is not None:
        payload["tenant_id"] = tenant_id
    return payload


def _create_commercial_account(
    session, *, tenant_id: int = 1, name: str = "Acme Freight LLC"
) -> Account:
    party = Party(
        tenant_id=tenant_id,
        party_type="organization",
        legal_name=name,
        display_name=name,
        status="active",
    )
    account = Account(
        tenant_id=tenant_id,
        account_type="commercial",
        display_name=name,
        status="active",
    )
    session.add_all([party, account])
    session.flush()
    session.add(
        AccountPartyRole(
            tenant_id=tenant_id,
            account_id=account.id,
            party_id=party.id,
            role_code="named_insured",
            is_primary=True,
        )
    )
    session.flush()
    return account


def test_canonical_update_syncs_master_and_term_fields(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    ok, msg = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="SYNC-001",
            carrier_name="Old Carrier",
            naic_number="11111",
            policy_type="commercial_auto",
            effective_date="2026-01-01",
            expiration_date="2027-01-01",
            premium="$4,200.25",
            master_policy_number="MSTR-OLD",
            certificate_number="CERT-OLD",
        )
    )
    assert ok is True, msg

    policy = mock_db_session.query(Policy).one()
    master = mock_db_session.get(PolicyMaster, policy.policy_master_id)
    term = mock_db_session.get(PolicyTerm, policy.policy_term_id)
    assert policy.policy_number_normalized == "SYNC001"
    assert policy.policy_status == "active"
    assert policy.status == "Active"
    assert master.carrier_name == "Old Carrier"
    assert master.naic_number == "11111"
    assert master.policy_number_raw == "SYNC-001"
    assert master.policy_number_normalized == "SYNC001"
    assert master.lob_code == "commercial_auto"
    assert master.status == "active"
    assert term.effective_date == date(2026, 1, 1)
    assert term.expiration_date == date(2027, 1, 1)
    assert term.written_premium_cents == 420_025
    assert term.master_policy_number == "MSTR-OLD"
    assert term.certificate_number == "CERT-OLD"
    assert term.term_status == "active"

    new_account = _create_commercial_account(mock_db_session, tenant_id=1, name="New Account LLC")

    ok_update, update_msg = persistence.update_policy(
        policy,
        {
            "carrier_name": "Updated Carrier",
            "naic_number": "99999",
            "policy_number": "SYNC-001-REV",
            "policy_type": "general_liability",
            "effective_date": date(2026, 2, 1),
            "expiration_date": date(2027, 2, 1),
            "premium": "$18,750.80",
            "account_id": new_account.id,
            "master_policy_number": "MSTR-NEW",
            "certificate_number": "CERT-NEW",
        },
        expected_version=policy.version,
    )
    assert ok_update is True, update_msg

    mock_db_session.expire_all()
    refreshed_policy = mock_db_session.get(Policy, policy.id)
    refreshed_master = mock_db_session.get(PolicyMaster, refreshed_policy.policy_master_id)
    refreshed_term = mock_db_session.get(PolicyTerm, refreshed_policy.policy_term_id)

    assert refreshed_policy.policy_number == "SYNC-001-REV"
    assert refreshed_policy.policy_number_normalized == "SYNC001REV"
    assert refreshed_policy.account_id == new_account.id
    assert refreshed_policy.policy_status == "active"
    assert refreshed_policy.status == "Active"

    assert refreshed_master.carrier_name == "Updated Carrier"
    assert refreshed_master.naic_number == "99999"
    assert refreshed_master.policy_number_raw == "SYNC-001-REV"
    assert refreshed_master.policy_number_normalized == "SYNC001REV"
    assert refreshed_master.lob_code == "general_liability"
    assert refreshed_master.account_id == new_account.id
    assert refreshed_master.status == "active"

    assert refreshed_term.effective_date == date(2026, 2, 1)
    assert refreshed_term.expiration_date == date(2027, 2, 1)
    assert refreshed_term.written_premium_cents == 1_875_080
    assert refreshed_term.master_policy_number == "MSTR-NEW"
    assert refreshed_term.certificate_number == "CERT-NEW"
    assert refreshed_term.term_status == "active"


def test_ensure_master_and_term_does_not_short_circuit_existing_links(mock_db_session):
    lifecycle = PolicyLifecycleService(mock_db_session)
    policy = Policy(
        tenant_id=1,
        policy_number="NO-SHORT-1",
        carrier_name="Carrier One",
        naic_number="10001",
        policy_type="commercial_auto",
        effective_date=date(2026, 1, 1),
        expiration_date=date(2027, 1, 1),
        premium="$1,000.00",
        status="Active",
        policy_status="active",
    )
    mock_db_session.add(policy)
    mock_db_session.flush()
    master_id, term_id = lifecycle.ensure_master_and_term(policy)

    # Mutate policy fields while policy_master_id and policy_term_id are already populated.
    policy.carrier_name = "Carrier Two"
    policy.naic_number = "20002"
    policy.policy_number = "NO-SHORT-2"
    policy.policy_type = "motor_truck_cargo"
    policy.effective_date = date(2026, 3, 1)
    policy.expiration_date = date(2027, 3, 1)
    policy.premium = "$9,999.99"
    policy.policy_status = "pending_cancel"
    policy.master_policy_number = "GRP-77"
    policy.certificate_number = "CERT-77"

    returned_master_id, returned_term_id = lifecycle.ensure_master_and_term(policy)
    assert (returned_master_id, returned_term_id) == (master_id, term_id)

    master = mock_db_session.get(PolicyMaster, master_id)
    term = mock_db_session.get(PolicyTerm, term_id)
    assert policy.policy_number_normalized == "NOSHORT2"
    assert policy.policy_status == "pending_cancel"
    assert policy.status == "Pending Cancel"
    assert master.carrier_name == "Carrier Two"
    assert master.naic_number == "20002"
    assert master.policy_number_raw == "NO-SHORT-2"
    assert master.policy_number_normalized == "NOSHORT2"
    assert master.lob_code == "motor_truck_cargo"
    assert master.status == "pending_cancel"
    assert term.effective_date == date(2026, 3, 1)
    assert term.expiration_date == date(2027, 3, 1)
    assert term.written_premium_cents == 999_999
    assert term.term_status == "pending_cancel"
    assert term.master_policy_number == "GRP-77"
    assert term.certificate_number == "CERT-77"


def test_cancel_and_reinstate_keep_status_mirror_and_master_term_in_sync(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    ok, _ = persistence.save_policy_from_extraction(_extraction_payload(policy_number="CAN-SYNC-1"))
    assert ok is True
    policy = mock_db_session.query(Policy).one()

    cancellations = PolicyCancellationService(mock_db_session)
    cancellations.cancel(
        policy_id=policy.id,
        tenant_id=1,
        reason_code="non_payment",
        effective_date=date(2026, 6, 1),
        comment="Non-payment cancellation",
        expected_version=policy.version,
        idempotency_key="cancel-sync-1",
    )
    mock_db_session.commit()
    mock_db_session.expire_all()

    policy = mock_db_session.get(Policy, policy.id)
    master = mock_db_session.get(PolicyMaster, policy.policy_master_id)
    term = mock_db_session.get(PolicyTerm, policy.policy_term_id)
    assert policy.policy_status == "canceled"
    assert policy.status == "Canceled"
    assert term.term_status == "canceled"
    assert master.status == "canceled"

    cancellations.reinstate(
        policy_id=policy.id,
        tenant_id=1,
        effective_date=date(2026, 6, 10),
        comment="Payment received",
        expected_version=policy.version,
        idempotency_key="reinstate-sync-1",
    )
    mock_db_session.commit()
    mock_db_session.expire_all()

    policy = mock_db_session.get(Policy, policy.id)
    master = mock_db_session.get(PolicyMaster, policy.policy_master_id)
    term = mock_db_session.get(PolicyTerm, policy.policy_term_id)
    assert policy.policy_status == "active"
    assert policy.status == "Active"
    assert term.term_status == "active"
    assert master.status == "active"


def test_same_policy_number_across_different_tenants_succeeds(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    ok_t1, msg_t1 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="SHARED-POL-100",
            carrier_name="Progressive",
            insured_name="Tenant One Freight LLC",
            tenant_id=1,
        )
    )
    assert ok_t1 is True, msg_t1

    ok_t2, msg_t2 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="SHARED-POL-100",
            carrier_name="Progressive",
            insured_name="Tenant Two Freight LLC",
            tenant_id=2,
        )
    )
    assert ok_t2 is True, msg_t2

    policies = mock_db_session.query(Policy).order_by(Policy.tenant_id.asc()).all()
    assert len(policies) == 2
    assert [p.tenant_id for p in policies] == [1, 2]
    assert [p.policy_number_normalized for p in policies] == ["SHAREDPOL100", "SHAREDPOL100"]
    assert policies[0].policy_master_id != policies[1].policy_master_id
    assert policies[0].policy_term_id != policies[1].policy_term_id

    masters = mock_db_session.query(PolicyMaster).order_by(PolicyMaster.tenant_id.asc()).all()
    terms = mock_db_session.query(PolicyTerm).order_by(PolicyTerm.tenant_id.asc()).all()
    assert [m.tenant_id for m in masters] == [1, 2]
    assert [t.tenant_id for t in terms] == [1, 2]


def test_same_policy_number_multi_term_renewal_shares_master_without_collision(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    ok_t1, msg_t1 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="RENEW-500",
            carrier_name="GEICO",
            insured_name="Renewal Logistics LLC",
            effective_date="2025-01-01",
            expiration_date="2026-01-01",
            premium="$10,000.00",
        )
    )
    assert ok_t1 is True, msg_t1

    ok_t2, msg_t2 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="RENEW-500",
            carrier_name="GEICO",
            insured_name="Renewal Logistics LLC",
            effective_date="2026-01-01",
            expiration_date="2027-01-01",
            premium="$11,250.50",
        )
    )
    assert ok_t2 is True, msg_t2

    policies = mock_db_session.query(Policy).order_by(Policy.effective_date.asc()).all()
    assert len(policies) == 2
    assert policies[0].policy_master_id == policies[1].policy_master_id
    assert policies[0].policy_term_id != policies[1].policy_term_id

    terms = (
        mock_db_session.query(PolicyTerm)
        .filter_by(policy_master_id=policies[0].policy_master_id)
        .order_by(PolicyTerm.term_sequence.asc())
        .all()
    )
    assert [t.term_sequence for t in terms] == [1, 2]
    assert [t.written_premium_cents for t in terms] == [1_000_000, 1_125_050]
    assert mock_db_session.query(PolicyMaster).count() == 1


def test_ntl_group_certificates_same_master_different_certificates_no_collision(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    ok_1, msg_1 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="NTL-MASTER-900",
            carrier_name="Great American",
            insured_name="Owner Operator One LLC",
            effective_date="2026-01-01",
            expiration_date="2027-01-01",
            premium="$1,200.00",
            master_policy_number="NTL-MASTER-900",
            certificate_number="CERT-001",
        )
    )
    assert ok_1 is True, msg_1

    ok_2, msg_2 = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="NTL-MASTER-900",
            carrier_name="Great American",
            insured_name="Owner Operator Two LLC",
            effective_date="2026-01-01",
            expiration_date="2027-01-01",
            premium="$1,350.00",
            master_policy_number="NTL-MASTER-900",
            certificate_number="CERT-002",
        )
    )
    assert ok_2 is True, msg_2

    policies = mock_db_session.query(Policy).order_by(Policy.certificate_number.asc()).all()
    assert len(policies) == 2
    assert [p.certificate_number for p in policies] == ["CERT-001", "CERT-002"]
    assert policies[0].policy_term_id != policies[1].policy_term_id

    # Re-extracting CERT-001 matches CERT-001 and updates it without touching CERT-002.
    dup = DuplicateDetectionService(mock_db_session).analyze_payload(
        _extraction_payload(
            policy_number="NTL-MASTER-900",
            carrier_name="Great American",
            insured_name="Owner Operator One LLC",
            effective_date="2026-01-01",
            expiration_date="2027-01-01",
            premium="$1,250.00",
            master_policy_number="NTL-MASTER-900",
            certificate_number="CERT-001",
        )
    )
    assert dup.status == "exact_policy_match"
    assert dup.existing_policy is not None
    assert dup.existing_policy.certificate_number == "CERT-001"


def test_duplicate_detection_uses_indexed_normalized_sql_and_enforces_tenant_isolation(
    mock_db_session,
):
    persistence = PolicyPersistenceService(mock_db_session)
    assert persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="IDX-123.45",
            carrier_name="Progressive",
            insured_name="Tenant One Carrier LLC",
            tenant_id=1,
        )
    )[0]
    assert persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="OTHER-999",
            carrier_name="GEICO",
            insured_name="Unrelated Hauling Inc",
            tenant_id=1,
        )
    )[0]

    executed_sql: list[str] = []

    def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        executed_sql.append(statement)

    engine = mock_db_session.get_bind()
    event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        dup_svc = DuplicateDetectionService(mock_db_session)

        # Punctuation variant in Tenant 1 hits indexed policy_number_normalized directly in SQL.
        found = dup_svc.find_policy_by_normalized_number(" idx 123-45 ", tenant_id=1)
        assert found is not None
        assert found.policy_number == "IDX-123.45"
        assert len(executed_sql) == 1
        assert "policy_number_normalized" in executed_sql[0]
        assert "tenant_id" in executed_sql[0]

        # Tenant 2 must NOT match Tenant 1's policy (number OR related insured).
        executed_sql.clear()
        tenant2_result = dup_svc.analyze_payload(
            {
                "policy": {
                    "policy_number": "IDX-123.45",
                    "carrier_name": "Progressive",
                    "insured_name": "Tenant One Carrier LLC",
                }
            },
            tenant_id=2,
        )
        assert tenant2_result.status == "no_match"
        assert tenant2_result.existing_policy is None
        assert any("policy_number_normalized" in sql and "tenant_id" in sql for sql in executed_sql)
        # Ensure we never issued an unscoped full-table scan without tenant_id.
        assert all("tenant_id" in sql for sql in executed_sql)
    finally:
        event.remove(engine, "before_cursor_execute", _capture_sql)


def test_written_premium_cents_large_commercial_precision_and_dashboard_metrics(mock_db_session):
    assert parse_written_premium_cents("$25,000,000.50") == 2_500_000_050
    assert parse_written_premium_cents("25000000.50") == 2_500_000_050
    assert parse_written_premium_cents(Decimal("25000000.50")) == 2_500_000_050
    assert parse_written_premium_cents("1250.75|USD") == 125_075
    assert parse_written_premium_cents("USD 500.05") == 50_005
    assert parse_written_premium_cents("") is None
    assert parse_written_premium_cents("   ") is None
    assert parse_written_premium_cents("TBD") is None
    assert parse_written_premium_cents("N/A") is None
    assert parse_written_premium_cents(None) is None

    persistence = PolicyPersistenceService(mock_db_session)
    ok_big, msg_big = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="BIG-COMM-1",
            insured_name="Mega Fleet Corp",
            premium="$25,000,000.50",
        )
    )
    assert ok_big is True, msg_big

    ok_blank, msg_blank = persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="BLANK-PREM-1",
            insured_name="No Premium Yet LLC",
            premium="TBD",
        )
    )
    assert ok_blank is True, msg_blank

    # Legacy policy row without a PolicyTerm (tests safe fallback to Policy.premium string).
    legacy_policy = Policy(
        tenant_id=1,
        policy_number="LEGACY-PREM-1",
        policy_number_normalized="LEGACYPREM1",
        carrier_name="Legacy Carrier",
        insured_name="Legacy Hauling LLC",
        premium="$1,250.25",
        status="Active",
        policy_status="active",
    )
    mock_db_session.add(legacy_policy)
    mock_db_session.commit()

    big_policy = mock_db_session.query(Policy).filter_by(policy_number="BIG-COMM-1").one()
    big_term = mock_db_session.get(PolicyTerm, big_policy.policy_term_id)
    assert big_term.written_premium_cents == 2_500_000_050
    assert big_term.written_premium_cents > 2_147_483_647  # Exceeds 32-bit signed int max.

    blank_policy = mock_db_session.query(Policy).filter_by(policy_number="BLANK-PREM-1").one()
    blank_term = mock_db_session.get(PolicyTerm, blank_policy.policy_term_id)
    assert blank_term.written_premium_cents is None

    # Mutate Policy.premium string on big_policy to prove dashboard prefers written_premium_cents.
    big_policy.premium = "$1.00"
    mock_db_session.commit()

    total_policies, total_vehicles, total_premium, active_policies, _ = PolicyQueryService(
        mock_db_session
    ).get_dashboard_metrics()
    assert total_policies == 3
    assert total_vehicles == 0
    assert active_policies == 3
    assert total_premium == 25_001_250.75


def test_delete_policy_cleans_up_assignment_decisions_and_preserves_cancellation_restrict():
    engine, session = _fk_session()
    try:
        persistence = PolicyPersistenceService(session)
        ok, msg = persistence.save_policy_from_extraction(
            _extraction_payload(policy_number="DEL-ASSIGN-1")
        )
        assert ok is True, msg
        policy = session.query(Policy).filter_by(policy_number="DEL-ASSIGN-1").one()

        account = _create_commercial_account(session, tenant_id=1, name="Delete Test Co")
        customer = Customer(tenant_id=1, full_name="Jane Contact")
        session.add(customer)
        session.flush()

        # Create a chained pair of AccountAssignmentDecision rows (with supersedes_id).
        first_decision = AccountAssignmentDecision(
            tenant_id=1,
            policy_id=policy.id,
            account_id=account.id,
            customer_id=customer.id,
            action="explicit_assignment",
            evidence_categories=["operator_selected_ids"],
            idempotency_key="del-assign-1",
            request_fingerprint="a" * 64,
        )
        session.add(first_decision)
        session.flush()
        second_decision = AccountAssignmentDecision(
            tenant_id=1,
            policy_id=policy.id,
            account_id=account.id,
            customer_id=customer.id,
            action="explicit_assignment",
            evidence_categories=["operator_selected_ids"],
            idempotency_key="del-assign-2",
            request_fingerprint="b" * 64,
            supersedes_id=first_decision.id,
        )
        session.add(second_decision)
        session.commit()

        result = persistence.delete_policy(policy, expected_version=policy.version)
        assert result["deleted_policy_number"] == "DEL-ASSIGN-1"
        assert session.query(Policy).filter_by(policy_number="DEL-ASSIGN-1").count() == 0
        assert session.query(AccountAssignmentDecision).count() == 0

        # Now verify PolicyCancellationEvent's RESTRICT guard is preserved.
        ok2, msg2 = persistence.save_policy_from_extraction(
            _extraction_payload(policy_number="DEL-CANCEL-RESTRICT")
        )
        assert ok2 is True, msg2
        protected_policy = (
            session.query(Policy).filter_by(policy_number="DEL-CANCEL-RESTRICT").one()
        )
        PolicyCancellationService(session).cancel(
            policy_id=protected_policy.id,
            tenant_id=1,
            reason_code="insured_request",
            effective_date=date(2026, 7, 1),
            comment="Insured requested cancellation",
            expected_version=protected_policy.version,
            idempotency_key="del-cancel-restrict-1",
        )
        session.commit()

        with pytest.raises(IntegrityError):
            persistence.delete_policy(protected_policy, expected_version=protected_policy.version)

        # After rollback, both the policy and its cancellation event remain intact.
        assert session.query(Policy).filter_by(policy_number="DEL-CANCEL-RESTRICT").count() == 1
        assert session.query(PolicyCancellationEvent).count() == 1
    finally:
        session.close()
        engine.dispose()


def test_canonical_writer_direct_write_syncs_master_and_term(mock_db_session):
    from core.application.canonical_policy_writer import (
        CHANGE_KIND_ISSUANCE,
        CanonicalPolicyWriter,
        CanonicalProjectionResult,
    )
    from core.canonical_policy import (
        SOURCE_KIND_IMPORT,
        SourceProvenance,
        draft_from_normalized_payload,
    )

    master = PolicyMaster(
        tenant_id=5,
        carrier_name="Stale Carrier",
        naic_number="00000",
        policy_number_raw="RAW-1",
        policy_number_normalized="RAW1",
        lob_code="unknown",
        status="active",
    )
    mock_db_session.add(master)
    mock_db_session.flush()
    term = PolicyTerm(
        tenant_id=5,
        policy_master_id=master.id,
        term_sequence=1,
        effective_date=date(2025, 1, 1),
        expiration_date=date(2026, 1, 1),
        term_status="active",
        written_premium_cents=100,
        currency="USD",
    )
    mock_db_session.add(term)
    mock_db_session.flush()

    draft = draft_from_normalized_payload(
        {
            "policy": {
                "policy_number": "DIRECT-500",
                "carrier_name": "Fresh Carrier",
                "naic_number": "55555",
                "insured_name": "Tenant Five Freight LLC",
                "effective_date": "2026-04-01",
                "expiration_date": "2027-04-01",
                "premium": "$3,456.78",
                "premium_amount": "3456.78",
                "premium_currency": "USD",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        },
        source=SourceProvenance(source_kind=SOURCE_KIND_IMPORT, source_system="carrier_api"),
        tenant_id=5,
    )

    def _minimal_persist(projection):
        p = projection["policy"]
        policy = Policy(
            tenant_id=5,
            policy_master_id=master.id,
            policy_term_id=term.id,
            policy_number="DIRECT-500",
            carrier_name=p["carrier_name"],
            naic_number=p["naic_number"],
            insured_name=p["insured_name"],
            effective_date=date.fromisoformat(p["effective_date"]),
            expiration_date=date.fromisoformat(p["expiration_date"]),
            premium=p["premium"],
            premium_amount=p["premium_amount"],
            premium_currency=p["premium_currency"],
            policy_type="commercial_auto",
            master_policy_number="DIR-MSTR",
            certificate_number="DIR-CERT",
            status="Active",
            policy_status="active",
        )
        mock_db_session.add(policy)
        mock_db_session.flush()
        return CanonicalProjectionResult(success=True, message="ok", policy=policy)

    result = CanonicalPolicyWriter(mock_db_session).write(
        draft,
        _minimal_persist,
        policy_term_id=term.id,
        change_kind=CHANGE_KIND_ISSUANCE,
    )
    assert result.success is True
    mock_db_session.flush()

    assert result.policy.policy_number_normalized == "DIRECT500"
    assert master.carrier_name == "Fresh Carrier"
    assert master.naic_number == "55555"
    assert master.policy_number_raw == "DIRECT-500"
    assert master.policy_number_normalized == "DIRECT500"
    assert master.lob_code == "commercial_auto"
    assert term.effective_date == date(2026, 4, 1)
    assert term.expiration_date == date(2027, 4, 1)
    assert term.written_premium_cents == 345_678
    assert term.master_policy_number == "DIR-MSTR"
    assert term.certificate_number == "DIR-CERT"


def test_save_with_relationship_canceled_replaced_unifies_status_and_syncs_term(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    assert persistence.save_policy_from_extraction(_extraction_payload(policy_number="REPL-OLD-1"))[
        0
    ]
    old_policy = mock_db_session.query(Policy).filter_by(policy_number="REPL-OLD-1").one()

    ok, msg = persistence.save_with_relationship(
        _extraction_payload(policy_number="REPL-NEW-2"),
        old_policy.id,
        "canceled_replaced",
    )
    assert ok is True, msg

    mock_db_session.expire_all()
    refreshed_old = mock_db_session.get(Policy, old_policy.id)
    old_master = mock_db_session.get(PolicyMaster, refreshed_old.policy_master_id)
    old_term = mock_db_session.get(PolicyTerm, refreshed_old.policy_term_id)
    assert refreshed_old.policy_status == "replaced"
    assert refreshed_old.status == "Replaced"
    assert old_term.term_status == "rescinded"
    assert old_master.status == "replaced"


def test_find_possible_related_policy_punctuation_and_tenant_scoping(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    assert persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="REL-T1-1",
            carrier_name="Progressive Commercial",
            insured_name="Alpha-Trucking, LLC",
            tenant_id=1,
        )
    )[0]

    dup_svc = DuplicateDetectionService(mock_db_session)
    related_t1 = dup_svc.find_possible_related_policy(
        {"insured_name": "ALPHA TRUCKING LLC", "carrier_name": "progressive commercial"},
        tenant_id=1,
    )
    assert related_t1 is not None
    assert related_t1.policy_number == "REL-T1-1"

    related_t2 = dup_svc.find_possible_related_policy(
        {"insured_name": "ALPHA TRUCKING LLC", "carrier_name": "progressive commercial"},
        tenant_id=2,
    )
    assert related_t2 is None


def test_non_default_tenant_propagates_to_children_endorsements_and_relationships(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)

    # Seed Tenant 1 with the SAME policy number to prove endorsement lookup is tenant-isolated.
    assert persistence.save_policy_from_extraction(
        _extraction_payload(
            policy_number="TENANT-PROP-100",
            insured_name="Tenant One Hauling LLC",
            tenant_id=1,
        )
    )[0]

    t2_payload = _extraction_payload(
        policy_number="TENANT-PROP-100",
        insured_name="Tenant Two Hauling LLC",
        tenant_id=2,
    )
    t2_payload["vehicles"] = [
        {"year": 2022, "make": "Freightliner", "model": "Cascadia", "vin": "1FUJGLDR5CSBM1234"}
    ]
    t2_payload["drivers"] = [{"full_name": "Alex Driver", "license_number": "DL-900"}]
    t2_payload["coverages"] = [
        {
            "coverage_code": "AUTO_LIABILITY",
            "family": "liability",
            "type": "Auto Liability",
            "combined_single_limit": 1_000_000,
        },
        {
            "coverage_code": "COLLISION",
            "family": "physical_damage",
            "type": "Collision",
            "deductible": 1000,
            "vehicle_vin": "1FUJGLDR5CSBM1234",
        },
    ]
    t2_payload["additional_interests"] = [
        {
            "name": "Broker Holder LLC",
            "address": "100 Main St",
            "interest_type": "Certificate Holder",
        }
    ]

    ok, msg = persistence.save_policy_from_extraction(t2_payload)
    assert ok is True, msg

    mock_db_session.expire_all()
    t2_policy = (
        mock_db_session.query(Policy).filter_by(tenant_id=2, policy_number="TENANT-PROP-100").one()
    )
    vehicles = mock_db_session.query(Vehicle).filter_by(policy_id=t2_policy.id).all()
    drivers = mock_db_session.query(Driver).filter_by(policy_id=t2_policy.id).all()
    coverages = mock_db_session.query(Coverage).filter_by(policy_id=t2_policy.id).all()
    interests = mock_db_session.query(AdditionalInterest).filter_by(policy_id=t2_policy.id).all()

    assert len(vehicles) == 1
    assert len(drivers) == 1
    assert len(coverages) == 2
    assert len(interests) == 1
    assert all(v.tenant_id == 2 for v in vehicles)
    assert all(d.tenant_id == 2 for d in drivers)
    assert all(c.tenant_id == 2 for c in coverages)
    assert all(a.tenant_id == 2 for a in interests)

    # Save an endorsement for Tenant 2: must bind to Tenant 2's policy (not Tenant 1's)
    # and persist tenant_id == 2 on both PolicyEndorsement and PolicyTransaction.
    ok_end, end_msg = persistence.save_endorsement_from_extraction(
        {
            "tenant_id": 2,
            "endorsement": {
                "parent_policy_number": "TENANT-PROP-100",
                "endorsement_type": "Vehicle Addition",
                "endorsement_form_number": "CA-99",
                "effective_date": "2026-06-01",
                "changes_summary": "Added tractor",
                "file_hash": "end-hash-t2",
            },
        }
    )
    assert ok_end is True, end_msg
    endorsement = mock_db_session.query(PolicyEndorsement).one()
    assert endorsement.parent_policy_id == t2_policy.id
    assert endorsement.tenant_id == 2
    end_txns = (
        mock_db_session.query(PolicyTransaction)
        .filter_by(policy_term_id=t2_policy.policy_term_id)
        .all()
    )
    assert len(end_txns) == 1
    assert end_txns[0].tenant_id == 2

    # Save a related replacement policy for Tenant 2 and verify PolicyRelationship + PolicyLink tenant_id == 2.
    ok_rel, rel_msg = persistence.save_with_relationship(
        _extraction_payload(
            policy_number="TENANT-PROP-200",
            insured_name="Tenant Two Hauling LLC",
            tenant_id=2,
        ),
        t2_policy.id,
        "canceled_replaced",
    )
    assert ok_rel is True, rel_msg
    rel = mock_db_session.query(PolicyRelationship).one()
    assert rel.tenant_id == 2
    assert rel.related_policy_id == t2_policy.id
    link = mock_db_session.query(PolicyLink).one()
    assert link.tenant_id == 2
