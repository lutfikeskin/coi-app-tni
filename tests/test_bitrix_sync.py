from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

from core.application.bitrix_sync import (
    BITRIX_PREMIUM_INTEGRATION,
    RUNNING,
    BitrixSyncService,
    SyncRunSummary,
)
from core.database import Base, IntegrationSyncRun, Policy, create_engine, get_session
from integrations.bitrix.premium_import import BitrixPremiumRecord
from tests.baseline_fixtures import seed_policy_master_term_and_baseline


def test_bitrix_sync_service_skips_when_active_run_exists(mock_db_session):
    mock_db_session.add(
        IntegrationSyncRun(
            integration=BITRIX_PREMIUM_INTEGRATION,
            started_at=datetime.utcnow(),
            status=RUNNING,
        )
    )
    mock_db_session.commit()
    service = BitrixSyncService(mock_db_session, interval_hours=6)
    client = MagicMock()

    result = service.run_sync(client)

    assert result.status == "skipped"
    assert result.run_id is None
    client.fetch_premium_deals.assert_not_called()


def test_bitrix_sync_service_records_successful_run(mock_db_session, monkeypatch):
    policy = Policy(policy_number="RUN-1", insured_name="Run Insured")
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    mock_db_session.commit()

    records = [
        BitrixPremiumRecord(
            deal_id="55",
            policy_number="RUN-1",
            premium="$88.00",
            premium_amount="88",
            premium_currency="USD",
        )
    ]

    client = MagicMock()
    client.webhook_url = "https://example.bitrix24.com/rest/1/token"
    client.sold_stage_ids.return_value = ["WON"]
    client.enum_options.return_value = {}
    client.stage_options.return_value = {}
    client.fetch_premium_deals.return_value = [
        {
            "id": "55",
            "stageId": "WON",
            "ufCrm_1666791591446": "RUN-1",
            "ufCrm_1676991837071": "88|USD",
        }
    ]

    service = BitrixSyncService(mock_db_session, interval_hours=6)
    result = service.run_sync(client, skip_if_running=False)

    mock_db_session.refresh(policy)
    assert result.status == "success"
    assert result.run_id is not None
    assert result.updated == 1
    assert policy.premium == "$88.00"
    assert policy.bitrix_deal_id == "55"

    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run is not None
    assert run.integration == BITRIX_PREMIUM_INTEGRATION
    assert run.fetched == 1
    assert run.updated == 1


def test_bitrix_sync_latest_run_returns_most_recent(mock_db_session):
    older = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow() - timedelta(hours=2),
        status="success",
    )
    newer = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow(),
        status="success",
    )
    mock_db_session.add_all([older, newer])
    mock_db_session.commit()

    latest = BitrixSyncService(mock_db_session).latest_run()

    assert latest is not None
    assert latest.id == newer.id


def test_latest_run_summary_maps_metadata_and_counts(mock_db_session):
    run = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow(),
        finished_at=datetime.utcnow(),
        status="success",
        fetched=12,
        updated=3,
        skipped_protected=1,
        failed=0,
        metadata_json={"protected_mismatch": 2},
    )
    mock_db_session.add(run)
    mock_db_session.commit()

    summary = BitrixSyncService(mock_db_session).latest_run_summary()

    assert summary.status == "success"
    assert summary.fetched == 12
    assert summary.updated == 3
    assert summary.skipped_protected == 1
    assert summary.protected_mismatch == 2
    assert summary.failed == 0
    assert summary.as_display()["protected_mismatch"] == "2"


def test_latest_run_summary_never_run_defaults(mock_db_session):
    summary = BitrixSyncService(mock_db_session).latest_run_summary()

    assert summary == SyncRunSummary.never_run()
    assert summary.as_display()["status"] == "Never run"
    assert summary.as_display()["fetched"] == "0"


def test_latest_run_summary_safe_after_session_close():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    run = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow(),
        status="success",
        fetched=5,
        updated=1,
        metadata_json={"protected_mismatch": 1},
    )
    session.add(run)
    session.commit()
    summary = BitrixSyncService(session).latest_run_summary()
    session.close()

    assert summary.fetched == 5
    assert summary.protected_mismatch == 1
    assert summary.as_display()["updated"] == "1"


def test_run_sync_applies_auto_matched_premiums(mock_db_session, monkeypatch):
    """Scheduled sync must call apply_auto_matches, not fetch-only preview."""
    policy = Policy(policy_number="APPLY-1", insured_name="Apply Insured")
    mock_db_session.add(policy)
    mock_db_session.commit()

    apply_called: list[bool] = []

    def fake_apply(matches, *, sync_run_id=None):
        apply_called.append(True)
        from integrations.bitrix.premium_import import BitrixPremiumApplyResult

        return BitrixPremiumApplyResult(
            updated_count=0,
            unchanged_count=0,
            skipped_count=0,
            skipped_protected_count=0,
            protected_mismatch_count=0,
            metadata_updated_count=0,
            failed_count=0,
            messages=[],
        )

    client = MagicMock()
    client.webhook_url = "https://example.bitrix24.com/rest/1/token"
    client.sold_stage_ids.return_value = []
    client.fetch_premium_deals.return_value = []

    service = BitrixSyncService(mock_db_session, interval_hours=1)
    monkeypatch.setattr(service.import_service, "preview", lambda records: [])
    monkeypatch.setattr(service.import_service, "apply_auto_matches", fake_apply)

    service.run_sync(client, skip_if_running=False)

    assert apply_called == [True]


def test_bitrix_sync_reconcile_stale_runs_allows_new_sync(mock_db_session):
    stale = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow() - timedelta(hours=13),
        status=RUNNING,
    )
    mock_db_session.add(stale)
    mock_db_session.commit()

    service = BitrixSyncService(mock_db_session, interval_hours=6)
    reconciled = service.reconcile_stale_runs()

    assert reconciled == 1
    assert service.has_active_run() is False
    mock_db_session.refresh(stale)
    assert stale.status == "failure"
    assert stale.error_summary == "Stale run reconciled"
