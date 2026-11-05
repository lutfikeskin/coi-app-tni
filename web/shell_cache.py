"""Small process-local cache for read-only application shell status."""

from __future__ import annotations

import time
from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from web.presenters.gmail import GmailStatusView


class ShellStatusCache:
    """Avoid rebuilding unchanged shell status on every page navigation."""

    def __init__(self, *, ttl_seconds: float = 15.0) -> None:
        self._ttl_seconds = ttl_seconds
        self._lock = Lock()
        self._usage: tuple[float, tuple[float, int]] | None = None
        self._gmail: dict[int, tuple[float, GmailStatusView]] = {}
        self._unread: dict[int, tuple[float, int]] = {}

    def _expires_at(self) -> float:
        return time.monotonic() + self._ttl_seconds

    def get_usage(self) -> tuple[float, int] | None:
        now = time.monotonic()
        with self._lock:
            if self._usage is None or self._usage[0] <= now:
                self._usage = None
                return None
            return self._usage[1]

    def put_usage(self, value: tuple[float, int]) -> None:
        with self._lock:
            self._usage = (self._expires_at(), value)

    def invalidate_usage(self) -> None:
        with self._lock:
            self._usage = None

    def get_gmail(self, user_id: int) -> GmailStatusView | None:
        now = time.monotonic()
        with self._lock:
            cached = self._gmail.get(user_id)
            if cached is None or cached[0] <= now:
                self._gmail.pop(user_id, None)
                return None
            return cached[1]

    def put_gmail(self, user_id: int, value: GmailStatusView) -> None:
        with self._lock:
            self._gmail[user_id] = (self._expires_at(), value)

    def invalidate_gmail(self, user_id: int | None) -> None:
        if user_id is None:
            return
        with self._lock:
            self._gmail.pop(user_id, None)

    def get_unread(self, user_id: int) -> int | None:
        now = time.monotonic()
        with self._lock:
            cached = self._unread.get(user_id)
            if cached is None or cached[0] <= now:
                self._unread.pop(user_id, None)
                return None
            return cached[1]

    def put_unread(self, user_id: int, count: int) -> None:
        with self._lock:
            self._unread[user_id] = (self._expires_at(), int(count))

    def invalidate_unread(self, user_id: int | None) -> None:
        if user_id is None:
            return
        with self._lock:
            self._unread.pop(user_id, None)
