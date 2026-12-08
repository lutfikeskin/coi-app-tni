"""Structured event logging and durable app events.

The redaction helpers are a compatibility re-export; the implementation lives in
policyextract._redaction. The event logging stays; the re-export does not.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func

from core.logger import logger
from policyextract._redaction import (
    API_KEY_RE,
    EMAIL_RE,
    NUMERIC_ID_MIN_DIGITS,
    NUMERIC_ID_RE,
    PHONE_RE,
    POLICY_LIKE_RE,
    SENSITIVE_KEYS,
    VIN_RE,
    error_summary,
    private_hash,
    redact_payload,
    redact_value,
    set_hash_key_source,
    short_hash,
)

from .database import AppEvent

__all__ = [
    "API_KEY_RE",
    "DEFAULT_EVENT_RETENTION_DAYS",
    "EMAIL_RE",
    "NUMERIC_ID_MIN_DIGITS",
    "NUMERIC_ID_RE",
    "PHONE_RE",
    "POLICY_LIKE_RE",
    "SENSITIVE_KEYS",
    "VIN_RE",
    "TelemetryService",
    "error_summary",
    "log_event",
    "new_correlation_id",
    "persist_event",
    "private_hash",
    "redact_payload",
    "redact_value",
    "short_hash",
]

DEFAULT_EVENT_RETENTION_DAYS = int(os.getenv("APP_EVENT_RETENTION_DAYS", "90"))


def telemetry_hash_key() -> bytes:
    """The ``private_hash`` key: ``TELEMETRY_HASH_SALT``, read on every call."""
    return os.getenv("TELEMETRY_HASH_SALT", "").encode("utf-8", errors="ignore")


# The library reads no environment variables; it asks this reader for the key.
set_hash_key_source(telemetry_hash_key)


def new_correlation_id(prefix: str = "evt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def log_event(
    event_name: str,
    *,
    level: str = "info",
    correlation_id: str | None = None,
    status: str | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"event": event_name}
    if correlation_id:
        payload["correlation_id"] = correlation_id
    if status:
        payload["status"] = status
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if message:
        # Free-text redaction, then the generic identifier fallback the message
        # always had (it masks a whole identifier-like message such as
        # "Policy A1234 failed", which no free-text pattern recognizes).
        payload["message"] = redact_value(redact_value(message, key="message"))
    if metadata:
        payload["metadata"] = redact_payload(metadata)

    log_line = json.dumps(payload, sort_keys=True, default=str)
    getattr(logger, level.lower(), logger.info)(log_line)
    return payload


def persist_event(
    session,
    event_name: str,
    *,
    category: str | None = None,
    level: str = "info",
    correlation_id: str | None = None,
    status: str | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
    metadata: dict[str, Any] | None = None,
    count_value: int | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
) -> dict[str, Any]:
    """Write structured logs and durable app_events row with matching payload."""
    payload = log_event(
        event_name,
        level=level,
        correlation_id=correlation_id,
        status=status,
        message=message,
        duration_ms=duration_ms,
        metadata=metadata,
    )
    TelemetryService(session).record_event(
        event_name,
        category=category,
        status=status,
        correlation_id=correlation_id,
        object_type=object_type,
        object_id=object_id,
        duration_ms=duration_ms,
        count_value=count_value,
        message=message,
        metadata=metadata,
    )
    return payload


class TelemetryService:
    def __init__(self, session):
        self.session = session

    def record_event(
        self,
        event_name: str,
        *,
        category: str | None = None,
        status: str | None = None,
        correlation_id: str | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        duration_ms: int | None = None,
        count_value: int | None = None,
        value_float: float | None = None,
        message: str | None = None,
        metadata: dict[str, Any] | None = None,
        commit: bool = True,
    ):
        event = AppEvent(
            event_name=event_name,
            category=category,
            status=status,
            correlation_id=correlation_id,
            object_type=object_type,
            object_id=str(object_id) if object_id is not None else None,
            duration_ms=duration_ms,
            count_value=count_value,
            value_float=value_float,
            message=redact_value(message, key="message") if message else None,
            metadata_json=redact_payload(metadata) if metadata else None,
        )
        try:
            self.session.add(event)
            if commit:
                self.session.commit()
        except Exception as exc:
            if commit:
                self.session.rollback()
            logger.warning(f"Telemetry event write failed: {exc}")
            return None
        return event

    def _older_than_retention(self, retention_days: int):
        cutoff = datetime.utcnow() - timedelta(days=max(1, int(retention_days)))
        return self.session.query(AppEvent).filter(AppEvent.timestamp < cutoff)

    def count_old_events(self, retention_days: int = DEFAULT_EVENT_RETENTION_DAYS) -> int:
        """How many events purge_old_events would delete right now."""
        return int(self._older_than_retention(retention_days).count())

    def purge_old_events(self, retention_days: int = DEFAULT_EVENT_RETENTION_DAYS) -> int:
        try:
            deleted = self._older_than_retention(retention_days).delete()
            self.session.commit()
            return int(deleted or 0)
        except Exception as exc:
            self.session.rollback()
            logger.warning(f"Telemetry retention cleanup failed: {exc}")
            return 0

    def get_event_summary(self, days: int = 30) -> list[dict[str, Any]]:
        cutoff = datetime.utcnow() - timedelta(days=max(1, int(days)))
        rows = (
            self.session.query(
                AppEvent.event_name,
                AppEvent.category,
                AppEvent.status,
                func.count(AppEvent.id),
                func.sum(AppEvent.count_value),
            )
            .filter(AppEvent.timestamp >= cutoff)
            .group_by(AppEvent.event_name, AppEvent.category, AppEvent.status)
            .order_by(AppEvent.event_name.asc())
            .all()
        )
        return [
            {
                "event_name": event_name,
                "category": category,
                "status": status,
                "events": int(count or 0),
                "count_value": int(total or 0),
            }
            for event_name, category, status, count, total in rows
        ]

    def record_metric(
        self,
        metric_name: str,
        *,
        value: float = 1,
        category: str | None = None,
        correlation_id: str | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ):
        if isinstance(value, int):
            return self.record_event(
                metric_name,
                category=category,
                status="metric",
                correlation_id=correlation_id,
                object_type=object_type,
                object_id=object_id,
                count_value=value,
                metadata=metadata,
            )
        return self.record_event(
            metric_name,
            category=category,
            status="metric",
            correlation_id=correlation_id,
            object_type=object_type,
            object_id=object_id,
            value_float=float(value),
            metadata=metadata,
        )
