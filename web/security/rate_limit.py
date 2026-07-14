"""Async fixed-window rate limiting with Redis production storage."""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from web.settings import WebSettings


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class RateLimiter(Protocol):
    async def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitResult: ...

    async def close(self) -> None: ...


class MemoryRateLimiter:
    """Process-local development limiter; production uses Redis."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._counts: dict[tuple[str, int], int] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now = self._clock()
        window = int(now // window_seconds)
        bucket = (key, window)
        async with self._lock:
            count = self._counts.get(bucket, 0) + 1
            self._counts[bucket] = count
            if len(self._counts) > 10_000:
                self._counts = {
                    stored: value for stored, value in self._counts.items() if stored[1] >= window - 1
                }
        retry_after = max(1, int(((window + 1) * window_seconds) - now))
        return RateLimitResult(
            allowed=count <= limit,
            limit=limit,
            remaining=max(0, limit - count),
            retry_after=retry_after,
        )

    async def close(self) -> None:
        return None


class RedisRateLimiter:
    def __init__(self, redis_url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(redis_url, decode_responses=True)

    async def check(self, key: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now = time.time()
        window = int(now // window_seconds)
        redis_key = f"coi:rate:{window_seconds}:{window}:{key}"
        async with self._redis.pipeline(transaction=True) as pipeline:
            pipeline.incr(redis_key)
            pipeline.expire(redis_key, window_seconds + 1)
            count, _ = await pipeline.execute()
        retry_after = max(1, int(((window + 1) * window_seconds) - now))
        return RateLimitResult(
            allowed=int(count) <= limit,
            limit=limit,
            remaining=max(0, limit - int(count)),
            retry_after=retry_after,
        )

    async def close(self) -> None:
        await self._redis.aclose()


def build_rate_limiter(settings: WebSettings) -> RateLimiter:
    if settings.redis_url:
        return RedisRateLimiter(settings.redis_url)
    if settings.is_production:
        raise ValueError("REDIS_URL is required for production rate limiting.")
    return MemoryRateLimiter()


def rate_limit_key(*, user_id: int | None, client_host: str | None, scope: str) -> str:
    identity = f"user:{user_id}" if user_id is not None else f"client:{client_host or 'unknown'}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return f"{scope}:{digest}"
