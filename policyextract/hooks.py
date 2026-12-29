"""Host hooks: usage metering, run observation and result caching.

The library performs no persistence and no budgeting of its own. A host passes
objects that implement these protocols; the defaults below keep everything in the
process (no budget limit, no observer, and no cache unless the host builds one).

Every metadata mapping the library passes to a hook holds bounded, non-sensitive
values only: counts, codes, statuses, hashes and durations, never document text,
policy numbers, VINs or names.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol, runtime_checkable

from filelock import FileLock

from policyextract._logging import logger
from policyextract.providers.base import TokenUsage

__all__ = [
    "DEFAULT_CACHE_TTL_HOURS",
    "FileResultCache",
    "InMemoryBudgetMeter",
    "NullObserver",
    "ResultCache",
    "RunInfo",
    "RunObserver",
    "UnlimitedUsageMeter",
    "UsageMeter",
    "token_cost_usd",
]

# Pricing entries are USD per token under the keys "input", "output" and, optionally,
# "cached_input" (charged instead of "input" for cached prompt tokens).
Pricing = Mapping[str, float]
_ZERO_PRICING: Pricing = {"input": 0.0, "output": 0.0}


def token_cost_usd(pricing: Pricing, usage: TokenUsage | None) -> float:
    """Cost of one call's tokens; cached prompt tokens use ``cached_input`` and thinking tokens use ``output``."""
    if usage is None:
        return 0.0
    input_tokens = usage.input_tokens
    cached_input = min(input_tokens, usage.cached_input_tokens)
    fresh_input = max(0, input_tokens - usage.cached_input_tokens)
    thoughts_tokens = max(0, getattr(usage, "thoughts_tokens", 0) or 0)
    billable_output = usage.output_tokens + thoughts_tokens
    return (
        fresh_input * pricing["input"]
        + cached_input * pricing.get("cached_input", pricing["input"])
        + billable_output * pricing["output"]
    )


# --- usage metering -----------------------------------------------------------------


@runtime_checkable
class UsageMeter(Protocol):
    """Budget and usage accounting around each provider call.

    ``reserve`` runs before the call; None means the budget is spent and nothing may
    be sent, and the provider then reports the refused call through ``refused``.
    Every reservation is either settled with the call's outcome or released when no
    billable work happened.

    ``refused`` was added in Milestone 3c and is optional: a provider calls it only
    when the meter has it, so a meter with the first four methods still refuses
    (and is then not an instance of this protocol at runtime).
    """

    def reserve(
        self, *, model: str, request_type: str, correlation_id: str | None
    ) -> object | None: ...

    def settle(
        self,
        reservation: object,
        *,
        model: str,
        usage: TokenUsage | None,
        request_type: str,
        correlation_id: str | None,
        status: str,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ) -> None: ...

    def release(self, reservation: object) -> None: ...

    def refused(
        self, *, model: str, request_type: str, correlation_id: str | None, message: str
    ) -> None:
        """Record a call ``reserve`` refused; ``message`` is what the caller raises."""
        ...

    def pricing(self, model: str) -> Pricing:
        """USD per token for ``model``, used to report a run's cost in its result."""
        ...


class UnlimitedUsageMeter:
    """Reserves every call and records nothing."""

    def __init__(self, *, pricing: Mapping[str, Pricing] | None = None) -> None:
        self._pricing = dict(pricing or {})

    def reserve(self, *, model: str, request_type: str, correlation_id: str | None) -> object:
        return object()

    def settle(
        self,
        reservation: object,
        *,
        model: str,
        usage: TokenUsage | None,
        request_type: str,
        correlation_id: str | None,
        status: str,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ) -> None:
        return None

    def release(self, reservation: object) -> None:
        return None

    def refused(
        self, *, model: str, request_type: str, correlation_id: str | None, message: str
    ) -> None:
        return None

    def pricing(self, model: str) -> Pricing:
        return _price_for(self._pricing, model)


def _price_for(table: Mapping[str, Pricing], model: str) -> Pricing:
    return table.get(model) or table.get("default") or _ZERO_PRICING


class _Reservation:
    __slots__ = ("cost_usd", "day")

    def __init__(self, cost_usd: float, day: date) -> None:
        self.cost_usd = cost_usd
        self.day = day


def _utc_today() -> date:
    return datetime.now(UTC).date()


