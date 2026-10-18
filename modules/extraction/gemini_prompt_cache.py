"""Small, bounded explicit cache for safe Gemini prompt prefixes.

This module deliberately knows nothing about documents, tenants, database
sessions, or provider responses.  Callers opt in with request metadata and own
all budget/accounting through ``PromptCacheCallbacks``.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

CACHE_TTL_SECONDS = 60.0
CACHE_MIN_TOKENS = 1024
MAX_ENTRIES = 16
NEGATIVE_CACHE_TTL_SECONDS = 60.0
_EXPIRY_SKEW_SECONDS = 1.0

# These request types are the only initial callers allowed to opt in.  The
# metadata flag is still required so a future caller cannot accidentally cache
# a request merely by reusing one of these names.
SAFE_REQUEST_TYPES = frozenset(
    {
        "universal_one_shot",
        "coi_summary",
        "endorsement_summary",
        "classification",
    }
)


@dataclass(frozen=True, slots=True)
class PromptCacheCallbacks:
    """Accounting hooks supplied by the Gemini adapter.

    ``before_create`` returns a reservation token, or ``False`` when the
    caller's budget does not allow cache creation.  Accounting callback errors
    propagate so a created provider resource is never silently unmetered.
    """

    before_create: Callable[[int], Any] | None = None
    created: Callable[[Any, int, float], None] | None = None
    failed: Callable[[Any], None] | None = None


@dataclass(frozen=True, slots=True)
class _CacheKey:
    credential_digest: str
    model: str
    system_digest: str
    prompt_digest: str


@dataclass(slots=True)
class _CacheEntry:
    name: str | None
    expires_at: float


_LOCK = threading.RLock()
_ENTRIES: OrderedDict[_CacheKey, _CacheEntry] = OrderedDict()


def _digest(value: Any) -> str:
    if isinstance(value, bytes):
        raw = value
    elif isinstance(value, str):
        raw = value.encode("utf-8")
    else:
        raw = str(value).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _callback(callbacks: PromptCacheCallbacks | Mapping[str, Any] | None, name: str):
    if callbacks is None:
        return None
    if isinstance(callbacks, Mapping):
        return callbacks.get(name)
    return getattr(callbacks, name, None)


def _request_is_candidate(request: Any) -> bool:
    request_type = _field(request, "request_type")
    metadata = _field(request, "metadata", {})
    if request_type not in SAFE_REQUEST_TYPES or not isinstance(metadata, Mapping):
        return False
    if metadata.get("static_prompt_cache") is not True:
        return False
    prompt = _field(request, "prompt")
    model = _field(request, "model")
    return isinstance(prompt, str) and bool(prompt) and isinstance(model, str) and bool(model)


def _key_for(request: Any, credential_identity: Any, system_instruction: str) -> _CacheKey:
    return _CacheKey(
        credential_digest=_digest(credential_identity),
        model=str(_field(request, "model")),
        system_digest=_digest(system_instruction),
        prompt_digest=_digest(_field(request, "prompt")),
    )


def _cache_expiry(response: Any, now_monotonic: float, now_wall: datetime) -> float:
    """Convert the service expiry to a conservative local monotonic deadline."""
    service_expiry = _field(response, "expire_time")
    remaining = CACHE_TTL_SECONDS
    if isinstance(service_expiry, datetime):
        if service_expiry.tzinfo is None:
            service_expiry = service_expiry.replace(tzinfo=UTC)
        remaining = (service_expiry - now_wall).total_seconds() - _EXPIRY_SKEW_SECONDS
    elif isinstance(service_expiry, str):
        try:
            parsed = datetime.fromisoformat(service_expiry)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            remaining = (parsed - now_wall).total_seconds() - _EXPIRY_SKEW_SECONDS
        except (TypeError, ValueError):
            pass
    return now_monotonic + max(0.0, min(CACHE_TTL_SECONDS, remaining))


def _remember(key: _CacheKey, entry: _CacheEntry) -> None:
    _ENTRIES[key] = entry
    _ENTRIES.move_to_end(key)
    while len(_ENTRIES) > MAX_ENTRIES:
        _ENTRIES.popitem(last=False)


def get_or_create(
    client: Any,
    credential_identity: Any,
    request: Any,
    system_instruction: str,
    callbacks: PromptCacheCallbacks | Mapping[str, Any] | None = None,
) -> str | None:
    """Return a short-lived explicit cache name for an opted-in static prompt.

    The lock covers the count/create sequence so concurrent callers count and
    create a candidate at most once per process-local key. Provider cache API
    failures safely return ``None`` and are negatively cached for a short
    period; accounting callback failures propagate so reservations cannot be
    silently lost.
    """
    if not _request_is_candidate(request):
        return None
    before_create = _callback(callbacks, "before_create")
    if not callable(before_create):
        # Never create a provider resource without a caller-owned budget
        # reservation and settlement path.
        return None
    key = _key_for(request, credential_identity, system_instruction)
    now = time.monotonic()

    with _LOCK:
        entry = _ENTRIES.get(key)
        if entry is not None:
            if now < entry.expires_at:
                _ENTRIES.move_to_end(key)
                return entry.name
            _ENTRIES.pop(key, None)

        model = _field(request, "model")
        prompt = _field(request, "prompt")
        try:
            count_response = client.models.count_tokens(
                model=model,
                # Gemini Developer API rejects system_instruction in
                # CountTokensConfig; count the exact cached prefix as content.
                contents=[system_instruction, prompt],
            )
            token_count = int(_field(count_response, "total_tokens", 0) or 0)
        except Exception:
            _remember(
                key,
                _CacheEntry(name=None, expires_at=now + NEGATIVE_CACHE_TTL_SECONDS),
            )
            return None

        if token_count < CACHE_MIN_TOKENS:
            _remember(
                key,
                _CacheEntry(name=None, expires_at=now + NEGATIVE_CACHE_TTL_SECONDS),
            )
            return None

        reservation = before_create(token_count)
        if reservation is False or reservation is None:
            _remember(
                key,
                _CacheEntry(name=None, expires_at=now + NEGATIVE_CACHE_TTL_SECONDS),
            )
            return None

        try:
            response = client.caches.create(
                model=model,
                config={
                    "ttl": f"{int(CACHE_TTL_SECONDS)}s",
                    "contents": [prompt],
                    "system_instruction": system_instruction,
                },
            )
        except Exception:
            _remember(
                key,
                _CacheEntry(name=None, expires_at=time.monotonic() + NEGATIVE_CACHE_TTL_SECONDS),
            )
            failed = _callback(callbacks, "failed")
            if callable(failed):
                failed(reservation)
            return None

        # The provider has accepted and created the cache at this point.  Do
        # not release its reservation because response metadata is malformed.
        name = _field(response, "name")
        usage_metadata = _field(response, "usage_metadata")
        actual_tokens = token_count
        try:
            reported_tokens = int(_field(usage_metadata, "total_token_count", 0) or 0)
            if reported_tokens > 0:
                actual_tokens = reported_tokens
        except (TypeError, ValueError):
            pass
        try:
            expires_at = _cache_expiry(response, time.monotonic(), datetime.now(UTC))
        except (TypeError, ValueError, OverflowError):
            expires_at = time.monotonic() + CACHE_TTL_SECONDS

        if not isinstance(name, str) or not name:
            _remember(
                key,
                _CacheEntry(name=None, expires_at=time.monotonic() + NEGATIVE_CACHE_TTL_SECONDS),
            )
            created = _callback(callbacks, "created")
            if callable(created):
                created(reservation, actual_tokens, CACHE_TTL_SECONDS)
            return None

        created = _callback(callbacks, "created")
        if callable(created):
            # Accounting failures must propagate: the provider cache already
            # exists and must not be treated as an unbilled failed attempt.
            try:
                created(reservation, actual_tokens, CACHE_TTL_SECONDS)
            except Exception:
                # Avoid creating a second provider cache while the known-created
                # resource's conservative reservation awaits reconciliation.
                _remember(
                    key,
                    _CacheEntry(
                        name=None,
                        expires_at=time.monotonic() + NEGATIVE_CACHE_TTL_SECONDS,
                    ),
                )
                raise
        _remember(key, _CacheEntry(name=name, expires_at=expires_at))
        return name


def invalidate(
    request: Any,
    credential_identity: Any,
    system_instruction: str,
) -> None:
    """Temporarily disable a cache key after a stale/invalid cache response."""
    if not _request_is_candidate(request):
        return
    key = _key_for(request, credential_identity, system_instruction)
    with _LOCK:
        _remember(
            key,
            _CacheEntry(
                name=None,
                expires_at=time.monotonic() + NEGATIVE_CACHE_TTL_SECONDS,
            ),
        )


def explicit_cache_clear(client: Any) -> None:
    """Delete known explicit caches through ``client`` and clear local state."""
    with _LOCK:
        entries = [entry for entry in _ENTRIES.values() if entry.name]
        _ENTRIES.clear()
        for entry in entries:
            try:
                client.caches.delete(name=entry.name)
            except Exception as cleanup_error:
                # Cleanup is best effort; provider TTL remains the backstop.
                del cleanup_error


__all__ = [
    "CACHE_MIN_TOKENS",
    "CACHE_TTL_SECONDS",
    "MAX_ENTRIES",
    "NEGATIVE_CACHE_TTL_SECONDS",
    "SAFE_REQUEST_TYPES",
    "PromptCacheCallbacks",
    "explicit_cache_clear",
    "get_or_create",
    "invalidate",
]
