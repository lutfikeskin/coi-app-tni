"""Tests for legacy backfill scripts (coverage, vehicles, NAIC)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

from core.database import (
    Account,
    AccountPartyRole,
    Customer,
    Party,
    Policy,
    PolicyEndorsement,
    PolicyMaster,
    PolicyTransaction,
    Vehicle,
    get_session,
    init_db,
)
from core.premium_metadata import PREMIUM_SOURCE_EXTRACTION, PREMIUM_SOURCE_LEGACY
from scripts.backfill_party_account_from_customers import (
    backfill_party_accounts,
    diagnose_party_accounts,
)
from scripts.backfill_policy_master_term import backfill_policy_master_term
from scripts.backfill_policy_naic import backfill_policy_naic
from scripts.backfill_policy_transactions import backfill_policy_transactions
from scripts.backfill_premium_source import backfill_policy_premium_source
from scripts.migrate_policy_limits_to_coverages import LEGACY_FLAT_COLUMNS, migrate_policy
from scripts.normalize_vehicle_records import normalize_vehicle


def _add_legacy_limit_columns(session) -> None:
    existing = {
        row[1]
        for row in session.execute(text("PRAGMA table_info(policies)")).fetchall()
    }
    for column in LEGACY_FLAT_COLUMNS:
        if column not in existing:
            session.execute(text(f"ALTER TABLE policies ADD COLUMN {column} VARCHAR"))
    session.commit()


def test_migrate_policy_creates_coverage_from_legacy_flat_limit(mock_db_session):
    _add_legacy_limit_columns(mock_db_session)

    policy = Policy(
        policy_number="LEGACY-1",
        insured_name="Legacy Insured",
        carrier_name="Carrier",
        policy_type="commercial_auto",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    mock_db_session.execute(
        text("UPDATE policies SET liability_limit = :val WHERE id = :pid"),
        {"val": "$1,000,000", "pid": policy.id},
    )
    mock_db_session.commit()
    mock_db_session.refresh(policy)

    result = migrate_policy(mock_db_session, policy, apply=True)
    mock_db_session.commit()

    assert result["action"] == "migrated"
    assert result["added"] >= 1
    assert policy.coverages
    assert any(c.combined_single_limit == 1_000_000 for c in policy.coverages)


def test_normalize_vehicle_persists_vin_changes(mock_db_session, monkeypatch):
    vehicle = Vehicle(
        policy_id=None,
        vin="vin123",
        make="FREIGHTLINER",
        model="CASCADIA",
        vehicle_type="Truck",
    )
    mock_db_session.add(vehicle)
    mock_db_session.commit()

    def fake_normalize(record, *, skip_nhtsa=False):
        updated = dict(record)
        updated["vin"] = record.get("vin")
        updated["vehicle_type"] = "Tractor"
        return updated

    monkeypatch.setattr(
        "scripts.normalize_vehicle_records.normalize_vehicle_record",
        fake_normalize,
    )

    result = normalize_vehicle(vehicle, apply=True, skip_nhtsa=True)
    mock_db_session.commit()

    assert result["changed"] is True
    assert vehicle.vin == "vin123"
    assert vehicle.vehicle_type == "Tractor"


def test_backfill_policy_naic_resolves_progressive_carrier(mock_db_session):
    policy = Policy(
        policy_number="NAIC-1",
        insured_name="Insured",
        carrier_name="Progressive",
        underwriter_name=None,
        naic_number=None,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    result = backfill_policy_naic(policy, apply=True)
    mock_db_session.commit()

    assert result["action"] == "resolved"
    assert policy.naic_number == "24260"


def test_backfill_policy_naic_replaces_invalid_naic(mock_db_session):
    policy = Policy(
        policy_number="NAIC-2",
        insured_name="Insured",
        carrier_name="GEICO",
        underwriter_name="GEICO INDEMNITY COMPANY",
        naic_number="BAD",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    result = backfill_policy_naic(policy, apply=True)
    mock_db_session.commit()

    assert result["action"] == "resolved"
    assert policy.naic_number == "22055"


def test_backfill_policy_naic_dry_run_does_not_persist(mock_db_session):
    policy = Policy(
        policy_number="NAIC-3",
        insured_name="Insured",
        carrier_name="Progressive",
        naic_number=None,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    result = backfill_policy_naic(policy, apply=False)

    assert result["action"] == "resolved"
    assert policy.naic_number is None


def test_migrate_policy_script_runs_on_temp_db(tmp_path):
    db_path = tmp_path / "backfill_test.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    try:
        _add_legacy_limit_columns(session)
        policy = Policy(
            policy_number="TMP-1",
            insured_name="Tmp",
            carrier_name="Carrier",
            policy_type="commercial_auto",
        )
        session.add(policy)
        session.commit()
        session.execute(
            text("UPDATE policies SET liability_limit = :val WHERE id = :pid"),
            {"val": "1000000", "pid": policy.id},
        )
        session.commit()
        session.refresh(policy)

        row = migrate_policy(session, policy, apply=True)
        session.commit()
        assert row["action"] == "migrated"
    finally:
        session.close()


def test_party_account_diagnostic_is_deterministic_id_only_and_read_only(mock_db_session):
    person_1 = Party(
        tenant_id=1,
        party_type="person",
        legal_name="Same Person",
        display_name="Same Person",
        status="active",
    )
    person_2 = Party(
        tenant_id=1,
        party_type="person",
        legal_name=" same   person ",
        display_name="Same Person",
        status="active",
    )
    organization = Party(
        tenant_id=2,
        party_type="organization",
        legal_name="Example Organization",
        display_name="Example Organization",
        status="active",
    )
    account_1 = Account(
        tenant_id=1,
        account_type="commercial",
        display_name="Duplicate Account",
        status="active",
    )
    account_2 = Account(
        tenant_id=1,
        account_type="commercial",
        display_name=" duplicate account ",
        status="active",
    )
    missing_party_customer = Customer(full_name="Missing Party")
    organization_customer = Customer(full_name="Organization Contact", party=organization)
    mock_db_session.add_all(
        [
            person_1,
            person_2,
            organization,
            account_1,
            account_2,
            missing_party_customer,
            organization_customer,
        ]
    )
    mock_db_session.commit()

    mismatched_master = PolicyMaster(
        tenant_id=1,
        account_id=account_2.id,
        carrier_name="Carrier",
        policy_number_raw="DIAGNOSTIC-1",
        policy_number_normalized="DIAGNOSTIC1",
        lob_code="commercial_auto",
    )
    policy = Policy(
        customer_id=None,
        account_id=account_1.id,
        policy_master=mismatched_master,
        policy_number="DIAGNOSTIC-1",
        insured_name="Source Value Must Not Be Reported",
        policy_type="personal_auto",
        account_type="commercial",
    )
    cross_tenant_role = AccountPartyRole(
        tenant_id=1,
        account=account_1,
        party=organization,
        role_code="servicing_contact",
    )
    mock_db_session.add_all([policy, cross_tenant_role])
    mock_db_session.commit()

    before = {
        "customers": mock_db_session.query(Customer).count(),
        "parties": mock_db_session.query(Party).count(),
        "accounts": mock_db_session.query(Account).count(),
        "roles": mock_db_session.query(AccountPartyRole).count(),
    }
    first = diagnose_party_accounts(mock_db_session)
    second = backfill_party_accounts(mock_db_session, apply=False)
    after = {
        "customers": mock_db_session.query(Customer).count(),
        "parties": mock_db_session.query(Party).count(),
        "accounts": mock_db_session.query(Account).count(),
        "roles": mock_db_session.query(AccountPartyRole).count(),
    }

    assert first == second
    assert first["read_only"] is True
    assert first["finding_count"] == sum(first["counts"].values())
    assert before == after
    codes = {finding["code"] for finding in first["findings"]}
    assert {
        "customer_missing_party",
        "customer_party_not_active_person",
        "commercial_policy_missing_customer",
        "commercial_account_missing_named_insured_role",
        "policy_master_account_mismatch",
        "cross_tenant_account_party_role",
        "same_name_person_party_candidates",
        "same_name_account_candidates",
    } <= codes
    serialized = json.dumps(first)
    assert "Source Value Must Not Be Reported" not in serialized
    assert "Duplicate Account" not in serialized
    assert "Same Person" not in serialized


def test_party_account_diagnostic_rejects_apply(mock_db_session):
    with pytest.raises(ValueError, match="read-only"):
        backfill_party_accounts(mock_db_session, apply=True)


def test_party_account_diagnostic_cli_rejects_apply(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "backfill_party_account_from_customers.py"
    result = subprocess.run(
        [sys.executable, str(script), "--db", str(tmp_path / "identity.db"), "--apply"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "read-only" in result.stderr
    assert not (tmp_path / "identity.db").exists()


def test_backfill_policy_master_term_apply(mock_db_session):
    policy = Policy(
        policy_number="MASTER-1",
        insured_name="Insured",
        carrier_name="Carrier",
        policy_type="commercial_auto",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    summary = backfill_policy_master_term(mock_db_session, apply=True)
    mock_db_session.commit()
    mock_db_session.refresh(policy)

    assert summary["policies_total"] == 1
    assert summary["masters_created"] == 1
    assert summary["terms_created"] == 1
    assert policy.policy_master_id is not None
    assert policy.policy_term_id is not None


def test_backfill_policy_transactions_idempotent(mock_db_session):
    policy = Policy(
        policy_number="TXN-1",
        insured_name="Insured",
        carrier_name="Carrier",
        policy_type="commercial_auto",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    endorsement = PolicyEndorsement(
        parent_policy_id=policy.id,
        parent_policy_number=policy.policy_number,
        endorsement_type="vehicle_add",
        file_hash="abc123",
    )
    mock_db_session.add(endorsement)
    mock_db_session.commit()

    first = backfill_policy_transactions(mock_db_session, apply=True)
    mock_db_session.commit()
    second = backfill_policy_transactions(mock_db_session, apply=True)
    mock_db_session.commit()

    assert first["transactions_created"] == 1
    assert second["transactions_skipped"] == 1
    assert (
        mock_db_session.query(PolicyTransaction)
        .filter_by(transaction_type="endorsement")
        .count()
        == 1
    )


def test_backfill_premium_source_dry_run(mock_db_session):
    policy = Policy(
        policy_number="PREM-1",
        insured_name="Insured",
        carrier_name="Carrier",
        premium="$1,200",
        field_confidences={"premium": "high"},
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    row = backfill_policy_premium_source(policy, apply=False)

    assert row["action"] == "updated"
    assert row["inferred_source"] == PREMIUM_SOURCE_EXTRACTION
    assert policy.premium_source is None

    legacy = Policy(
        policy_number="PREM-2",
        insured_name="Insured",
        carrier_name="Carrier",
        premium="$900",
    )
    mock_db_session.add(legacy)
    mock_db_session.commit()

    legacy_row = backfill_policy_premium_source(legacy, apply=False)

    assert legacy_row["inferred_source"] == PREMIUM_SOURCE_LEGACY
    assert legacy.premium_source is None
