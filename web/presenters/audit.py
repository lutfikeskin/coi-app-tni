"""Display models for the admin audit log."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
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
class AuditRow:
    timestamp: str
    actor: str
    action: str
    category: str
    outcome: str
    object_label: str
    object_href: str | None
    metadata: str | None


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
            timestamp=business_time.format_datetime(row.timestamp, "%b %d, %Y · %I:%M:%S %p"),
            actor=row.actor_email or "System",
            action=row.action,
            category=row.category,
            outcome=row.outcome,
            object_label=(
                f"{row.object_type}: {row.object_id}"
                if row.object_type and row.object_id
                else row.object_type or "—"
            ),
            object_href=(
                f"/database/policies/{row.object_id}"
                if row.object_type == "policy" and str(row.object_id or "").isdigit()
                else None
            ),
            metadata=(
                json.dumps(row.metadata_json, sort_keys=True, indent=2)
                if row.metadata_json
                else None
            ),
        )
        for row in rows
    )
    start_item = (filters.page - 1) * per_page + 1 if total else 0
    end_item = min(filters.page * per_page, total)
    active = [
        f"{key.replace('_', ' ')}: {value}"
        for key, value in filters.query_params(page=1).items()
        if key != "page"
    ]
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
        applied_summary="; ".join(active) if active else "No filters applied",
    )
