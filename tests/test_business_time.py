"""US Eastern business time: today, conversions, labels, and the late-evening edge."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from core import business_time
from core.application.policy_lifecycle import resolve_policy_status
from core.database import Policy

# 9:30 PM Eastern on Sep 29 is already Sep 30 in UTC (the servers' clock).
LATE_EVENING = datetime(2026, 9, 30, 1, 30, tzinfo=UTC).astimezone(business_time.EASTERN)


@pytest.fixture
def late_evening(monkeypatch):
    monkeypatch.setattr(business_time, "now", lambda: LATE_EVENING)
    return LATE_EVENING


def test_today_is_the_eastern_date(late_evening):
    assert business_time.today() == date(2026, 9, 29)


def test_stored_utc_converts_with_daylight_saving():
    summer = business_time.to_eastern(datetime(2026, 7, 1, 16, 0))
    winter = business_time.to_eastern(datetime(2026, 1, 15, 16, 0))

    assert (summer.hour, summer.tzname()) == (12, "EDT")
    assert (winter.hour, winter.tzname()) == (11, "EST")
    assert business_time.eastern_date(datetime(2026, 9, 30, 1, 30)) == date(2026, 9, 29)
    aware = datetime(2026, 9, 30, 1, 30, tzinfo=UTC)
    assert business_time.to_eastern(aware) == business_time.to_eastern(datetime(2026, 9, 30, 1, 30))


def test_format_datetime_labels_eastern_time():
    assert business_time.format_datetime(datetime(2026, 9, 29, 8, 15)) == (
        "Sep 29, 2026 · 04:15 AM ET"
    )
    assert business_time.format_datetime(None) == ""
    assert business_time.format_datetime(None, empty="—") == "—"
    assert business_time.format_datetime(datetime(2026, 9, 29, 8, 15), "%H:%M", label=False) == (
        "04:15"
    )


def test_start_of_day_is_eastern_midnight_in_utc():
    assert business_time.start_of_day_utc(date(2026, 9, 29)) == datetime(2026, 9, 29, 4, 0)
    assert business_time.start_of_day_utc(date(2026, 1, 15)) == datetime(2026, 1, 15, 5, 0)


def test_policy_expiring_today_is_still_active_late_in_the_evening(late_evening):
    policy = Policy(
        policy_number="ET-1",
        effective_date=date(2025, 9, 29),
        expiration_date=date(2026, 9, 29),
    )

    assert resolve_policy_status(policy) != "expired"


def test_worker_schedule_uses_eastern_clock_times():
    from worker.celery_app import celery_app

    assert celery_app.conf.timezone == "America/New_York"
    assert celery_app.conf.enable_utc is True


def test_audit_date_filter_uses_eastern_days(mock_db_session):
    from core.audit import AuditService
    from core.database import AuditEvent

    service = AuditService(mock_db_session)
    # 9:30 PM Eastern on Sep 29 (Sep 30 in UTC), and 10 PM Eastern on Sep 28.
    for when, action in (
        (datetime(2026, 9, 30, 1, 30), "evening.29"),
        (datetime(2026, 9, 29, 2, 0), "evening.28"),
    ):
        service.record(action, category="admin", outcome="success")
        event = mock_db_session.query(AuditEvent).filter_by(action=action).one()
        event.timestamp = when
    mock_db_session.commit()

    rows, total = service.query(start_date=date(2026, 9, 29), end_date=date(2026, 9, 29))

    assert total == 1
    assert rows[0].action == "evening.29"
    csv_text = service.export_sanitized(start_date=date(2026, 9, 29), end_date=date(2026, 9, 29))
    assert b"2026-09-29T21:30:00-04:00" in csv_text


def test_policy_history_shows_the_bitrix_sync_time_in_eastern():
    from web.presenters.history_display import history_minimal_value

    assert history_minimal_value("premium_synced_at", "2026-09-29T08:15:00") == (
        "Sep 29, 2026 · 04:15 AM ET"
    )
    assert history_minimal_value("premium_synced_at", datetime(2026, 1, 15, 17, 0)) == (
        "Jan 15, 2026 · 12:00 PM ET"
    )
    assert history_minimal_value("premium_synced_at", "not a time") == "not a time"


def test_assistant_tool_results_carry_eastern_times():
    from core.application.agent.executor import _json_default

    assert _json_default(datetime(2026, 9, 29, 8, 15)) == "2026-09-29T04:15:00-04:00"
    assert _json_default(date(2026, 9, 29)) == "2026-09-29"


def test_telemetry_rows_are_shown_in_eastern():
    from dataclasses import dataclass

    from web.presenters.telemetry import _eastern_rows

    @dataclass(frozen=True)
    class Row:
        timestamp: datetime
        event: str

    (row,) = _eastern_rows([Row(datetime(2026, 9, 29, 8, 15), "x")])
    assert row.timestamp.strftime("%b %d · %I:%M %p") == "Sep 29 · 04:15 AM"
