from datetime import date
from pathlib import Path

import pytest

from sqlalchemy import inspect, text

from core.database import Customer, Policy, get_session, init_db
from core.db_import import DbImportError, merge_database_from_file, validate_sqlite_db


def _add_policy(session, policy_number: str, customer_name: str = "Jane Doe"):
    customer = Customer(full_name=customer_name)
    session.add(customer)
    session.flush()
    policy = Policy(
        customer_id=customer.id,
        policy_number=policy_number,
        carrier_name="Test Carrier",
        effective_date=date(2024, 1, 1),
        expiration_date=date(2025, 1, 1),
        insured_name=customer_name,
    )
    session.add(policy)
    session.commit()
    return policy


def test_validate_sqlite_db_rejects_missing_policies(tmp_path):
    bad_db = tmp_path / "bad.db"
    bad_db.write_bytes(b"not a sqlite file")
    with pytest.raises(DbImportError):
        validate_sqlite_db(bad_db)


def test_validate_sqlite_db_counts_rows(tmp_path):
    db_path = tmp_path / "source.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    try:
        _add_policy(session, "POL-001")
    finally:
        session.close()

    preview = validate_sqlite_db(db_path)
    assert preview.policy_count == 1
    assert preview.customer_count == 1


def test_merge_imports_new_policy(tmp_path):
    source_db = tmp_path / "source.db"
    target_db = tmp_path / "target.db"

    source_engine = init_db(str(source_db))
    source_session = get_session(source_engine)
    try:
        _add_policy(source_session, "SRC-100", "Import Customer")
    finally:
        source_session.close()

    target_engine = init_db(str(target_db))
    target_session = get_session(target_engine)
    try:
        assert target_session.query(Policy).count() == 0
    finally:
        target_session.close()

    result = merge_database_from_file(target_engine, source_db)
    assert result.imported_policies == 1
    assert result.skipped_duplicates == 0
    assert result.imported_customers == 1

    target_session = get_session(target_engine)
    try:
        imported = (
            target_session.query(Policy)
            .filter(Policy.policy_number == "SRC-100")
            .one()
        )
        assert imported.insured_name == "Import Customer"
        assert imported.customer is not None
        assert imported.customer.full_name == "Import Customer"
    finally:
        target_session.close()


def test_merge_upgrades_legacy_source_missing_updated_at(tmp_path):
    source_db = tmp_path / "legacy_source.db"
    target_db = tmp_path / "target.db"

    source_engine = init_db(str(source_db))
    source_session = get_session(source_engine)
    try:
        original = _add_policy(source_session, "LEGACY-100", "Legacy Customer")
        original_created_at = original.created_at
    finally:
        source_session.close()
        source_engine.dispose()

    legacy_engine = init_db(str(source_db))
    with legacy_engine.begin() as connection:
        connection.execute(text("DROP INDEX ix_policies_updated_at_id"))
        connection.execute(text("ALTER TABLE policies DROP COLUMN updated_at"))
    legacy_engine.dispose()

    target_engine = init_db(str(target_db))
    result = merge_database_from_file(target_engine, source_db)

    assert result.imported_policies == 1
    assert "updated_at" in {
        column["name"] for column in inspect(init_db(str(source_db))).get_columns("policies")
    }
    target_session = get_session(target_engine)
    try:
        imported = target_session.query(Policy).filter_by(policy_number="LEGACY-100").one()
        assert imported.updated_at == original_created_at
    finally:
        target_session.close()


def test_merge_skips_duplicate_policy_number(tmp_path):
    source_db = tmp_path / "source.db"
    target_db = tmp_path / "target.db"

    source_engine = init_db(str(source_db))
    source_session = get_session(source_engine)
    try:
        _add_policy(source_session, "DUP-001", "Source Customer")
    finally:
        source_session.close()

    target_engine = init_db(str(target_db))
    target_session = get_session(target_engine)
    try:
        _add_policy(target_session, "DUP-001", "Existing Customer")
    finally:
        target_session.close()

    result = merge_database_from_file(target_engine, source_db)
    assert result.imported_policies == 0
    assert result.skipped_duplicates == 1

    target_session = get_session(target_engine)
    try:
        assert target_session.query(Policy).count() == 1
    finally:
        target_session.close()


def test_merge_nulls_enterprise_fks_on_import(tmp_path):
    source_db = tmp_path / "source.db"
    target_db = tmp_path / "target.db"

    source_engine = init_db(str(source_db))
    source_session = get_session(source_engine)
    try:
        policy = _add_policy(source_session, "ENT-100", "Enterprise Customer")
        policy.account_id = 888
        policy.policy_master_id = 999
        policy.policy_term_id = 777
        source_session.commit()
    finally:
        source_session.close()

    target_engine = init_db(str(target_db))
    result = merge_database_from_file(target_engine, source_db)

    assert result.imported_policies == 1
    assert result.enterprise_fks_nulled == 3

    target_session = get_session(target_engine)
    try:
        imported = target_session.query(Policy).filter_by(policy_number="ENT-100").one()
        assert imported.account_id is None
        assert imported.policy_master_id is None
        assert imported.policy_term_id is None
    finally:
        target_session.close()


def test_merge_customer_party_account_nulled(tmp_path):
    source_db = tmp_path / "source.db"
    target_db = tmp_path / "target.db"

    source_engine = init_db(str(source_db))
    source_session = get_session(source_engine)
    try:
        customer = Customer(full_name="Bridge Customer", party_id=1, account_id=2)
        source_session.add(customer)
        source_session.flush()
        policy = Policy(
            customer_id=customer.id,
            policy_number="ENT-200",
            carrier_name="Test Carrier",
            effective_date=date(2024, 1, 1),
            expiration_date=date(2025, 1, 1),
            insured_name="Bridge Customer",
        )
        source_session.add(policy)
        source_session.commit()
    finally:
        source_session.close()

    target_engine = init_db(str(target_db))
    result = merge_database_from_file(target_engine, source_db)

    assert result.imported_policies == 1
    assert result.imported_customers == 1

    target_session = get_session(target_engine)
    try:
        imported_customer = target_session.query(Customer).filter_by(full_name="Bridge Customer").one()
        assert imported_customer.party_id is None
        assert imported_customer.account_id is None
    finally:
        target_session.close()
