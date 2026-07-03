"""Tests for legacy backfill scripts (coverage, vehicles, NAIC)."""

from __future__ import annotations

from sqlalchemy import text

from core.database import Customer, Policy, PolicyEndorsement, PolicyTransaction, Vehicle, get_session, init_db
from core.premium_metadata import PREMIUM_SOURCE_EXTRACTION, PREMIUM_SOURCE_LEGACY
from scripts.backfill_party_account_from_customers import backfill_party_accounts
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


def test_backfill_party_account_dry_run(mock_db_session):
    customer = Customer(full_name="Jane Doe")
    mock_db_session.add(customer)
    mock_db_session.commit()

    policy = Policy(
        customer_id=customer.id,
        policy_number="PARTY-1",
        insured_name="Jane Doe",
        carrier_name="Carrier",
        policy_type="personal_auto",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    summary = backfill_party_accounts(mock_db_session, apply=False)

    assert summary["customers_total"] == 1
    assert summary["customers_linked"] == 1
    assert summary["policies_linked"] == 1
    assert customer.party_id is None
    assert customer.account_id is None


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
