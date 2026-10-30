"""Display models for the admin audit log."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlencode

from core import business_time
from core.audit import AuditEvent, AuditFilterOptions


@dataclass(frozen=True)
class AuditFilters:
    start_date: date | None = None
    end_date: date | None = None
    actor_email: str = ""
    action: str = ""
    category: str = ""
    outcome: str = ""
    object_type: str = ""
    page: int = 1

    def query_params(self, *, page: int | None = None) -> dict[str, str | int]:
        values: dict[str, str | int] = {}
        for key in ("actor_email", "action", "category", "outcome", "object_type"):
            value = getattr(self, key)
            if value:
                values[key] = value
        if self.start_date:
            values["start_date"] = self.start_date.isoformat()
        if self.end_date:
            values["end_date"] = self.end_date.isoformat()
        values["page"] = page if page is not None else self.page
        return values


@dataclass(frozen=True)
class AuditDetail:
    label: str
    value: str
    wide: bool = False


@dataclass(frozen=True)
class AuditRow:
    key: str
    timestamp: str
    actor: str
    actor_initials: str
    action: str
    category: str
    outcome: str
    outcome_label: str
    outcome_badge: str
    object_label: str
    object_href: str | None
    history_href: str | None
    details: tuple[AuditDetail, ...]


@dataclass(frozen=True)
class AuditView:
    rows: tuple[AuditRow, ...]
    total: int
    page: int
    total_pages: int
    start_item: int
    end_item: int
    previous_href: str | None
    next_href: str | None
    export_href: str
    applied_summary: str

    @property
    def total_label(self) -> str:
        return f"{self.total:,}"


def validate_audit_filters(filters: AuditFilters, options: AuditFilterOptions) -> None:
    if filters.start_date and filters.end_date and filters.start_date > filters.end_date:
        raise ValueError("Start date must not be after end date.")
    allowed = {
        "actor_email": options.users,
        "action": options.actions,
        "category": options.categories,
        "outcome": options.outcomes,
        "object_type": options.object_types,
    }
    for field, values in allowed.items():
        value = getattr(filters, field)
        if value and value not in values:
            raise ValueError(f"Unsupported {field.replace('_', ' ')} filter.")
    if filters.page < 1:
        raise ValueError("Page must be at least 1.")


def _href(path: str, filters: AuditFilters, *, page: int | None = None) -> str:
    return f"{path}?{urlencode(filters.query_params(page=page))}"


# Outcomes are free text from many writers; unknown ones stay neutral.
_OUTCOME_BADGES = {
    "success": "status-active",
    "succeeded": "status-active",
    "accepted": "status-active",
    "completed": "status-active",
    "failure": "status-canceled",
    "failed": "status-canceled",
    "error": "status-canceled",
    "denied": "status-review",
    "rejected": "status-review",
    "blocked": "status-review",
    "partial_success": "status-review",
}

_OBJECT_LABELS = {
    "agent_run": "Assistant run",
    "agent_skill": "Skill",
    "app_user": "User",
    "audit_log": "Audit log",
    "database_report": "Report",
    "usage_meter": "Usage meter",
}


def object_type_label(object_type: str) -> str:
    return _OBJECT_LABELS.get(object_type, object_type.replace("_", " ").capitalize())


def _object_label(object_type: str | None, object_id: str | None) -> str:
    if not object_type:
        return "—"
    name = object_type_label(object_type)
    if not object_id:
        return name
    return f"{name} #{object_id}" if str(object_id).isdigit() else f"{name} · {object_id}"


def _object_href(object_type: str | None, object_id: str | None) -> str | None:
    if not str(object_id or "").isdigit():
        return None
    if object_type == "policy":
        return f"/database/policies/{object_id}"
    if object_type == "customer":
        return f"/database/customers/{object_id}"
    return None


def _metadata_value(value: Any) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _details(row: AuditEvent) -> tuple[AuditDetail, ...]:
    """Everything the event stores, as label/value pairs. Metadata was
    sanitized when it was recorded, so this only reshapes it for reading."""
    details = [
        AuditDetail(
            "Time", business_time.format_datetime(row.timestamp, "%b %d, %Y · %I:%M:%S %p")
        ),
        AuditDetail("Actor role", (row.actor_role or "—").replace("_", " ")),
        AuditDetail("Correlation", row.correlation_id or "—"),
        AuditDetail("Event ID", row.event_uuid or "—"),
    ]
    if row.object_type:
        details.append(AuditDetail("Object", f"{row.object_type} {row.object_id or ''}".strip()))
    metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
    changed = metadata.get("changed_fields")
    if changed:
        details.append(AuditDetail("Changed fields", _metadata_value(changed), wide=True))
    for key in sorted(metadata):
        if key == "changed_fields":
            continue
        details.append(
            AuditDetail(key.replace("_", " ").capitalize(), _metadata_value(metadata[key]))
        )
    return tuple(details)


_FILTER_LABELS = (
    ("actor_email", "User"),
    ("action", "Action"),
    ("category", "Category"),
    ("outcome", "Outcome"),
    ("object_type", "Object"),
)


def _initials(email: str | None) -> str:
    local = (email or "").split("@", 1)[0]
    letters = [part[0] for part in re.split(r"[._\-+]+", local) if part]
    return "".join(letters[:2]).upper() or "SY"


def present_audit_results(
    rows: list[AuditEvent],
    total: int,
    filters: AuditFilters,
    *,
    per_page: int = 100,
) -> AuditView:
    total_pages = max(1, (total + per_page - 1) // per_page)
    shown = tuple(
        AuditRow(
            key=str(row.id),
            timestamp=business_time.format_datetime(
                row.timestamp, "%b %d, %Y · %I:%M %p", label=False
            ),
            actor=row.actor_email or "System",
            actor_initials=_initials(row.actor_email),
            action=row.action,
            category=row.category,
            outcome=row.outcome,
            outcome_label=(row.outcome or "").replace("_", " "),
            outcome_badge=_OUTCOME_BADGES.get((row.outcome or "").lower(), ""),
            object_label=_object_label(row.object_type, row.object_id),
            object_href=_object_href(row.object_type, row.object_id),
            history_href=(
                f"/database/policies/{row.object_id}/history"
                if row.object_type == "policy" and str(row.object_id or "").isdigit()
                else None
            ),
            details=_details(row),
        )
        for row in rows
    )
    start_item = (filters.page - 1) * per_page + 1 if total else 0
    end_item = min(filters.page * per_page, total)
    active = []
    start, end = filters.start_date, filters.end_date
    if start and end:
        active.append(f"{start:%b %d, %Y} – {end:%b %d, %Y}")
    elif start:
        active.append(f"From {start:%b %d, %Y}")
    elif end:
        active.append(f"Through {end:%b %d, %Y}")
    for key, label in _FILTER_LABELS:
        if value := getattr(filters, key):
            active.append(f"{label}: {value}")
    return AuditView(
        rows=shown,
        total=total,
        page=filters.page,
        total_pages=total_pages,
        start_item=start_item,
        end_item=end_item,
        previous_href=_href("/admin/audit-log", filters, page=filters.page - 1)
        if filters.page > 1
        else None,
        next_href=_href("/admin/audit-log", filters, page=filters.page + 1)
        if filters.page < total_pages
        else None,
        export_href=_href("/admin/audit-log/export", filters, page=1),
        applied_summary=" · ".join(active) if active else "No filters applied",
    )
