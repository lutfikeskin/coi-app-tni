"""Changed-only Bitrix sync, the deal index, cancellation alerts, and scheduling."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

from core.application.bitrix_sync import (
    BITRIX_PREMIUM_INTEGRATION,
    CHANGED,
    FAILURE,
    FULL,
    RUNNING,
    SKIPPED,
    SUCCESS,
    BitrixSyncService,
)
from core.application.policy_lifecycle import resolve_policy_status
from core.database import (
    AppUser,
    BitrixDealIndex,
    IntegrationSyncRun,
    Notification,
    Policy,
)
from integrations.bitrix.client import NEW_POLICY_NUMBER_FIELD, PREMIUM_PRICE_FIELD
from tests.baseline_fixtures import seed_policy_master_term_and_baseline

WEBHOOK = "https://example.bitrix24.com/rest/1/token"


def _deal(deal_id, number, *, stage="WON", premium=None, updated="2026-09-29T10:00:00+00:00"):
    item = {
        "id": deal_id,
        "stageId": stage,
        NEW_POLICY_NUMBER_FIELD: number,
        "updatedTime": updated,
    }
    if premium:
        item[PREMIUM_PRICE_FIELD] = premium
    return item


def _client(*, full=(), changed=(), by_id=(), canceled_stages=("LOSE",)):
    client = MagicMock()
    client.webhook_url = WEBHOOK
    client.last_list_truncated = False
    client.sold_stage_ids.return_value = ["WON"]
    client.canceled_stage_ids.return_value = list(canceled_stages)
    client.enum_options.return_value = {}
    client.stage_options.return_value = {}
    client.contact_emails.return_value = {}
    client.user_names.return_value = {}
    client.user_emails.return_value = {}
    client.fetch_premium_deals.return_value = list(full)
    client.fetch_changed_deals.return_value = list(changed)
    client.fetch_deals_by_ids.return_value = list(by_id)
    return client


def _index(session, *rows):
    for deal_id, number in rows:
        session.add(
            BitrixDealIndex(
                deal_id=deal_id, policy_number_normalized=number, seen_at=datetime.utcnow()
            )
        )
    session.commit()


def _indexed(session) -> dict[str, str]:
    return {
        row.deal_id: row.policy_number_normalized for row in session.query(BitrixDealIndex).all()
    }


def _prior_sync(session, *, hours_ago=1, index_current=True, status=SUCCESS):
    run = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow() - timedelta(hours=hours_ago),
        finished_at=datetime.utcnow() - timedelta(hours=hours_ago),
        status=status,
        metadata_json={"kind": FULL, "index_current": index_current},
    )
    session.add(run)
    session.commit()
    return run


def _policy(session, number, *, baseline=False, updated_hours_ago=None):
    policy = Policy(policy_number=number, insured_name=f"{number} Insured")
    session.add(policy)
    session.commit()
    if baseline:
        seed_policy_master_term_and_baseline(session, policy)
        session.commit()
    if updated_hours_ago is not None:
        policy.updated_at = datetime.utcnow() - timedelta(hours=updated_hours_ago)
        session.commit()
    return policy


# -- full sync and the index ---------------------------------------------------


def test_full_sync_rebuilds_the_deal_index(mock_db_session):
    _index(mock_db_session, ("999", "GONE1"))
    client = _client(
        full=[_deal("10", "ab-1"), _deal("11", "CD 2"), {"id": "12", "stageId": "WON"}]
    )

    result = BitrixSyncService(mock_db_session).run_sync(client, skip_if_running=False)

    assert result.status == SUCCESS
    assert result.kind == FULL
    assert _indexed(mock_db_session) == {"10": "AB1", "11": "CD2"}
    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run.metadata_json["kind"] == FULL
    assert run.metadata_json["index_current"] is True


def test_capped_or_filtered_full_sync_leaves_the_index_alone(mock_db_session):
    _index(mock_db_session, ("999", "KEEP1"))
    client = _client(full=[_deal("10", "AB-1")])

    result = BitrixSyncService(mock_db_session).run_sync(
        client, max_records=1, skip_if_running=False
    )

    assert _indexed(mock_db_session) == {"999": "KEEP1"}
    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run.metadata_json["index_current"] is False


def test_truncated_full_listing_does_not_rebuild_the_index(mock_db_session):
    _index(mock_db_session, ("999", "KEEP1"))
    client = _client(full=[_deal("10", "AB-1")])
    client.last_list_truncated = True

    BitrixSyncService(mock_db_session).run_sync(client, skip_if_running=False)

    assert _indexed(mock_db_session) == {"999": "KEEP1"}


# -- the watermark -------------------------------------------------------------


def test_changed_since_needs_a_run_that_left_the_index_current(mock_db_session):
    service = BitrixSyncService(mock_db_session)
    assert service.changed_since() is None

    # Syncs from before the index existed do not count.
    _prior_sync(mock_db_session, hours_ago=1, index_current=False)
    mock_db_session.add(
        IntegrationSyncRun(
            integration=BITRIX_PREMIUM_INTEGRATION,
            started_at=datetime.utcnow(),
            status=SUCCESS,
            metadata_json=None,
        )
    )
    mock_db_session.commit()
    assert service.changed_since() is None

    good = _prior_sync(mock_db_session, hours_ago=3)
    _prior_sync(mock_db_session, hours_ago=0.5, index_current=True, status=FAILURE)
    assert service.changed_since() == good.started_at - timedelta(minutes=10)


def test_changed_sync_without_a_watermark_runs_a_full_sync(mock_db_session):
    client = _client(full=[_deal("10", "AB-1")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert result.kind == FULL
    client.fetch_premium_deals.assert_called_once()
    client.fetch_changed_deals.assert_not_called()
    assert _indexed(mock_db_session) == {"10": "AB1"}


# -- changed-only sync ---------------------------------------------------------


def test_changed_sync_links_and_applies_a_unique_changed_deal(mock_db_session):
    prior = _prior_sync(mock_db_session)
    policy = _policy(mock_db_session, "CH-1", baseline=True)
    client = _client(changed=[_deal("20", "CH-1", premium="120|USD")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert result.status == SUCCESS
    assert result.kind == CHANGED
    since = (prior.started_at - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    client.fetch_changed_deals.assert_called_once_with(since)
    client.fetch_premium_deals.assert_not_called()
    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id == "20"
    assert policy.premium == "$120.00"
    assert _indexed(mock_db_session) == {"20": "CH1"}
    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run.metadata_json["kind"] == CHANGED
    assert run.metadata_json["index_current"] is True
    assert run.metadata_json["since"]


def test_changed_sync_does_not_link_when_the_index_has_a_sibling_deal(mock_db_session):
    _prior_sync(mock_db_session)
    # Deal 7 did not change, but it carries the same number in another format.
    _index(mock_db_session, ("7", "CH2"))
    policy = _policy(mock_db_session, "CH-2", baseline=True)
    client = _client(changed=[_deal("21", "CH 2", premium="90|USD")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    mock_db_session.refresh(policy)
    assert result.needs_review == 1
    assert policy.bitrix_deal_id is None
    assert policy.premium in (None, "")
    assert _indexed(mock_db_session) == {"7": "CH2", "21": "CH2"}


def test_changed_sync_drops_deals_that_left_the_sold_stages(mock_db_session):
    _prior_sync(mock_db_session)
    _index(mock_db_session, ("30", "OUT1"), ("31", "STAY1"))
    client = _client(changed=[_deal("30", "OUT-1", stage="NEW")])

    BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert _indexed(mock_db_session) == {"31": "STAY1"}


def test_changed_sync_drops_a_deal_whose_number_was_cleared(mock_db_session):
    _prior_sync(mock_db_session)
    _index(mock_db_session, ("32", "GONE2"), ("33", "GONE2"))
    policy = _policy(mock_db_session, "GONE-2", baseline=True)
    # Deal 32 lost its number; deal 33 changed and is now the only one.
    client = _client(
        changed=[{"id": "32", "stageId": "WON"}, _deal("33", "GONE-2", premium="40|USD")]
    )

    BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert _indexed(mock_db_session) == {"33": "GONE2"}
    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id == "33"


def test_deals_a_run_could_not_apply_are_read_again(mock_db_session):
    run = _prior_sync(mock_db_session)
    run.metadata_json = {"kind": CHANGED, "index_current": True, "retry_deal_ids": ["80"]}
    mock_db_session.commit()
    _index(mock_db_session, ("80", "RT1"))
    policy = _policy(mock_db_session, "RT-1", baseline=True, updated_hours_ago=48)
    client = _client(by_id=[_deal("80", "RT-1", premium="55|USD")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    client.fetch_deals_by_ids.assert_called_once_with(["80"])
    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id == "80"
    assert policy.premium == "$55.00"
    latest = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert latest.metadata_json["retry_deal_ids"] == []


def test_a_stale_match_is_kept_for_the_next_run(mock_db_session):
    from integrations.bitrix.premium_import import (
        BitrixPremiumImportService,
        records_from_items,
    )

    policy = _policy(mock_db_session, "ST-1", baseline=True)
    service = BitrixPremiumImportService(mock_db_session)
    records = records_from_items(_client(), [_deal("90", "ST-1", premium="70|USD")])
    matches = service.preview(records)
    policy.insured_name = "Edited meanwhile"
    mock_db_session.commit()

    result = service.apply_auto_matches(matches)

    assert result.retry_deal_ids == ("90",)


def test_a_run_with_too_many_failures_does_not_move_the_window(mock_db_session):
    older = _prior_sync(mock_db_session, hours_ago=3)
    overflow = _prior_sync(mock_db_session, hours_ago=1)
    overflow.metadata_json = {
        "kind": FULL,
        "index_current": True,
        "retry_deal_ids": [str(n) for n in range(200)],
        "retry_overflow": True,
    }
    mock_db_session.commit()

    assert BitrixSyncService(mock_db_session).changed_since() == older.started_at - timedelta(
        minutes=10
    )


def test_changed_sync_matches_a_new_policy_to_an_unchanged_deal(mock_db_session):
    _prior_sync(mock_db_session, hours_ago=2)
    _index(mock_db_session, ("40", "NEW9"), ("41", "OTHER1"))
    # Saved here after the last sync, with no deal yet.
    policy = _policy(mock_db_session, "NEW-9")
    # An old unlinked policy is not looked up again.
    _policy(mock_db_session, "OTHER-1", updated_hours_ago=48)
    client = _client(by_id=[_deal("40", "NEW-9")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert result.status == SUCCESS
    client.fetch_deals_by_ids.assert_called_once_with(["40"])
    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id == "40"


def test_incomplete_changed_listing_links_nothing_and_keeps_the_watermark(mock_db_session):
    prior = _prior_sync(mock_db_session)
    policy = _policy(mock_db_session, "CH-3", baseline=True)
    client = _client(changed=[_deal("50", "CH-3", premium="10|USD")])
    client.last_list_truncated = True
    service = BitrixSyncService(mock_db_session)

    result = service.run_changed_sync(client, skip_if_running=False)

    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id is None
    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run.metadata_json["index_current"] is False
    assert service.changed_since() == prior.started_at - timedelta(minutes=10)


def test_changed_sync_failure_is_recorded(mock_db_session):
    _prior_sync(mock_db_session)
    client = _client()
    client.fetch_changed_deals.side_effect = RuntimeError("Bitrix down")

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert result.status == FAILURE
    assert result.kind == CHANGED
    run = mock_db_session.get(IntegrationSyncRun, result.run_id)
    assert run.status == FAILURE


def test_a_later_sync_covers_an_after_save_request(mock_db_session):
    requested = datetime.utcnow() - timedelta(minutes=2)
    _prior_sync(mock_db_session, hours_ago=1 / 60)
    client = _client()

    result = BitrixSyncService(mock_db_session).run_changed_sync(
        client, skip_if_running=False, requested_at=requested
    )

    assert result.status == SKIPPED
    client.fetch_changed_deals.assert_not_called()


def test_a_running_sync_blocks_until_it_is_stale(mock_db_session):
    service = BitrixSyncService(mock_db_session)
    run = IntegrationSyncRun(
        integration=BITRIX_PREMIUM_INTEGRATION,
        started_at=datetime.utcnow() - timedelta(minutes=20),
        status=RUNNING,
    )
    mock_db_session.add(run)
    mock_db_session.commit()
    assert service.has_active_run() is True

    run.started_at = datetime.utcnow() - timedelta(minutes=31)
    mock_db_session.commit()
    assert service.reconcile_stale_runs() == 1
    assert service.has_active_run() is False


# -- cancellation alerts -------------------------------------------------------


def test_changed_sync_alerts_on_a_newly_canceled_deal_once(mock_db_session):
    _prior_sync(mock_db_session)
    admin = AppUser(email="admin@example.com", role="admin", status="approved")
    mock_db_session.add(admin)
    mock_db_session.commit()
    policy = _policy(mock_db_session, "CX-1")
    client = _client(
        changed=[_deal("60", "CX-1", stage="LOSE"), _deal("61", "NOPE-1", stage="LOSE")]
    )
    service = BitrixSyncService(mock_db_session)

    first = service.run_changed_sync(client, skip_if_running=False)
    second = service.run_changed_sync(client, skip_if_running=False)

    assert first.canceled_alerts == 1
    assert second.canceled_alerts == 0
    rows = mock_db_session.query(Notification).all()
    assert len(rows) == 1
    assert rows[0].recipient_user_id == admin.id
    assert rows[0].kind == "policy.bitrix_canceled"
    assert rows[0].link_path == f"/database/policies/{policy.id}"
    assert "CX-1" in rows[0].title
    # Nothing was canceled here.
    mock_db_session.refresh(policy)
    assert resolve_policy_status(policy) != "canceled"


def test_no_alert_for_a_policy_already_canceled_here(mock_db_session):
    from core.application.policy_cancellations import PolicyCancellationService

    _prior_sync(mock_db_session)
    mock_db_session.add(AppUser(email="admin@example.com", role="admin", status="approved"))
    policy = _policy(mock_db_session, "CX-2")
    PolicyCancellationService(mock_db_session).cancel(
        policy_id=policy.id,
        tenant_id=1,
        reason_code="non_payment",
        effective_date=date(2026, 9, 1),
        comment="Carrier notice.",
        expected_version=int(policy.version),
        idempotency_key="cx-2",
        source="manual",
        actor_user_id=None,
    )
    mock_db_session.commit()
    client = _client(changed=[_deal("62", "CX-2", stage="LOSE")])

    result = BitrixSyncService(mock_db_session).run_changed_sync(client, skip_if_running=False)

    assert result.canceled_alerts == 0
    assert mock_db_session.query(Notification).count() == 0


# -- scheduling and the after-save trigger ------------------------------------


def test_beat_schedule_has_the_bitrix_syncs(monkeypatch):
    from celery.schedules import crontab

    from worker.celery_app import _beat_schedule

    schedule = _beat_schedule()
    assert schedule["bitrix-sync-changed"]["task"] == "bitrix.sync_changed"
    assert schedule["bitrix-sync-changed"]["schedule"] == 3600.0
    assert schedule["bitrix-sync-full"]["task"] == "bitrix.sync_full"
    assert schedule["bitrix-sync-full"]["schedule"] == crontab(minute=15, hour=3)

    monkeypatch.setenv("BITRIX_CHANGED_SYNC_MINUTES", "15")
    monkeypatch.setenv("BITRIX_FULL_SYNC_HOUR", "0")
    schedule = _beat_schedule()
    assert schedule["bitrix-sync-changed"]["schedule"] == 900.0
    assert schedule["bitrix-sync-full"]["schedule"] == crontab(minute=15, hour=0)

    monkeypatch.setenv("BITRIX_FULL_SYNC_HOUR", "24")
    assert _beat_schedule()["bitrix-sync-full"]["schedule"] == crontab(minute=15, hour=3)


def test_sync_tasks_do_nothing_without_bitrix(monkeypatch, tmp_path):
    from core.database import init_db
    from core.platform.config import RuntimeSettings
    from core.platform.runtime import AppRuntime
    from worker.tasks import sync_bitrix_changed, sync_bitrix_full

    engine = init_db(str(tmp_path / "bitrix-tasks.db"))
    runtime = AppRuntime(engine=engine, settings=RuntimeSettings(bitrix_webhook_url=""))
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)

    assert sync_bitrix_changed() == {"status": "not_configured"}
    assert sync_bitrix_full() == {"status": "not_configured"}


def test_changed_task_logs_counts_only(monkeypatch, tmp_path):
    from core.application.bitrix_sync import BitrixSyncResult
    from worker import tasks

    seen = {}

    def fake_run(runtime, engine, *, requested_at=None):
        seen["requested_at"] = requested_at
        return BitrixSyncResult(
            run_id=5,
            status=SUCCESS,
            fetched=3,
            auto_matched=1,
            updated=1,
            unchanged=0,
            skipped_protected=0,
            protected_mismatch=0,
            metadata_updated=0,
            needs_review=0,
            no_match=2,
            failed=0,
            messages=["Policy id 9 changed since the match"],
            kind=CHANGED,
            canceled_alerts=1,
        )

    runtime = MagicMock()
    monkeypatch.setattr("core.platform.runtime.AppRuntime", lambda: runtime)
    monkeypatch.setattr("core.platform.bitrix_scheduler.run_bitrix_changed_sync", fake_run)

    payload = tasks.sync_bitrix_changed(requested_at="2026-09-29T10:00:00")

    assert seen["requested_at"] == datetime(2026, 9, 29, 10, 0)
    assert payload["kind"] == CHANGED
    assert payload["canceled_alerts"] == 1
    assert "messages" not in payload


def test_after_save_trigger_queues_only_with_celery_and_bitrix(monkeypatch):
    from core.application.job_dispatch import CeleryJobDispatcher, InlineJobDispatcher
    from core.platform import bitrix_scheduler
    from core.platform.config import RuntimeSettings
    from worker.tasks import sync_bitrix_changed

    calls = []
    monkeypatch.setattr(sync_bitrix_changed, "apply_async", lambda **kwargs: calls.append(kwargs))
    runtime = MagicMock()
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)

    runtime.settings = RuntimeSettings(bitrix_webhook_url="")
    runtime.job_dispatcher.return_value = CeleryJobDispatcher(engine=None)
    assert bitrix_scheduler.queue_changed_sync_after_save(runtime) is False

    runtime.settings = RuntimeSettings(bitrix_webhook_url=WEBHOOK)
    runtime.job_dispatcher.return_value = InlineJobDispatcher(drainer=None)
    assert bitrix_scheduler.queue_changed_sync_after_save(runtime) is False
    assert calls == []

    runtime.job_dispatcher.return_value = CeleryJobDispatcher(engine=None)
    assert bitrix_scheduler.queue_changed_sync_after_save(runtime) is True
    assert calls[0]["countdown"] == bitrix_scheduler.AFTER_SAVE_DELAY_SECONDS
    assert calls[0]["retry"] is False
    assert datetime.fromisoformat(calls[0]["kwargs"]["requested_at"])


def test_after_save_trigger_swallows_a_broker_failure(monkeypatch):
    from core.application.job_dispatch import CeleryJobDispatcher
    from core.platform import bitrix_scheduler
    from core.platform.config import RuntimeSettings
    from worker.tasks import sync_bitrix_changed

    def broken(**kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(sync_bitrix_changed, "apply_async", broken)
    runtime = MagicMock()
    runtime.settings = RuntimeSettings(bitrix_webhook_url=WEBHOOK)
    runtime.job_dispatcher.return_value = CeleryJobDispatcher(engine=None)

    assert bitrix_scheduler.queue_changed_sync_after_save(runtime) is False


def test_header_names_the_last_run_kind(mock_db_session):
    from core.platform.config import RuntimeSettings
    from web.presenters.bitrix import present_bitrix_sync_status

    service = BitrixSyncService(mock_db_session)
    assert service.latest_run_summary().as_display()["kind"] == ""

    run = _prior_sync(mock_db_session, hours_ago=0)
    run.metadata_json = {"kind": CHANGED, "index_current": True}
    mock_db_session.commit()
    view = present_bitrix_sync_status(RuntimeSettings(), service.latest_run_summary())
    assert view.kind == "Changes only"


def test_a_sync_that_finds_nothing_new_writes_nothing(mock_db_session):
    from core.database import AuditEvent, ExternalPremiumSnapshot

    policy = _policy(mock_db_session, "NOOP-1", baseline=True)
    link_only = _policy(mock_db_session, "NOOP-2")
    deals = [_deal("70", "NOOP-1", premium="300|USD"), _deal("71", "NOOP-2")]
    service = BitrixSyncService(mock_db_session)

    first = service.run_sync(_client(full=deals), skip_if_running=False)
    mock_db_session.refresh(policy)
    mock_db_session.refresh(link_only)
    assert first.updated == 1
    assert (policy.bitrix_deal_id, link_only.bitrix_deal_id) == ("70", "71")
    before = {
        "versions": (policy.version, link_only.version),
        "updated": (policy.updated_at, link_only.updated_at),
        "synced": (policy.premium_synced_at, link_only.premium_synced_at),
        "policy_audits": mock_db_session.query(AuditEvent).filter_by(object_type="policy").count(),
        "snapshots": mock_db_session.query(ExternalPremiumSnapshot).count(),
    }

    second = service.run_sync(_client(full=deals), skip_if_running=False)

    mock_db_session.refresh(policy)
    mock_db_session.refresh(link_only)
    assert (second.updated, second.metadata_updated) == (0, 0)
    assert second.unchanged == 2
    assert (policy.version, link_only.version) == before["versions"]
    assert (policy.updated_at, link_only.updated_at) == before["updated"]
    assert (policy.premium_synced_at, link_only.premium_synced_at) == before["synced"]
    assert mock_db_session.query(ExternalPremiumSnapshot).count() == before["snapshots"]
    assert (
        mock_db_session.query(AuditEvent).filter_by(object_type="policy").count()
        == before["policy_audits"]
    )


def test_a_changed_bitrix_premium_is_recorded_once(mock_db_session):
    from core.database import ExternalPremiumSnapshot

    policy = _policy(mock_db_session, "SNAP-1", baseline=True)
    service = BitrixSyncService(mock_db_session)
    service.run_sync(
        _client(full=[_deal("72", "SNAP-1", premium="100|USD")]), skip_if_running=False
    )
    mock_db_session.refresh(policy)
    first_synced = policy.premium_synced_at

    service.run_sync(
        _client(full=[_deal("72", "SNAP-1", premium="100|USD")]), skip_if_running=False
    )
    service.run_sync(
        _client(full=[_deal("72", "SNAP-1", premium="150|USD")]), skip_if_running=False
    )

    mock_db_session.refresh(policy)
    premiums = [
        row.premium
        for row in mock_db_session.query(ExternalPremiumSnapshot).order_by(
            ExternalPremiumSnapshot.id
        )
    ]
    assert premiums == ["$100.00", "$150.00"]
    assert policy.premium == "$150.00"
    assert policy.premium_synced_at > first_synced


def test_applying_a_premium_the_cache_already_holds_moves_the_bitrix_stamp(mock_db_session):
    policy = _policy(mock_db_session, "RESTORE-1", baseline=True)
    # Linked earlier and the cache already holds the incoming premium, but the
    # policy's own premium is blank, so this sync applies it.
    old_stamp = datetime(2026, 1, 1, 12, 0)
    policy.bitrix_deal_id = "73"
    policy.premium_match_status = "auto_match"
    policy.bitrix_premium = "$200.00"
    policy.bitrix_premium_amount = "200"
    policy.bitrix_premium_currency = "USD"
    policy.premium_synced_at = old_stamp
    mock_db_session.commit()

    result = BitrixSyncService(mock_db_session).run_sync(
        _client(full=[_deal("73", "RESTORE-1", premium="200|USD")]), skip_if_running=False
    )

    mock_db_session.refresh(policy)
    assert result.updated == 1
    assert policy.premium == "$200.00"
    assert policy.premium_synced_at > old_stamp


def test_a_note_in_the_bitrix_number_field_no_longer_blocks_the_match(mock_db_session):
    # The Roso Es LLC case: the number was right, a note followed it.
    policy = _policy(mock_db_session, "9300157018")
    deals = [
        _deal("35592", "9300157018 (switched over to Geico from FAO renewal)"),
        _deal("35593", "123456789 / 987654321"),
        _deal("35594", "CLEAN-1"),
    ]

    result = BitrixSyncService(mock_db_session).run_sync(_client(full=deals), skip_if_running=False)

    assert result.status == SUCCESS
    mock_db_session.refresh(policy)
    assert policy.bitrix_deal_id == "35592"
    rows = {row.deal_id: row for row in mock_db_session.query(BitrixDealIndex)}
    assert (rows["35592"].policy_number_normalized, rows["35592"].number_issue) == (
        "9300157018",
        "note",
    )
    assert rows["35592"].raw_policy_number.startswith("9300157018 (switched")
    assert (rows["35593"].policy_number_normalized, rows["35593"].number_issue) == (
        None,
        "unreadable",
    )
    assert (rows["35594"].policy_number_normalized, rows["35594"].number_issue) == (
        "CLEAN1",
        None,
    )

    issues = BitrixSyncService(mock_db_session).number_issues()
    assert [(item.deal_id, item.issue, item.read_as) for item in issues] == [
        ("35593", "unreadable", None),
        ("35592", "note", "9300157018"),
    ]
    assert issues[1].policy_id == policy.id


def test_a_changed_deal_whose_note_is_removed_leaves_the_list(mock_db_session):
    _prior_sync(mock_db_session)
    mock_db_session.add(
        BitrixDealIndex(
            deal_id="35592",
            policy_number_normalized="9300157018",
            raw_policy_number="9300157018 (switched carriers)",
            number_issue="note",
            seen_at=datetime.utcnow(),
        )
    )
    mock_db_session.commit()

    BitrixSyncService(mock_db_session).run_changed_sync(
        _client(changed=[_deal("35592", "9300157018")]), skip_if_running=False
    )

    row = mock_db_session.query(BitrixDealIndex).filter_by(deal_id="35592").one()
    assert (row.number_issue, row.raw_policy_number) == (None, "9300157018")
    assert BitrixSyncService(mock_db_session).number_issues() == []


def test_a_canceled_deal_with_a_note_still_finds_its_policy(mock_db_session):
    from core.application.policy_cancellations import PolicyCancellationService
    from integrations.bitrix.cancellation_import import BitrixCancellationImportService

    policy = _policy(mock_db_session, "CXN-10001")
    rows = BitrixCancellationImportService(
        mock_db_session, PolicyCancellationService(mock_db_session)
    ).not_yet_canceled(
        [{"id": "88", NEW_POLICY_NUMBER_FIELD: "CXN-10001 (insured asked to cancel)"}], tenant_id=1
    )

    assert [(row.deal_id, row.policy_id) for row in rows] == [("88", policy.id)]
