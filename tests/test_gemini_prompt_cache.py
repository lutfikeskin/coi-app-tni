from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import modules.extraction.gemini_prompt_cache as prompt_cache
from modules.extraction.provider import StructuredGenerationRequest

SYSTEM = "static system instruction"


def _budget_callbacks():
    return prompt_cache.PromptCacheCallbacks(before_create=lambda _tokens: "reservation-1")


class FakeClient:
    def __init__(self, *, tokens=1500, name="cachedContents/test"):
        self.models = MagicMock()
        self.models.count_tokens.return_value = SimpleNamespace(total_tokens=tokens)
        self.caches = MagicMock()
        self.caches.create.return_value = SimpleNamespace(name=name)


def _request(**kwargs):
    return StructuredGenerationRequest(
        model=kwargs.pop("model", "gemini-3.1-flash-lite"),
        prompt=kwargs.pop("prompt", "stable taxonomy prompt"),
        response_schema={"type": "OBJECT"},
        request_type=kwargs.pop("request_type", "universal_one_shot"),
        metadata=kwargs.pop("metadata", {"static_prompt_cache": True}),
        **kwargs,
    )


@pytest.fixture(autouse=True)
def clear_prompt_cache():
    prompt_cache._ENTRIES.clear()
    yield
    prompt_cache._ENTRIES.clear()


def test_get_or_create_counts_once_and_reports_creation():
    client = FakeClient()
    client.caches.create.return_value = SimpleNamespace(
        name="cachedContents/test",
        usage_metadata=SimpleNamespace(total_token_count=1510),
    )
    created = []
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda tokens: "reservation-1",
        created=lambda *args: created.append(args),
    )

    first = prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)
    second = prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)

    assert first == "cachedContents/test"
    assert second == first
    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_called_once()
    count_call = client.models.count_tokens.call_args.kwargs
    assert count_call["model"] == "gemini-3.1-flash-lite"
    assert count_call["contents"] == [SYSTEM, "stable taxonomy prompt"]
    create_call = client.caches.create.call_args.kwargs
    assert create_call["model"] == "gemini-3.1-flash-lite"
    assert create_call["config"]["ttl"] == "60s"
    assert create_call["config"]["contents"] == ["stable taxonomy prompt"]
    assert create_call["config"]["system_instruction"] == SYSTEM
    assert created == [("reservation-1", 1510, 60.0)]


@pytest.mark.parametrize(
    ("request_type", "metadata"),
    [
        ("targeted_verification", {"static_prompt_cache": True}),
        ("universal_one_shot", {}),
        ("arbitrary_future_request", {"static_prompt_cache": True}),
    ],
)
def test_cache_requires_explicit_safe_opt_in(request_type, metadata):
    client = FakeClient()

    assert (
        prompt_cache.get_or_create(
            client,
            "api-key",
            _request(request_type=request_type, metadata=metadata),
            SYSTEM,
        )
        is None
    )
    client.models.count_tokens.assert_not_called()
    client.caches.create.assert_not_called()


def test_below_minimum_is_negative_cached_without_creation():
    client = FakeClient(tokens=prompt_cache.CACHE_MIN_TOKENS - 1)
    reservation = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(before_create=reservation)

    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None
    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None

    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_not_called()
    reservation.assert_not_called()


def test_budget_callback_false_is_negative_cached_without_creation():
    client = FakeClient()
    before_create = MagicMock(return_value=False)
    callbacks = prompt_cache.PromptCacheCallbacks(before_create=before_create)

    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None
    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None

    before_create.assert_called_once_with(1500)
    client.caches.create.assert_not_called()


def test_create_failure_calls_failed_and_is_negative_cached():
    client = FakeClient()
    client.caches.create.side_effect = RuntimeError("provider request contained private data")
    failed = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda _tokens: "reservation-1",
        failed=failed,
    )

    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None
    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None

    failed.assert_called_once_with("reservation-1")
    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_called_once()


def test_successful_create_with_malformed_usage_settles_counted_tokens():
    client = FakeClient()
    client.caches.create.return_value = SimpleNamespace(
        name="cachedContents/malformed-usage",
        usage_metadata=SimpleNamespace(total_token_count="not-a-number"),
    )
    created = MagicMock()
    failed = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda tokens: f"reservation-{tokens}",
        created=created,
        failed=failed,
    )

    name = prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)

    assert name == "cachedContents/malformed-usage"
    created.assert_called_once_with("reservation-1500", 1500, 60.0)
    failed.assert_not_called()


def test_successful_create_without_name_settles_and_negative_caches():
    client = FakeClient()
    client.caches.create.return_value = SimpleNamespace(
        usage_metadata=SimpleNamespace(total_token_count=1600)
    )
    created = MagicMock()
    failed = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda _tokens: "reservation-1",
        created=created,
        failed=failed,
    )

    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None
    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None

    created.assert_called_once_with("reservation-1", 1600, 60.0)
    failed.assert_not_called()
    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_called_once()