class InMemoryBudgetMeter:
    """A per-process daily budget guard.

    Each reservation holds ``cost_per_call_usd`` until it is settled or released. A
    call is refused once the day's settled spend plus open reservations reaches
    ``daily_limit_usd``. A settled success costs its tokens at ``pricing`` when a
    price is known, otherwise the reserved amount; a settled failure costs nothing.
    Spend resets when ``today()`` (UTC by default) changes. Nothing is shared between
    processes; a host with several workers needs its own meter.
    """

    def __init__(
        self,
        daily_limit_usd: float,
        cost_per_call_usd: float,
        *,
        pricing: Mapping[str, Pricing] | None = None,
        today: Callable[[], date] = _utc_today,
    ) -> None:
        self.daily_limit_usd = float(daily_limit_usd)
        self.cost_per_call_usd = float(cost_per_call_usd)
        self._pricing = dict(pricing or {})
        self._today = today
        self._lock = threading.Lock()
        self._day: date | None = None
        self._spent_usd = 0.0
        self._open: set[_Reservation] = set()

    def _roll(self) -> date:
        day = self._today()
        if day != self._day:
            self._day = day
            self._spent_usd = 0.0
            self._open = {item for item in self._open if item.day == day}
        return day

    @property
    def spent_usd(self) -> float:
        """Settled spend for the current day."""
        with self._lock:
            self._roll()
            return self._spent_usd

    def reserve(
        self, *, model: str, request_type: str, correlation_id: str | None
    ) -> object | None:
        with self._lock:
            day = self._roll()
            committed = self._spent_usd + sum(item.cost_usd for item in self._open)
            if committed >= self.daily_limit_usd:
                return None
            reservation = _Reservation(self.cost_per_call_usd, day)
            self._open.add(reservation)
            return reservation

    def settle(
        self,
        reservation: object,
        *,
        model: str,
        usage: TokenUsage | None,
        request_type: str,
        correlation_id: str | None,
        status: str,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ) -> None:
        with self._lock:
            day = self._roll()
            if isinstance(reservation, _Reservation):
                self._open.discard(reservation)
            if status == "usage_unavailable":
                cost = (
                    reservation.cost_usd
                    if isinstance(reservation, _Reservation)
                    else self.cost_per_call_usd
                )
            elif status != "success":
                return
            elif model in self._pricing or "default" in self._pricing:
                cost = token_cost_usd(_price_for(self._pricing, model), usage)
            else:
                cost = self.cost_per_call_usd
            if not isinstance(reservation, _Reservation) or reservation.day == day:
                self._spent_usd += cost

    def release(self, reservation: object) -> None:
        with self._lock:
            if isinstance(reservation, _Reservation):
                self._open.discard(reservation)

    def refused(
        self, *, model: str, request_type: str, correlation_id: str | None, message: str
    ) -> None:
        return None

    def pricing(self, model: str) -> Pricing:
        return _price_for(self._pricing, model)


# --- run observation ----------------------------------------------------------------


@dataclass(frozen=True)
class RunInfo:
    """What an observer learns when a run starts. Never the document itself."""

    correlation_id: str
    # The document's SHA-256 hex digest; hosts use it to find earlier runs of the
    # same file. A digest, not content.
    file_sha256: str
    user_product: str | None
    user_document_type: str | None
    contract_fingerprint: str
    # Opaque host value, for example the application's user id as a string.
    actor_ref: str | None = None
    cache_version: str | None = None
    provider: str | None = None

    @property
    def file_sha256_short(self) -> str:
        """The first 12 hex characters, for events and logs."""
        return self.file_sha256[:12]


@runtime_checkable
class RunObserver(Protocol):
    """Run lifecycle and bounded events.

    ``run_started`` returns a handle the library passes back to every other method
    and never inspects. It must return a handle even when the host could not record
    the run, because events still follow. ``run_reference`` gives the host's id for
    the handle (or None), which the library copies into the result payload.
    """

    def run_started(self, info: RunInfo) -> object: ...

    def run_reference(self, run: object) -> int | str | None: ...

    def step(
        self,
        run: object,
        name: str,
        status: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        duration_ms: int | None = None,
    ) -> None: ...

    def event(
        self,
        run: object,
        name: str,
        *,
        status: str,
        level: str = "info",
        duration_ms: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        message: str | None = None,
    ) -> None: ...

    def run_finished(
        self,
        run: object,
        outcome: str,
        *,
        usage: Mapping[str, Any] | None,
        summary: Mapping[str, Any],
    ) -> None: ...

    def run_failed(
        self, run: object, error_class: str, usage: Mapping[str, Any] | None
    ) -> None: ...


