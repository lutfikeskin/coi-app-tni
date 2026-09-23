from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_

from core.database import AuditEvent
from core.logger import logger
from core.telemetry import redact_payload, redact_value

DEFAULT_AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "365"))
_FIELD_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,79}$")
_SAFE_METADATA_KEYS = {
    "approval_mode",
    "cache_hit",
    "changed_fields",
    "coi_type",
    "document_hash",
    "error_class",
    "error_code",
    "failed_count",
    "force_refresh",
    "generated_count",
    "imported_audit_events",
    "imported_customers",
    "imported_holders",
    "imported_policies",
    "mode",
    "operation_id",
    "attempt_count",
    "batch_id",
    "page_count",
    "parallel",
    "prepared_count",
    "previous_status",
    "provider",
    "reason",
    "reason_code",
    "requested_count",
    "retention_days",
    "role",
    "source",
    "scope",
    "format",
    "policy_count",
    "customer_count",
    "additional_interest_count",
    "search_term",
    "status",
    "succeeded_count",
    "queued_count",
    "ambiguous_count",
    "vehicle_count",
}


@dataclass(frozen=True)
class AuditActor:
    user_id: int | None
    email: str
    role: str = "user"

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", (self.email or "").strip().lower())


@dataclass(frozen=True)
class AuditFilterOptions:
    actions: list[str]
    categories: list[str]
    outcomes: list[str]
    users: list[str]
    object_types: list[str]


def current_audit_actor(session_state: Mapping[str, Any]) -> AuditActor | None:
    def state_get(key: str, default: Any = None) -> Any:
        getter = getattr(session_state, "get", None)
        if callable(getter):
            return getter(key, default)
        return getattr(session_state, key, default)

    user = state_get("current_app_user") or {}
    email = str(state_get("current_app_user_email") or user.get("email") or "").strip().lower()
    if not email or email == "password-user":
        return None
    user_id = user.get("id")
    try:
        user_id = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    return AuditActor(user_id=user_id, email=email, role=str(user.get("role") or "user"))


def sanitize_audit_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    if not metadata or not isinstance(metadata, dict):
        return None
    safe: dict[str, Any] = {}
    for key, value in metadata.items():
        if key not in _SAFE_METADATA_KEYS:
            continue
        if key == "changed_fields":
            fields = value if isinstance(value, (list, tuple, set)) else []
            safe[key] = [str(field) for field in fields if _FIELD_NAME_RE.fullmatch(str(field))][
                :100
            ]
            continue
        if key == "reason":
            safe[key] = redact_value(value, key="message")
            continue
        safe[key] = value
    redacted = redact_payload(safe)
    encoded = str(redacted)
    if len(encoded) > 8000:
        logger.warning("Audit metadata exceeded size limit and was discarded")
        return {"reason": "metadata_too_large"}
    return redacted


