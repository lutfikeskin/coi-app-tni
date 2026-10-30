from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from core.application.bitrix_preview_store import (
    BitrixPreviewStore,
    deserialize_match,
    serialize_match,
)
from integrations.bitrix.premium_import import BitrixPremiumMatch, BitrixPremiumRecord
from web.app import _build_bitrix_preview_stores
from web.settings import WebSettings


class _SharedBackend:
    """Stands in for one Redis server shared by several web processes."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiries: dict[str, int | None] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.values[key] = value
        self.expiries[key] = ex

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


def _settings(redis_url: str) -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        redis_url=redis_url,
    )


def _match() -> BitrixPremiumMatch:
    return BitrixPremiumMatch(
        status="update",
        reason="premium differs",
        bitrix=BitrixPremiumRecord(
            deal_id="42",
            policy_number="POL-1",
            premium="1,000.00",
            premium_amount="1000.00",
            premium_currency="USD",
            contact_email="ops@example.com",
        ),
        policy_id=7,
        local_policy_number="POL-1",
        local_premium="900.00",
        premium_changed=True,
    )


def test_preview_saved_by_one_process_is_readable_by_another():
    backend = _SharedBackend()
    first_process = BitrixPreviewStore(backend=backend)
    second_process = BitrixPreviewStore(backend=backend)

    saved = first_process.put(11, [_match()], criteria={"status": "All"})
    loaded = second_process.get(11)

    assert loaded is not None
    assert loaded.preview_token == saved.preview_token
    assert loaded.criteria == {"status": "All"}
    assert loaded.matches == [_match()]
    assert backend.expiries["coi:bitrix-preview:11"] == 30 * 60


def test_clear_from_another_process_removes_preview():
    backend = _SharedBackend()
    BitrixPreviewStore(backend=backend).put(11, [_match()])

    BitrixPreviewStore(backend=backend).clear(11)

    assert BitrixPreviewStore(backend=backend).get(11) is None


def test_expired_preview_is_not_returned():
    store = BitrixPreviewStore(ttl=timedelta(minutes=30))
    fetched_at = datetime(2026, 9, 24, 12, 0)
    store.put(11, [_match()], now=fetched_at)

    assert store.get(11, now=fetched_at + timedelta(minutes=29)) is not None
    assert store.get(11, now=fetched_at + timedelta(minutes=31)) is None
    assert store.get(11, now=fetched_at) is None


def test_previews_are_scoped_to_their_web_session():
    store = BitrixPreviewStore()
    store.put(11, [_match()])

    assert store.get(12) is None


def test_app_uses_redis_for_previews_when_redis_url_is_set():
    from redis import Redis

    stores = _build_bitrix_preview_stores(_settings("redis://localhost:6379/0"))

    assert all(isinstance(store._backend, Redis) for store in stores)


def test_app_keeps_previews_in_memory_without_redis():
    from redis import Redis

    stores = _build_bitrix_preview_stores(_settings(""))

    assert not any(isinstance(store._backend, Redis) for store in stores)


def test_protected_flag_survives_the_shared_store():
    from dataclasses import replace

    backend = _SharedBackend()
    protected = replace(_match(), premium_protected=True)
    BitrixPreviewStore(backend=backend).put(11, [protected])

    loaded = BitrixPreviewStore(backend=backend).get(11)

    assert loaded.matches[0].premium_protected is True


def test_policy_version_survives_the_shared_store():
    backend = _SharedBackend()
    store = BitrixPreviewStore(backend=backend)
    versioned = replace(_match(), policy_version=3)
    store.put(11, [versioned])

    loaded = BitrixPreviewStore(backend=backend).get(11)

    assert loaded is not None
    assert loaded.matches[0].policy_version == 3


def test_preview_saved_before_policy_version_existed_deserializes_as_unversioned():
    payload = serialize_match(_match())
    assert payload["policy_version"] is None
    payload.pop("policy_version")

    assert deserialize_match(payload).policy_version is None
