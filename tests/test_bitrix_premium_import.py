from __future__ import annotations

from core.database import AuditEvent, Policy
from integrations.bitrix.client import (
    NEW_EXPIRATION_DATE_FIELD,
    NEW_INSURANCE_COMPANY_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    PREMIUM_PRICE_FIELD,
    parse_bitrix_money,
)
from integrations.bitrix.premium_import import (
    BitrixPremiumImportService,
    BitrixPremiumRecord,
)


def test_parse_bitrix_money_formats_usd_display():
    money = parse_bitrix_money("31525|USD")

    assert money is not None
    assert str(money.amount) == "31525"
    assert money.currency == "USD"
    assert money.display == "$31,525.00"


def test_bitrix_record_from_item_maps_discovered_fields():
    record = BitrixPremiumRecord.from_item(
        {
            "id": 13550,
            NEW_POLICY_NUMBER_FIELD: "9300344883",
            PREMIUM_PRICE_FIELD: "31525|USD",
            NEW_EXPIRATION_DATE_FIELD: "2027-07-06T03:00:00+03:00",
            NEW_INSURANCE_COMPANY_FIELD: "2482",
        },
        carrier_options={"2482": "Geico"},
    )

    assert record is not None
    assert record.deal_id == "13550"
    assert record.policy_number == "9300344883"
    assert record.premium == "$31,525.00"
    assert record.carrier_name == "Geico"


def test_bitrix_premium_preview_matches_by_normalized_policy_number(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="AB-123",
            insured_name="Preview Insured",
            carrier_name="Geico",
            premium="$100.00",
        )
    )
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)

    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="1",
                policy_number="ab123",
                premium="$250.00",
                premium_amount="250",
                premium_currency="USD",
                carrier_name="Geico",
            ),
            BitrixPremiumRecord(
                deal_id="2",
                policy_number="NO-MATCH",
                premium="$999.00",
                premium_amount="999",
                premium_currency="USD",
            ),
        ]
    )

    assert [match.status for match in matches] == ["auto_match", "no_match"]
    assert matches[0].local_policy_number == "AB-123"
    assert matches[0].premium_changed is True
    assert matches[1].policy_id is None


def test_bitrix_premium_preview_marks_duplicate_bitrix_rows_for_review(mock_db_session):
    mock_db_session.add(Policy(policy_number="DUP-1", insured_name="Duplicate Insured"))
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)

    matches = service.preview(
        [
            BitrixPremiumRecord("1", "DUP-1", "$100.00", "100", "USD"),
            BitrixPremiumRecord("2", "DUP1", "$200.00", "200", "USD"),
        ]
    )

    assert [match.status for match in matches] == ["needs_review", "needs_review"]


def test_apply_auto_matches_updates_only_premium_and_records_audit(mock_db_session):
    policy = Policy(
        policy_number="SYNC-1",
        insured_name="Sync Insured",
        carrier_name="Old Carrier",
        premium="$100.00",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="900",
                policy_number="SYNC-1",
                premium="$425.00",
                premium_amount="425",
                premium_currency="USD",
            )
        ]
    )

    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.updated_count == 1
    assert result.failed_count == 0
    assert policy.premium == "$425.00"
    assert policy.carrier_name == "Old Carrier"
    event = mock_db_session.query(AuditEvent).filter_by(
        action="integration.bitrix_premium_updated"
    ).one()
    assert event.object_id == str(policy.id)
    assert event.metadata_json["changed_fields"] == ["premium"]


def test_apply_auto_matches_rolls_back_entire_batch_on_commit_failure(mock_db_session):
    from unittest.mock import patch

    policy_one = Policy(
        policy_number="BATCH-1",
        insured_name="Batch One",
        premium="$100.00",
    )
    policy_two = Policy(
        policy_number="BATCH-2",
        insured_name="Batch Two",
        premium="$200.00",
    )
    mock_db_session.add_all([policy_one, policy_two])
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord("1", "BATCH-1", "$111.00", "111", "USD"),
            BitrixPremiumRecord("2", "BATCH-2", "$222.00", "222", "USD"),
        ]
    )

    with patch.object(mock_db_session, "commit", side_effect=RuntimeError("commit failed")):
        result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy_one)
    mock_db_session.refresh(policy_two)
    assert result.updated_count == 0
    assert result.failed_count == 2
    assert policy_one.premium == "$100.00"
    assert policy_two.premium == "$200.00"
    assert mock_db_session.query(AuditEvent).filter_by(
        action="integration.bitrix_premium_updated"
    ).count() == 0
