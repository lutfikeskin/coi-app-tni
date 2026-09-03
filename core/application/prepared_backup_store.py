"""Process-local prepared backup registry keyed by web session."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path


PREPARED_BACKUP_TTL = timedelta(minutes=30)


@dataclass(frozen=True)
class StoredPreparedBackup:
    token: str
    path: Path
    filename: str
    size_bytes: int
    created_at: str
    stored_at: datetime


class PreparedBackupStore:
    def __init__(self, *, ttl: timedelta = PREPARED_BACKUP_TTL) -> None:
        self._ttl = ttl
        self._lock = threading.Lock()
        self._entries: dict[int, StoredPreparedBackup] = {}

    def put(
        self,
        web_session_id: int,
        *,
        path: Path,
        filename: str,
        size_bytes: int,
        created_at: str,
        now: datetime | None = None,
    ) -> StoredPreparedBackup:
        entry = StoredPreparedBackup(
            token=str(uuid.uuid4()),
            path=Path(path),
            filename=filename,
            size_bytes=size_bytes,
            created_at=created_at,
            stored_at=now or datetime.utcnow(),
        )
        with self._lock:
            previous = self._entries.get(int(web_session_id))
            self._entries[int(web_session_id)] = entry
        if previous and previous.path != entry.path:
            previous.path.unlink(missing_ok=True)
        return entry

    def get(
        self,
        web_session_id: int,
        *,
        token: str | None = None,
        now: datetime | None = None,
    ) -> StoredPreparedBackup | None:
        with self._lock:
            entry = self._entries.get(int(web_session_id))
            if entry is None:
                return None
            if (now or datetime.utcnow()) - entry.stored_at > self._ttl:
                self._entries.pop(int(web_session_id), None)
                expired = entry
            else:
                expired = None
        if expired:
            expired.path.unlink(missing_ok=True)
            return None
        if token is not None and entry.token != token:
            return None
        if not entry.path.is_file():
            self.clear(web_session_id)
            return None
        return entry

    def clear(self, web_session_id: int, *, token: str | None = None) -> bool:
        with self._lock:
            entry = self._entries.get(int(web_session_id))
            if entry is None or (token is not None and entry.token != token):
                return False
            self._entries.pop(int(web_session_id), None)
        entry.path.unlink(missing_ok=True)
        return True
