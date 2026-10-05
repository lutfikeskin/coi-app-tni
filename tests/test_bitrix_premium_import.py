from __future__ import annotations

from dataclasses import replace

import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers
from core.application.canonical_policy_writer import CHANGE_KIND_PREMIUM_SYNC
from core.database import (
    AuditEvent,
    ExternalPremiumSnapshot,
    Policy,
    PolicyRevision,
    PolicyTransaction,
)
from core.history_model import PolicyHistory
from core.premium_metadata import (
    PREMIUM_SOURCE_BITRIX,
    PREMIUM_SOURCE_EXTRACTION,
    PREMIUM_SOURCE_MANUAL,
    should_apply_bitrix_premium,
)
from integrations.bitrix.client import (
    NEW_EXPIRATION_DATE_FIELD,
    NEW_INSURANCE_COMPANY_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    PREMIUM_PRICE_FIELD,
    parse_bitrix_money,
)
from integrations.bitrix.premium_import import (
    BitrixPremiumImportService,
    BitrixPremiumMatch,
    BitrixPremiumRecord,
)
from tests.baseline_fixtures import seed_policy_master_term_and_baseline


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


def test_bitrix_premium_preview_marks_premium_changed_using_canonical_compare(mock_db_session):
    mock_db_session.add(Policy(policy_number="AB-123", insured_name="Test", premium="$250.00"))
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)

    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="1",
                policy_number="ab123",
                premium="250",
                premium_amount="250",
                premium_currency="USD",
            ),
        ]
    )

    assert matches[0].premium_changed is False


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
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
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
    assert policy.premium_source == PREMIUM_SOURCE_BITRIX
    assert policy.premium_amount == "425"
    assert policy.bitrix_deal_id == "900"
    assert policy.bitrix_premium == "$425.00"
    assert policy.bitrix_premium_amount == "425"
    snapshot = mock_db_session.query(ExternalPremiumSnapshot).one()
    assert snapshot.applied_to_policy is True
    assert snapshot.external_deal_id == "900"
    assert policy.carrier_name == "Old Carrier"
    event = (
        mock_db_session.query(AuditEvent)
        .filter_by(action="integration.bitrix_premium_updated")
        .one()
    )
    assert event.object_id == str(policy.id)
    assert "premium" in event.metadata_json["changed_fields"]
    # M15: Bitrix premium updates now create a PolicyRevision, not PolicyHistory.
    revision = (
        mock_db_session.query(PolicyRevision)
        .order_by(PolicyRevision.revision_number.desc())
        .first()
    )
    assert revision is not None
    assert revision.change_kind == CHANGE_KIND_PREMIUM_SYNC
    assert revision.source_system == "bitrix_premium_import"
    assert mock_db_session.query(PolicyTransaction).count() == 0


def test_apply_auto_matches_skips_extraction_sourced_premium(mock_db_session):
    policy = Policy(
        policy_number="EXT-1",
        insured_name="Extracted Insured",
        premium="$500.00",
        premium_source=PREMIUM_SOURCE_EXTRACTION,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="901",
                policy_number="EXT-1",
                premium="$999.00",
                premium_amount="999",
                premium_currency="USD",
            )
        ]
    )

    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.updated_count == 0
    assert result.skipped_protected_count == 1
    assert result.protected_mismatch_count == 1
    assert result.metadata_updated_count == 1
    assert policy.premium == "$500.00"
    assert policy.premium_source == PREMIUM_SOURCE_EXTRACTION
    assert policy.bitrix_deal_id == "901"
    assert policy.bitrix_premium == "$999.00"
    snapshot = mock_db_session.query(ExternalPremiumSnapshot).one()
    assert snapshot.applied_to_policy is False


def test_apply_auto_matches_skips_manual_sourced_premium(mock_db_session):
    policy = Policy(
        policy_number="MAN-1",
        insured_name="Manual Insured",
        premium="$300.00",
        premium_source=PREMIUM_SOURCE_MANUAL,
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="902",
                policy_number="MAN-1",
                premium="$400.00",
                premium_amount="400",
                premium_currency="USD",
            )
        ]
    )

    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.updated_count == 0
    assert result.skipped_protected_count == 1
    assert policy.premium == "$300.00"


def test_apply_auto_matches_updates_bitrix_sourced_premium_on_resync(mock_db_session):
    policy = Policy(
        policy_number="BTX-1",
        insured_name="Bitrix Insured",
        premium="$100.00",
        premium_source=PREMIUM_SOURCE_BITRIX,
        premium_amount="100",
        bitrix_deal_id="100",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="100",
                policy_number="BTX-1",
                premium="$150.00",
                premium_amount="150",
                premium_currency="USD",
            )
        ]
    )

    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.updated_count == 1
    assert policy.premium == "$150.00"
    assert policy.premium_amount == "150"
    assert policy.bitrix_premium == "$150.00"
    assert mock_db_session.query(ExternalPremiumSnapshot).count() == 1


