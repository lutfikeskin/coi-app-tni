from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import core.platform.bitrix_scheduler as bitrix_scheduler


def test_bitrix_scheduler_runs_sync_before_first_sleep(monkeypatch):
    monkeypatch.setattr(bitrix_scheduler, "_SCHEDULER_STARTED", False)
    monkeypatch.setattr(
        bitrix_scheduler,
        "resolve_bitrix_webhook_url",
        lambda settings: "https://example.bitrix24.com/rest/1/token/",
    )

    order: list[str] = []

    def fake_sync(app_runtime, db_engine):
        order.append("sync")

    def fake_sleep(seconds):
        order.append("sleep")
        raise StopIteration

    monkeypatch.setattr(bitrix_scheduler, "_run_sync_cycle", fake_sync)
    monkeypatch.setattr(bitrix_scheduler.time, "sleep", fake_sleep)

    captured_target = []

    class FakeThread:
        def start(self):
            return None

    def fake_thread(*, target, name, daemon):
        captured_target.append(target)
        return FakeThread()

    monkeypatch.setattr(bitrix_scheduler.threading, "Thread", fake_thread)

    app_runtime = MagicMock()
    app_runtime.settings.bitrix_auto_sync = True
    app_runtime.settings.bitrix_sync_interval_hours = 6

    bitrix_scheduler.start_bitrix_scheduler(app_runtime, MagicMock())

    assert captured_target, "scheduler thread target was not registered"
    with pytest.raises(StopIteration):
        captured_target[0]()

    assert order == ["sync", "sleep"]