class AuditService:
    def __init__(self, session):
        self.session = session

    def filter_options(self) -> AuditFilterOptions:
        return AuditFilterOptions(
            actions=self._distinct_values(AuditEvent.action),
            categories=self._distinct_values(AuditEvent.category),
            outcomes=self._distinct_values(AuditEvent.outcome),
            users=self._distinct_values(AuditEvent.actor_email),
            object_types=self._distinct_values(AuditEvent.object_type),
        )

    def record_export(self, *, actor: AuditActor | None = None, source: str = "audit_page") -> None:
        self.record(
            "audit.exported",
            category="admin",
            outcome="success",
            actor=actor,
            object_type="audit_log",
            object_id="sanitized_csv",
            metadata={"source": source},
        )

    def _distinct_values(self, column) -> list[str]:
        return [
            value
            for (value,) in (
                self.session.query(column)
                .filter(column.isnot(None))
                .distinct()
                .order_by(column.asc())
                .all()
            )
            if value
        ]

    def record(
        self,
        action: str,
        *,
        category: str,
        outcome: str,
        actor: AuditActor | None = None,
        correlation_id: str | None = None,
        object_type: str | None = None,
        object_id: str | int | None = None,
        metadata: dict[str, Any] | None = None,
        event_uuid: str | None = None,
        timestamp: datetime | None = None,
        commit: bool = True,
    ) -> AuditEvent | None:
        event = AuditEvent(
            event_uuid=event_uuid or str(uuid.uuid4()),
            timestamp=timestamp or datetime.utcnow(),
            actor_user_id=actor.user_id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            action=str(action).strip(),
            category=str(category).strip(),
            outcome=str(outcome).strip(),
            correlation_id=(correlation_id or "").strip() or None,
            object_type=(object_type or "").strip() or None,
            object_id=str(object_id) if object_id is not None else None,
            metadata_json=sanitize_audit_metadata(metadata),
        )
        try:
            self.session.add(event)
            if commit:
                self.session.commit()
                self.session.refresh(event)
        except Exception as exc:
            if commit:
                with contextlib.suppress(Exception):
                    self.session.rollback()
            logger.warning(f"Audit event write failed: {exc}")
            return None
        return event

    def query(
        self,
        *,
        start_date: date | datetime | None = None,
        end_date: date | datetime | None = None,
        actor_email: str | None = None,
        action: str | None = None,
        category: str | None = None,
        outcome: str | None = None,
        object_type: str | None = None,
        page: int = 1,
        per_page: int = 100,
    ) -> tuple[list[AuditEvent], int]:
        q = self.session.query(AuditEvent)
        filters = []
        if start_date:
            start = (
                datetime.combine(start_date, datetime.min.time())
                if isinstance(start_date, date) and not isinstance(start_date, datetime)
                else start_date
            )
            filters.append(AuditEvent.timestamp >= start)
        if end_date:
            end = (
                datetime.combine(end_date + timedelta(days=1), datetime.min.time())
                if isinstance(end_date, date) and not isinstance(end_date, datetime)
                else end_date
            )
            filters.append(AuditEvent.timestamp < end)
        if actor_email:
            filters.append(AuditEvent.actor_email == actor_email.strip().lower())
        if action:
            filters.append(AuditEvent.action == action)
        if category:
            filters.append(AuditEvent.category == category)
        if outcome:
            filters.append(AuditEvent.outcome == outcome)
        if object_type:
            filters.append(AuditEvent.object_type == object_type)
        if filters:
            q = q.filter(and_(*filters))
        total = q.count()
        size = min(max(int(per_page), 1), 500)
        page_num = max(int(page), 1)
        rows = (
            q.order_by(AuditEvent.timestamp.desc(), AuditEvent.id.desc())
            .offset((page_num - 1) * size)
            .limit(size)
            .all()
        )
        return rows, total

    def export_sanitized(self, **filters: Any) -> bytes:
        filters = dict(filters)
        filters.pop("page", None)
        filters["page"] = 1
        filters["per_page"] = 500
        output = io.StringIO()
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "event_uuid",
                "timestamp",
                "actor_email",
                "actor_role",
                "action",
                "category",
                "outcome",
                "correlation_id",
                "object_type",
                "object_id",
                "metadata",
            ],
        )
        writer.writeheader()
        page = 1
        while True:
            filters["page"] = page
            rows, _ = self.query(**filters)
            if not rows:
                break
            for row in rows:
                writer.writerow(
                    {
                        "event_uuid": row.event_uuid,
                        "timestamp": row.timestamp.isoformat(),
                        "actor_email": row.actor_email or "system",
                        "actor_role": row.actor_role or "",
                        "action": row.action,
                        "category": row.category,
                        "outcome": row.outcome,
                        "correlation_id": row.correlation_id or "",
                        "object_type": row.object_type or "",
                        "object_id": row.object_id or "",
                        "metadata": json.dumps(row.metadata_json or {}, sort_keys=True),
                    }
                )
            if len(rows) < filters["per_page"]:
                break
            page += 1
        return output.getvalue().encode("utf-8")

    def purge_expired(self, retention_days: int = DEFAULT_AUDIT_RETENTION_DAYS) -> int:
        cutoff = datetime.utcnow() - timedelta(days=max(1, int(retention_days)))
        try:
            deleted = self.session.query(AuditEvent).filter(AuditEvent.timestamp < cutoff).delete()
            self.session.commit()
            return int(deleted or 0)
        except Exception as exc:
            self.session.rollback()
            logger.warning(f"Audit retention cleanup failed: {exc}")
            return 0