def test_same_bitrix_premium_does_not_create_policy_history(mock_db_session):
    policy = Policy(
        policy_number="BTX-SAME-1",
        insured_name="Same Premium Insured",
        premium="$100.00",
        premium_source=PREMIUM_SOURCE_BITRIX,
        premium_amount="100",
        premium_currency="USD",
        bitrix_deal_id="101",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="101",
                policy_number="BTX-SAME-1",
                premium="$100.00",
                premium_amount="100",
                premium_currency="USD",
            )
        ]
    )

    result = service.apply_auto_matches(matches)

    assert result.updated_count == 0
    assert mock_db_session.query(PolicyRevision).count() == 1  # explicit M5 baseline only
    assert mock_db_session.query(PolicyHistory).count() == 0
    snapshot = mock_db_session.query(ExternalPremiumSnapshot).one()
    assert snapshot.applied_to_policy is False


def test_should_apply_bitrix_premium_rules():
    empty = Policy(policy_number="E-1")
    assert should_apply_bitrix_premium(empty) is True

    extracted = Policy(
        policy_number="E-2",
        premium="$10.00",
        premium_source=PREMIUM_SOURCE_EXTRACTION,
    )
    assert should_apply_bitrix_premium(extracted) is False

    bitrix = Policy(
        policy_number="E-3",
        premium="$10.00",
        premium_source=PREMIUM_SOURCE_BITRIX,
    )
    assert should_apply_bitrix_premium(bitrix) is True


def test_apply_auto_matches_skips_snapshot_when_bitrix_has_no_premium(mock_db_session):
    policy = Policy(policy_number="NOP-1", insured_name="No Premium")
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    record = BitrixPremiumRecord(
        deal_id="903",
        policy_number="NOP-1",
        premium="",
        premium_amount="",
        premium_currency="USD",
        has_premium=False,
    )
    match = BitrixPremiumMatch(
        status="auto_match",
        reason="test",
        bitrix=record,
        policy_id=policy.id,
        local_policy_number=policy.policy_number,
    )

    result = service.apply_auto_matches([match])

    assert result.updated_count == 0
    assert mock_db_session.query(ExternalPremiumSnapshot).count() == 0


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
    assert mock_db_session.query(ExternalPremiumSnapshot).count() == 0
    assert (
        mock_db_session.query(AuditEvent)
        .filter_by(action="integration.bitrix_premium_updated")
        .count()
        == 0
    )


def _record(deal_id: str, number: str, premium: str) -> BitrixPremiumRecord:
    return BitrixPremiumRecord(
        deal_id=deal_id,
        policy_number=number,
        premium=premium,
        premium_amount=premium.strip("$").replace(",", "").split(".")[0],
        premium_currency="USD",
    )


def test_preview_flags_changed_premiums_that_import_will_keep(mock_db_session):
    from integrations.bitrix.preview_support import (
        apply_candidates,
        importable_matches,
        link_only_matches,
        protected_matches,
    )

    policies = [
        Policy(
            policy_number="EXT-2",
            insured_name="A",
            premium="$500.00",
            premium_source=PREMIUM_SOURCE_EXTRACTION,
        ),
        Policy(
            policy_number="MAN-2",
            insured_name="B",
            premium="$300.00",
            premium_source=PREMIUM_SOURCE_MANUAL,
        ),
        Policy(
            policy_number="BTX-2",
            insured_name="C",
            premium="$100.00",
            premium_source=PREMIUM_SOURCE_BITRIX,
        ),
        Policy(policy_number="NEW-2", insured_name="D", premium=None),
        Policy(
            policy_number="SAME-2",
            insured_name="E",
            premium="$700.00",
            premium_source=PREMIUM_SOURCE_MANUAL,
        ),
    ]
    mock_db_session.add_all(policies)
    mock_db_session.commit()
    matches = BitrixPremiumImportService(mock_db_session).preview(
        [
            _record("1", "EXT-2", "$999.00"),
            _record("2", "MAN-2", "$999.00"),
            _record("3", "BTX-2", "$999.00"),
            _record("4", "NEW-2", "$999.00"),
            _record("5", "SAME-2", "$700.00"),
        ]
    )
    by_number = {match.local_policy_number: match for match in matches}

    assert by_number["EXT-2"].premium_protected is True
    assert by_number["MAN-2"].premium_protected is True
    assert by_number["BTX-2"].premium_protected is False
    assert by_number["NEW-2"].premium_protected is False
    assert by_number["SAME-2"].premium_protected is False
    assert {m.local_policy_number for m in importable_matches(matches)} == {"BTX-2", "NEW-2"}
    assert {m.local_policy_number for m in protected_matches(matches)} == {"EXT-2", "MAN-2"}
    assert {m.local_policy_number for m in link_only_matches(matches)} == {"SAME-2"}
    # Import still sends protected matches so their deal link and people are recorded.
    assert len(apply_candidates(matches)) == 5