class NullObserver:
    """Observes nothing."""

    def run_started(self, info: RunInfo) -> object:
        return None

    def run_reference(self, run: object) -> int | str | None:
        return None

    def step(
        self,
        run: object,
        name: str,
        status: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        duration_ms: int | None = None,
    ) -> None:
        return None

    def event(
        self,
        run: object,
        name: str,
        *,
        status: str,
        level: str = "info",
        duration_ms: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        message: str | None = None,
    ) -> None:
        return None

    def run_finished(
        self,
        run: object,
        outcome: str,
        *,
        usage: Mapping[str, Any] | None,
        summary: Mapping[str, Any],
    ) -> None:
        return None

    def run_failed(self, run: object, error_class: str, usage: Mapping[str, Any] | None) -> None:
        return None


# --- result caching -----------------------------------------------------------------


@runtime_checkable
class ResultCache(Protocol):
    """An optional store of finished results, keyed by the caller."""

    def get(self, key: str) -> dict | None: ...

    def put(self, key: str, value: dict) -> None: ...


# Cached results hold full extraction payloads. They are only an
# optimisation, so anything older than this is a miss and is deleted.
DEFAULT_CACHE_TTL_HOURS = 24.0
_TMP_PREFIX = ".tmp_extract_"


class FileResultCache:
    """JSON files in one owner-only directory, expired after ``ttl_hours``.

    The directory is created on construction with an empty ``index.json``. Writes
    go to a temporary file in the same directory, are flushed to disk and then
    renamed over the target, so a reader never sees a partial file. Keys must be
    safe file names; the caller builds them.
    """

    def __init__(
        self, directory: str | os.PathLike[str], ttl_hours: float = DEFAULT_CACHE_TTL_HOURS
    ) -> None:
        self.cache_dir = os.fspath(directory)
        self.index_file = os.path.join(self.cache_dir, "index.json")
        self._lock_file = f"{self.index_file}.lock"
        self._thread_lock = threading.Lock()
        self.ttl_seconds = ttl_hours * 3600.0
        self._ensure_cache_exists()

    @property
    def directory(self) -> str:
        return self.cache_dir

    def _ensure_cache_exists(self):
        if not os.path.exists(self.cache_dir):
            # Owner-only: the directory holds full extraction payloads.
            os.makedirs(self.cache_dir, mode=0o700, exist_ok=True)
        if not os.path.exists(self.index_file):
            self._atomic_write(self.index_file, {})

    def _is_expired(self, path: str, *, now: float | None = None) -> bool:
        age = (now if now is not None else time.time()) - os.path.getmtime(path)
        return age > self.ttl_seconds

    def purge_expired(self) -> int:
        """Delete cached results and leftover temp files older than the TTL."""
        removed = 0
        now = time.time()
        try:
            with self._thread_lock, self._lock():
                entries = list(os.scandir(self.cache_dir))
                for entry in entries:
                    name = entry.name
                    is_result = name.endswith(".json") and name != "index.json"
                    is_temp = name.startswith(_TMP_PREFIX)
                    if not (is_result or is_temp) or not entry.is_file():
                        continue
                    try:
                        if self._is_expired(entry.path, now=now):
                            os.unlink(entry.path)
                            removed += 1
                    except OSError as exc:
                        logger.warning("Cache purge skipped one file: %s", type(exc).__name__)
        except OSError as exc:
            logger.warning("Cache purge skipped: %s", type(exc).__name__)
            return 0
        if removed:
            logger.info("CACHE PURGED: %s expired files", removed)
        return removed

    def _lock(self):
        return FileLock(self._lock_file, timeout=5)

    @staticmethod
    def _atomic_write(path: str, data: dict) -> None:
        directory = os.path.dirname(path) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".tmp_extract_", suffix=".json", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

    def _read_index(self) -> dict:
        try:
            with open(self.index_file, "r", encoding="utf-8") as handle:
                value = json.load(handle)
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Gemini cache index reset after read failure: %s", exc)
            return {}

    def get(self, key: str) -> dict | None:
        try:
            with self._thread_lock, self._lock():
                cache_path = os.path.join(self.cache_dir, f"{key}.json")
                if os.path.exists(cache_path):
                    if self._is_expired(cache_path):
                        os.unlink(cache_path)
                        logger.info("CACHE EXPIRED: %s", key)
                        return None
                    with open(cache_path, "r", encoding="utf-8") as f:
                        logger.info("CACHE HIT: %s", key)
                        return json.load(f)
        except Exception as e:
            logger.error("Cache Read Error: %s", e)
        return None

    def put(self, key: str, value: dict) -> None:
        try:
            with self._thread_lock, self._lock():
                cache_path = os.path.join(self.cache_dir, f"{key}.json")
                self._atomic_write(cache_path, value)
                logger.debug("CACHE SAVED: %s", key)
        except Exception as e:
            logger.error("Cache Write Error: %s", e)
