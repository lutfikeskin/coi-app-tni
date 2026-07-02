"""Tests for legacy backfill scripts (coverage, vehicles, NAIC)."""

from __future__ import annotations

from sqlalchemy import text

from core.database import Policy, Vehicle, get_session, init_db
from scripts.backfill_policy_naic import backfill_policy_naic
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