def test_preview_records_policy_version_and_apply_skips_a_stale_preview(mock_db_session):
    policy = Policy(
        policy_number="STALE-1",
        insured_name="Stale Insured",
        carrier_name="Carrier",
        premium="$300.00",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="901",
                policy_number="STALE-1",
                premium="$425.00",
                premium_amount="425",
                premium_currency="USD",
            )
        ]
    )
    assert len(matches) == 1
    assert matches[0].status == BitrixPremiumImportService.AUTO_MATCH
    assert matches[0].policy_version == int(policy.version)

    # Someone edits the policy between the preview and the confirm click.
    policy.version = int(policy.version) + 1
    policy.premium = "$999.00"
    mock_db_session.commit()

    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.updated_count == 0
    assert result.failed_count == 0
    assert result.skipped_count == 1
    assert any("changed since the preview; fetch again" in m for m in result.messages)
    assert policy.premium == "$999.00"
    assert policy.bitrix_deal_id is None


def test_apply_refuses_matches_without_a_recorded_policy_version(mock_db_session):
    policy = Policy(policy_number="LEGACY-PREVIEW-1", insured_name="Insured", carrier_name="C")
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="902",
                policy_number="LEGACY-PREVIEW-1",
                premium="$425.00",
                premium_amount="425",
                premium_currency="USD",
            )
        ]
    )
    legacy = [replace(match, policy_version=None) for match in matches]

    result = service.apply_auto_matches(legacy)

    # A preview stored before versions existed cannot prove it is current.
    mock_db_session.refresh(policy)
    assert result.updated_count == 0
    assert result.skipped_count == 1
    assert any("fetch again" in m for m in result.messages)
    assert policy.premium != "$425.00"


class _FakeBitrix:
    """Answers fetch_deals_by_ids from a dict, or fails like an unreachable portal."""

    def __init__(
        self, items=(), *, error: Exception | None = None, truncated=False, emails=None, names=None
    ):
        self.items = list(items)
        self.error = error
        self.truncated = truncated
        self.emails = dict(emails or {})
        self.names = dict(names or {})
        self.requested: list[list[str]] = []
        self.last_list_truncated = False

    def contact_emails(self, contact_ids):
        return {str(i): self.emails[str(i)] for i in contact_ids if str(i) in self.emails}

    def user_names(self, user_ids):
        return {str(i): self.names[str(i)] for i in user_ids if i and str(i) in self.names}

    def fetch_deals_by_ids(self, deal_ids):
        self.requested.append(list(deal_ids))
        if self.error is not None:
            raise self.error
        self.last_list_truncated = self.truncated
        return list(self.items)


def _deal(deal_id, number, premium="425|USD", **extra):
    return {"id": deal_id, NEW_POLICY_NUMBER_FIELD: number, PREMIUM_PRICE_FIELD: premium, **extra}


def _previewed(mock_db_session, *deals):
    """Policies and a preview built the way the admin page builds one."""
    policies = []
    for deal in deals:
        policy = Policy(policy_number=deal[NEW_POLICY_NUMBER_FIELD], insured_name="Insured")
        mock_db_session.add(policy)
        mock_db_session.commit()
        seed_policy_master_term_and_baseline(mock_db_session, policy)
        policies.append(policy)
    service = BitrixPremiumImportService(mock_db_session)
    records = [BitrixPremiumRecord.from_item(deal) for deal in deals]
    return service, policies, service.preview(records)