def test_created_accounting_failure_propagates_without_failed_release_or_recreate():
    client = FakeClient()
    error = RuntimeError("accounting unavailable")
    failed = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda _tokens: "reservation-1",
        created=MagicMock(side_effect=error),
        failed=failed,
    )

    with pytest.raises(RuntimeError) as raised:
        prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)
    assert raised.value is error
    failed.assert_not_called()

    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks) is None
    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_called_once()


def test_before_create_error_propagates_without_cache_creation():
    client = FakeClient()
    error = RuntimeError("accounting unavailable")
    callbacks = prompt_cache.PromptCacheCallbacks(before_create=MagicMock(side_effect=error))

    with pytest.raises(RuntimeError) as raised:
        prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)

    assert raised.value is error
    client.caches.create.assert_not_called()


def test_created_error_propagates_without_failed_release():
    client = FakeClient()
    error = RuntimeError("accounting settlement unavailable")
    failed = MagicMock()
    callbacks = prompt_cache.PromptCacheCallbacks(
        before_create=lambda _tokens: "reservation-1",
        created=MagicMock(side_effect=error),
        failed=failed,
    )

    with pytest.raises(RuntimeError) as raised:
        prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, callbacks)

    assert raised.value is error
    failed.assert_not_called()
    assert len(prompt_cache._ENTRIES) == 1
    assert next(iter(prompt_cache._ENTRIES.values())).name is None
    client.caches.create.assert_called_once()


def test_service_expiry_is_used_conservatively():
    client = FakeClient()
    client.caches.create.return_value = SimpleNamespace(
        name="cachedContents/short",
        expire_time=datetime.now(UTC) + timedelta(seconds=5),
    )

    name = prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, _budget_callbacks())

    assert name == "cachedContents/short"
    key, entry = next(iter(prompt_cache._ENTRIES.items()))
    assert len(key.prompt_digest) == 64
    assert entry.expires_at <= __import__("time").monotonic() + 5
    assert entry.expires_at > __import__("time").monotonic()


def test_expired_entry_is_recreated():
    client = FakeClient()
    assert prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, _budget_callbacks())
    next(iter(prompt_cache._ENTRIES.values())).expires_at = 0

    client.caches.create.return_value = SimpleNamespace(name="cachedContents/new")
    assert (
        prompt_cache.get_or_create(client, "api-key", _request(), SYSTEM, _budget_callbacks())
        == "cachedContents/new"
    )
    assert client.models.count_tokens.call_count == 2
    assert client.caches.create.call_count == 2


def test_invalidate_temporarily_disables_existing_key():
    client = FakeClient()
    request = _request()
    assert prompt_cache.get_or_create(client, "api-key", request, SYSTEM, _budget_callbacks())

    prompt_cache.invalidate(request, "api-key", SYSTEM)
    assert (
        prompt_cache.get_or_create(client, "api-key", request, SYSTEM, _budget_callbacks()) is None
    )
    client.models.count_tokens.assert_called_once()
    client.caches.create.assert_called_once()


def test_key_changes_for_credentials_model_system_and_prompt_without_raw_text():
    client = FakeClient()
    request = _request()
    callbacks = _budget_callbacks()
    prompt_cache.get_or_create(client, "api-key-a", request, SYSTEM, callbacks)
    prompt_cache.get_or_create(client, "api-key-b", request, SYSTEM, callbacks)
    prompt_cache.get_or_create(
        client, "api-key-a", _request(model="other-model"), SYSTEM, callbacks
    )
    prompt_cache.get_or_create(client, "api-key-a", request, "other system", callbacks)
    prompt_cache.get_or_create(
        client, "api-key-a", _request(prompt="other prompt"), SYSTEM, callbacks
    )

    assert len(prompt_cache._ENTRIES) == 5
    assert all(
        len(part) == 64
        for key in prompt_cache._ENTRIES
        for part in (key.credential_digest, key.system_digest, key.prompt_digest)
    )
    assert all("api-key" not in repr(key) for key in prompt_cache._ENTRIES)
    assert all("stable taxonomy prompt" not in repr(key) for key in prompt_cache._ENTRIES)


def test_process_local_state_is_bounded_and_clear_deletes_known_caches():
    client = FakeClient()
    for index in range(prompt_cache.MAX_ENTRIES + 2):
        prompt_cache.get_or_create(
            client,
            "api-key",
            _request(prompt=f"stable prompt {index}"),
            SYSTEM,
            _budget_callbacks(),
        )

    assert len(prompt_cache._ENTRIES) == prompt_cache.MAX_ENTRIES
    prompt_cache.explicit_cache_clear(client)
    assert prompt_cache._ENTRIES == {}
    assert client.caches.delete.call_count == prompt_cache.MAX_ENTRIES
