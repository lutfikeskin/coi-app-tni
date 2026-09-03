from __future__ import annotations

import hashlib
import json
import sqlite3
import zipfile
from io import BytesIO

import pytest

from core.database import Customer, Policy, get_session, init_db
from core.legacy_postgres_migration import (
    LegacyMigrationError,
    MUTABLE_TARGET_HASH_TABLES,
    _normalize_identity_and_lifecycle,
    inventory_source,
)


def _source_database(tmp_path):
    path = tmp_path / "source.db"
    engine = init_db(str(path))
    session = get_session(engine)
    try:
        customer = Customer(full_name="Same Name", needs_real_name_entry=False)
        session.add(customer)
        session.flush()
        session.add(
            Policy(
                customer_id=customer.id,
                policy_number="TEST-1",
                insured_name="Same Name",
                policy_type="personal_auto",
            )
        )
        session.commit()
    finally:
        session.close()
        engine.dispose()
    return path


def _bundle(database_bytes: bytes, *, extra: tuple[str, bytes] | None = None) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps({"format": "insurance_app_backup", "version": 2}),
        )
        archive.writestr("insurance_data.db", database_bytes)
        archive.writestr("coi_holders.json", "[]")
        archive.writestr(
            "telemetry.json",
            json.dumps({"api_usage": [], "app_events": [], "audit_events": []}),
        )
        if extra:
            archive.writestr(*extra)
    return buffer.getvalue()


def test_raw_inventory_is_read_only_and_id_only(tmp_path):
    source = _source_database(tmp_path)
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    report = inventory_source(sqlite_path=source)

    assert report["ok"] is True
    assert report["source_sha256"] == before
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert report["counts"]["customers"] == 1
    assert report["counts"]["policies"] == 1
    assert "Same Name" not in json.dumps(report)
    assert "TEST-1" not in json.dumps(report)


def test_artifact_metadata_is_excluded_from_immutable_target_hashes():
    assert MUTABLE_TARGET_HASH_TABLES == frozenset({"artifacts"})


def test_bundle_inventory_validates_version_and_preserves_bundle(tmp_path):
    source = _source_database(tmp_path)
    bundle = tmp_path / "backup.zip"
    bundle.write_bytes(_bundle(source.read_bytes()))
    before = hashlib.sha256(bundle.read_bytes()).hexdigest()

    report = inventory_source(bundle_path=bundle)

    assert report["source_format"] == "unified_backup_v2"
    assert report["source_sha256"] == before
    assert hashlib.sha256(bundle.read_bytes()).hexdigest() == before


def test_bundle_inventory_rejects_extra_or_traversal_members(tmp_path):
    source = _source_database(tmp_path)
    bundle = tmp_path / "unsafe.zip"
    bundle.write_bytes(_bundle(source.read_bytes(), extra=("../escape.txt", b"bad")))

    with pytest.raises(LegacyMigrationError, match="contents|unsafe"):
        inventory_source(bundle_path=bundle)


def test_inventory_rejects_unknown_tables(tmp_path):
    source = _source_database(tmp_path)
    connection = sqlite3.connect(source)
    try:
        connection.execute("CREATE TABLE unsupported_private_data (id INTEGER PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(LegacyMigrationError, match="Unsupported source tables"):
        inventory_source(sqlite_path=source)


def test_inventory_maps_legacy_coi_issuances(tmp_path):
    source = _source_database(tmp_path)
    connection = sqlite3.connect(source)
    try:
        connection.execute(
            "CREATE TABLE coi_issuances ("
            "id INTEGER PRIMARY KEY, "
            "additional_interest_id INTEGER, "
            "FOREIGN KEY (additional_interest_id) REFERENCES additional_interests(id)"
            ")"
        )
        connection.execute(
            "INSERT INTO coi_issuances (id, additional_interest_id) VALUES (1, 999)"
        )
        connection.commit()
    finally:
        connection.close()

    report = inventory_source(sqlite_path=source)

    assert report["ok"] is True
    assert report["counts"]["coi_issuances"] == 1
    assert report["classifications"]["coi_issuances"] == "transformed"
    assert report["finding_count"] == 0


def test_identity_normalization_never_merges_same_name_customers(tmp_path):
    engine = init_db(str(tmp_path / "identity.db"))
    session = get_session(engine)
    try:
        first = Customer(full_name="Same Person", needs_real_name_entry=False)
        second = Customer(full_name="Same Person", needs_real_name_entry=False)
        session.add_all([first, second])
        session.flush()
        session.add_all(
            [
                Policy(
                    customer_id=first.id,
                    policy_number="PERSONAL-1",
                    insured_name="Same Person",
                    policy_type="personal_auto",
                ),
                Policy(
                    customer_id=second.id,
                    policy_number="PERSONAL-2",
                    insured_name="Same Person",
                    policy_type="personal_auto",
                ),
            ]
        )
        session.flush()

        _normalize_identity_and_lifecycle(session)

        assert first.party_id is not None and second.party_id is not None
        assert first.party_id != second.party_id
        assert first.account_id != second.account_id
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def test_ambiguous_customer_is_queued_and_commercial_accounts_stay_separate(tmp_path):
    engine = init_db(str(tmp_path / "commercial.db"))
    session = get_session(engine)
    try:
        ambiguous = Customer(full_name="Example Logistics LLC", needs_real_name_entry=True)
        session.add(ambiguous)
        session.flush()
        policies = [
            Policy(
                customer_id=ambiguous.id,
                policy_number=f"COMM-{index}",
                insured_name="Same Organization LLC",
                business_name="Same Organization LLC",
                policy_type="commercial_auto",
                account_type="commercial",
            )
            for index in (1, 2)
        ]
        session.add_all(policies)
        session.flush()

        counts = _normalize_identity_and_lifecycle(session)

        assert all(policy.customer_id is None for policy in policies)
        assert policies[0].account_id != policies[1].account_id
        assert counts["policies_queued_for_assignment"] == 2
        assert counts["commercial_accounts_created"] == 2
    finally:
        session.rollback()
        session.close()
        engine.dispose()