def test_recheck_keeps_unchanged_deals_and_holds_back_changed_ones(mock_db_session):
    from integrations.bitrix.premium_import import recheck_with_bitrix, with_bitrix_changes

    deals = [
        _deal(1, "RECHECK-1", stageId="C0:WON", assignedById="7"),
        _deal(2, "RECHECK-2", stageId="C0:WON"),
        _deal(3, "RECHECK-3", stageId="C0:WON"),
        _deal(4, "RECHECK-4", stageId="C0:WON"),
        _deal(5, "RECHECK-5", stageId="C0:WON"),
    ]
    service, policies, matches = _previewed(mock_db_session, *deals)
    service.end_read_transaction()
    fake = _FakeBitrix(
        [
            # Same values; Bitrix spells the amount differently and a field
            # apply never writes (expiration) changed: still current.
            _deal(1, "RECHECK-1", "425.00|USD", stageId="C0:WON", assignedById="7")
            | {"ufCrm_1666791619566": "2027-01-01"},
            _deal(2, "RECHECK-2", "500|USD", stageId="C0:WON"),  # premium edited
            _deal(3, "RECHECK-3", stageId="C0:LOSE"),  # moved stage
            _deal(4, "", stageId="C0:WON"),  # policy number removed
            # deal 5 deleted in Bitrix: not returned at all
        ]
    )

    recheck = recheck_with_bitrix(fake, matches)

    assert mock_db_session.in_transaction() is False
    assert fake.requested == [["1", "2", "3", "4", "5"]]
    assert [m.bitrix.deal_id for m in recheck.current] == ["1"]
    assert [m.bitrix.deal_id for m in recheck.changed] == ["2", "3", "4", "5"]

    result = with_bitrix_changes(service.apply_auto_matches(recheck.current), recheck.changed)

    for policy in policies:
        mock_db_session.refresh(policy)
    assert result.updated_count == 1
    assert result.changed_in_bitrix_count == 4
    assert result.skipped_count == 4
    assert set(result.retry_deal_ids) >= {"2", "3", "4", "5"}
    assert any("changed in Bitrix since the preview" in m for m in result.messages)
    assert policies[0].premium == "$425.00"
    assert [policy.premium for policy in policies[1:]] == [None, None, None, None]
    assert [policy.bitrix_deal_id for policy in policies[1:]] == [None, None, None, None]


def test_recheck_applies_current_people_details_not_the_previewed_ones(mock_db_session):
    from dataclasses import replace

    from integrations.bitrix.premium_import import recheck_with_bitrix

    deal = _deal(1, "PEOPLE-1", stageId="C0:WON", contactId="55")
    service, policies, matches = _previewed(mock_db_session, deal)
    # The preview resolved the contact's email at the time.
    matches = [
        replace(
            m, bitrix=replace(m.bitrix, contact_email="old@example.com", contact_lookup_ok=True)
        )
        for m in matches
    ]
    service.end_read_transaction()
    fake = _FakeBitrix([deal], emails={"55": "new@example.com"})

    recheck = recheck_with_bitrix(fake, matches)
    assert [m.bitrix.contact_email for m in recheck.current] == ["new@example.com"]

    service.apply_auto_matches(recheck.current)
    mock_db_session.refresh(policies[0])
    assert policies[0].bitrix_contact_email == "new@example.com"


def test_recheck_fails_closed_when_bitrix_cannot_answer(mock_db_session):
    import pytest

    from integrations.bitrix.client import BitrixApiError
    from integrations.bitrix.premium_import import recheck_with_bitrix

    _, _, matches = _previewed(mock_db_session, _deal(1, "DOWN-1"))

    with pytest.raises(BitrixApiError):
        recheck_with_bitrix(_FakeBitrix(error=BitrixApiError("Bitrix down")), matches)
    # A listing cut short cannot prove the missing deals changed or not.
    with pytest.raises(BitrixApiError):
        recheck_with_bitrix(_FakeBitrix([_deal(1, "DOWN-1")], truncated=True), matches)
    # Nothing to apply means nothing to ask.
    empty = _FakeBitrix(error=AssertionError("not called"))
    assert recheck_with_bitrix(empty, []).current == []


def test_link_only_deal_is_skipped_when_the_policy_changed_since_the_preview(mock_db_session):
    policy = Policy(policy_number="LINK-STALE-1", insured_name="Insured", premium="$900.00")
    mock_db_session.add(policy)
    mock_db_session.commit()
    service = BitrixPremiumImportService(mock_db_session)
    matches = service.preview(
        [
            BitrixPremiumRecord(
                deal_id="777",
                policy_number="LINK-STALE-1",
                premium="",
                premium_amount="",
                premium_currency="",
                has_premium=False,
                sales_manager_id="42",
            )
        ]
    )
    assert matches[0].links_policy is True and matches[0].status == "needs_review"

    # Someone edits the policy after the preview (an edit advances its
    # version): the stale link must not land.
    policy.insured_name = "Edited Insured"
    policy.version = int(policy.version) + 1
    mock_db_session.commit()
    result = service.apply_auto_matches(matches)

    mock_db_session.refresh(policy)
    assert result.metadata_updated_count == 0
    assert result.skipped_count == 1
    assert result.retry_deal_ids == ("777",)
    assert any("changed since the preview; fetch again" in m for m in result.messages)
    assert policy.bitrix_deal_id is None
    assert policy.bitrix_sales_manager_id is None

    # A fresh preview of the edited policy links it.
    fresh = service.apply_auto_matches(service.preview([matches[0].bitrix]))
    mock_db_session.refresh(policy)
    assert fresh.metadata_updated_count == 1
    assert policy.bitrix_deal_id == "777"
    assert policy.bitrix_sales_manager_id == "42"
