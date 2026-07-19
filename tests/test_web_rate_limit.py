from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter, build_rate_limiter
from web.settings import WebSettings


def test_memory_rate_limiter_enforces_fixed_window():
    async def exercise():
        current = [120.0]
        limiter = MemoryRateLimiter(clock=lambda: current[0])

        first = await limiter.check("login:key", limit=2, window_seconds=60)
        second = await limiter.check("login:key", limit=2, window_seconds=60)
        blocked = await limiter.check("login:key", limit=2, window_seconds=60)

        assert first.allowed and first.remaining == 1
        assert second.allowed and second.remaining == 0
        assert not blocked.allowed
        assert blocked.retry_after == 60

        current[0] = 180.0
        reset = await limiter.check("login:key", limit=2, window_seconds=60)
        assert reset.allowed and reset.remaining == 1

    # Playwright keeps an event loop active in the main pytest thread on Python 3.14.
    # Exercise this standalone async primitive in its own thread so the full suite
    # can run browser and unit tests in one invocation.
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(asyncio.run, exercise()).result()


def test_mutation_rate_limit_returns_typed_429(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "web-rate-limit.db"))
    settings = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        mutation_rate_limit=2,
    )

    with TestClient(create_app(settings)) as client:
        first = client.post("/missing")
        second = client.post("/missing")
        blocked = client.post("/missing")

    assert first.status_code == 401
    assert second.status_code == 401
    assert blocked.status_code == 429
    assert blocked.json()["error_code"] == "rate_limit.exceeded"
    assert blocked.headers["Retry-After"]
    assert blocked.headers["X-RateLimit-Limit"] == "2"
    assert blocked.headers["X-RateLimit-Remaining"] == "0"
    assert blocked.headers["X-Content-Type-Options"] == "nosniff"


def test_production_rate_limiter_requires_redis():
    settings = WebSettings(
        environment="production",
        public_origin="https://coi.example.com",
        allowed_hosts=("coi.example.com",),
    )

    with pytest.raises(ValueError, match="REDIS_URL"):
        build_rate_limiter(settings)
