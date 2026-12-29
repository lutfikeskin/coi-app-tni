"""The library's hook protocols and their in-process defaults (Milestone 3a)."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import sys
import time
from datetime import date

import pytest

from policyextract.hooks import (
    DEFAULT_CACHE_TTL_HOURS,
    FileResultCache,
    InMemoryBudgetMeter,
    NullObserver,
    ResultCache,
    RunInfo,
    RunObserver,
    UnlimitedUsageMeter,
    UsageMeter,
    token_cost_usd,
)
from policyextract.providers import TokenUsage

_PRICING = {"model-a": {"input": 0.001, "output": 0.002, "cached_input": 0.0001}}


def _settle(meter, reservation, *, status="success", usage=None, model="model-a") -> None:
    meter.settle(
        reservation,
        model=model,
        usage=usage,
        request_type="extraction",
        correlation_id="corr-1",
        status=status,
    )


def _reserve(meter, model="model-a"):
    return meter.reserve(model=model, request_type="extraction", correlation_id="corr-1")


# --- protocols ----------------------------------------------------------------------


def test_defaults_implement_their_protocols(tmp_path) -> None:
    assert isinstance(UnlimitedUsageMeter(), UsageMeter)
    assert isinstance(InMemoryBudgetMeter(1.0, 0.05), UsageMeter)
    assert isinstance(NullObserver(), RunObserver)
    assert isinstance(FileResultCache(tmp_path / "cache"), ResultCache)


# --- UnlimitedUsageMeter -------------------------------------------------------------


def test_unlimited_meter_reserves_every_call_and_records_nothing() -> None:
    meter = UnlimitedUsageMeter()
    reservations = [_reserve(meter) for _ in range(1000)]
    assert all(item is not None for item in reservations)
    assert _settle(meter, reservations[0], usage=TokenUsage(10, 5, 0, 15)) is None
    assert meter.release(reservations[1]) is None
    assert meter.pricing("model-a") == {"input": 0.0, "output": 0.0}


def test_unlimited_meter_reports_the_pricing_it_was_given() -> None:
    meter = UnlimitedUsageMeter(pricing={**_PRICING, "default": {"input": 1.0, "output": 2.0}})
    assert meter.pricing("model-a") == _PRICING["model-a"]
    assert meter.pricing("other") == {"input": 1.0, "output": 2.0}


def test_library_meters_record_nothing_for_a_refused_call() -> None:
    # Milestone 3c: a provider reports a refused call through ``refused``; the
    # in-process meters keep no records, so it changes nothing.
    assert "refused" in dir(UsageMeter)
    unlimited = UnlimitedUsageMeter()
    budget = InMemoryBudgetMeter(daily_limit_usd=0.05, cost_per_call_usd=0.05)
    held = _reserve(budget)
    for meter in (unlimited, budget):
        assert (
            meter.refused(
                model="model-a",
                request_type="extraction",
                correlation_id="corr-1",
                message="STOPS: synthetic refusal",
            )
            is None
        )
    assert budget.spent_usd == 0.0
    assert _reserve(budget) is None
    budget.release(held)
    assert _reserve(budget) is not None


# --- InMemoryBudgetMeter -------------------------------------------------------------


def test_in_memory_budget_refuses_the_call_after_the_limit() -> None:
    meter = InMemoryBudgetMeter(daily_limit_usd=0.10, cost_per_call_usd=0.05)
    first = _reserve(meter)
    second = _reserve(meter)
    assert first is not None and second is not None
    # Open reservations count against the limit: 0.05 + 0.05 reaches 0.10.
    assert _reserve(meter) is None

    # A released reservation gives its amount back.
    meter.release(second)
    third = _reserve(meter)
    assert third is not None

    # Settled successes without a known price cost the reserved amount.
    _settle(meter, first)
    _settle(meter, third)
    assert meter.spent_usd == pytest.approx(0.10)
    assert _reserve(meter) is None


def test_in_memory_budget_failures_cost_nothing() -> None:
    meter = InMemoryBudgetMeter(daily_limit_usd=0.05, cost_per_call_usd=0.05)
    reservation = _reserve(meter)
    assert _reserve(meter) is None
    _settle(meter, reservation, status="failure")
    assert meter.spent_usd == 0.0
    assert _reserve(meter) is not None


def test_in_memory_budget_prices_settled_tokens_when_it_knows_the_model() -> None:
    meter = InMemoryBudgetMeter(daily_limit_usd=1.0, cost_per_call_usd=0.5, pricing=_PRICING)
    usage = TokenUsage(input_tokens=100, output_tokens=50, cached_input_tokens=40)
    _settle(meter, _reserve(meter), usage=usage)
    # 60 fresh * 0.001 + 40 cached * 0.0001 + 50 out * 0.002
    assert meter.spent_usd == pytest.approx(0.06 + 0.004 + 0.1)
    assert meter.pricing("model-a") == _PRICING["model-a"]


def test_in_memory_budget_resets_when_the_day_changes() -> None:
    today = {"value": date(2026, 12, 1)}
    meter = InMemoryBudgetMeter(0.05, 0.05, today=lambda: today["value"])
    yesterday_call = _reserve(meter)
    assert _reserve(meter) is None

    today["value"] = date(2026, 12, 2)
    assert meter.spent_usd == 0.0
    fresh = _reserve(meter)
    assert fresh is not None
    # Settling yesterday's call does not charge today's budget.
    _settle(meter, yesterday_call)
    assert meter.spent_usd == 0.0
    assert _reserve(meter) is None


def test_token_cost_charges_cached_prompt_tokens_at_the_cached_rate() -> None:
    pricing = _PRICING["model-a"]
    assert token_cost_usd(pricing, None) == 0.0
    assert token_cost_usd(pricing, TokenUsage(10, 0, 0, 10)) == pytest.approx(0.01)
    assert token_cost_usd({"input": 0.5, "output": 1.0}, TokenUsage(4, 1, 2, 5)) == 3.0
    # More cached than prompt tokens: only the prompt tokens are charged, all cached.
    assert token_cost_usd(pricing, TokenUsage(10, 0, 30, 10)) == pytest.approx(0.001)


# --- NullObserver and RunInfo ------------------------------------------------------------


def _run_info(**overrides) -> RunInfo:
    values = {
        "correlation_id": "extract_abc",
        "file_sha256": "ab" * 32,
        "user_product": "commercial_auto",
        "user_document_type": None,
        "contract_fingerprint": "75db43f33b818935",
        "actor_ref": "7",
    }
    values.update(overrides)
    return RunInfo(**values)


def test_null_observer_accepts_every_call_and_records_nothing() -> None:
    observer = NullObserver()
    run = observer.run_started(_run_info())
    assert observer.run_reference(run) is None
    assert observer.step(run, "validated", "success") is None
    assert observer.step(run, "cache_lookup", "miss", metadata={"source": "auto"}) is None
    assert observer.event(run, "extraction_started", status="started", metadata={}) is None
    assert observer.run_finished(run, "success", usage={}, summary={}) is None
    assert observer.run_failed(run, "parse_error", None) is None


def test_run_info_is_frozen_and_shortens_the_document_hash() -> None:
    info = _run_info()
    with pytest.raises(dataclasses.FrozenInstanceError):
        info.correlation_id = "other"  # type: ignore[misc]
    assert info.file_sha256_short == "ab" * 6
    assert _run_info(actor_ref=None).actor_ref is None


# --- FileResultCache -----------------------------------------------------------------


def _age(path, *, hours: float) -> None:
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


def test_file_cache_creates_its_directory_and_index(tmp_path) -> None:
    directory = tmp_path / "nested" / "cache"
    cache = FileResultCache(directory)
    assert cache.directory == str(directory)
    assert cache.ttl_seconds == DEFAULT_CACHE_TTL_HOURS * 3600 == 24 * 3600
    assert json.loads((directory / "index.json").read_text(encoding="utf-8")) == {}
    if sys.platform != "win32":
        assert (directory.stat().st_mode & 0o777) == 0o700


def test_file_cache_round_trips_values(tmp_path) -> None:
    cache = FileResultCache(tmp_path / "cache")
    value = {"policy": {"policy_number": "SYNTH-1"}, "vehicles": [{"year": 2020}]}
    assert cache.get("key-1") is None
    cache.put("key-1", value)
    assert cache.get("key-1") == value
    assert (tmp_path / "cache" / "key-1.json").is_file()
    # The write is atomic: no temporary file is left behind.
    assert not [p for p in (tmp_path / "cache").iterdir() if p.name.startswith(".tmp_extract_")]


def test_file_cache_expires_old_entries_and_deletes_them(tmp_path) -> None:
    cache = FileResultCache(tmp_path / "cache", ttl_hours=1)
    cache.put("fresh", {"ok": True})
    cache.put("stale", {"ok": False})
    _age(tmp_path / "cache" / "stale.json", hours=2)
    assert cache.get("fresh") == {"ok": True}
    assert cache.get("stale") is None
    assert not (tmp_path / "cache" / "stale.json").exists()


def test_file_cache_purges_stale_results_and_temp_files_only(tmp_path) -> None:
    cache = FileResultCache(tmp_path / "cache", ttl_hours=1)
    cache.put("fresh", {"ok": True})
    cache.put("stale", {"ok": True})
    root = tmp_path / "cache"
    stale_tmp = root / ".tmp_extract_leftover.json"
    unrelated = root / "notes.txt"
    for path in (stale_tmp, unrelated):
        path.write_text("{}", encoding="utf-8")
    for path in (root / "stale.json", stale_tmp, unrelated, root / "index.json"):
        _age(path, hours=2)

    assert cache.purge_expired() == 2
    assert sorted(p.name for p in root.iterdir() if p.name != "index.json.lock") == [
        "fresh.json",
        "index.json",
        "notes.txt",
    ]
    assert cache.purge_expired() == 0


def test_file_cache_logs_through_the_library_logger(tmp_path, caplog) -> None:
    cache = FileResultCache(tmp_path / "cache")
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        cache.put("key-2", {"ok": True})
        cache.get("key-2")
        cache.put("key-3", {"bad": object()})
    library = [(r.name, r.levelname, r.getMessage()) for r in caplog.records]
    assert ("policyextract", "DEBUG", "CACHE SAVED: key-2") in library
    assert ("policyextract", "INFO", "CACHE HIT: key-2") in library
    assert any(
        name == "policyextract" and level == "ERROR" and message.startswith("Cache Write Error: ")
        for name, level, message in library
    )
    assert cache.get("key-3") is None


def test_file_cache_failed_put_leaves_no_temp_file(tmp_path) -> None:
    directory = tmp_path / "cache"
    cache = FileResultCache(directory)
    cache.put("key-4", {"bad": object()})
    assert sorted(name for name in os.listdir(directory) if name != "index.json.lock") == [
        "index.json"
    ]
    assert not any(name.startswith(".tmp_extract_") for name in os.listdir(directory))


def test_file_cache_corrupt_entry_is_a_logged_miss(tmp_path, caplog) -> None:
    directory = tmp_path / "cache"
    cache = FileResultCache(directory)
    (directory / "key-5.json").write_text("{corrupt", encoding="utf-8")
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        assert cache.get("key-5") is None
    errors = [
        record.getMessage()
        for record in caplog.records
        if record.name == "policyextract" and record.levelname == "ERROR"
    ]
    assert len(errors) == 1 and errors[0].startswith("Cache Read Error: ")
