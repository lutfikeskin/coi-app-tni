"""Typed, redacted Audit Log contracts for React clients."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class AuditFilterOptionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actions: list[str]
    categories: list[str]
    outcomes: list[str]
    users: list[str]
    object_types: list[str]
    retention_days: int
    can_export: bool


class AuditFilterOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AuditFilterOptionsData


class AuditEventItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_uuid: str
    timestamp: datetime
    actor_email: str | None
    actor_role: str | None
    action: str
    category: str
    outcome: str
    correlation_id: str | None
    object_type: str | None
    object_id: str | None
    object_url: str | None
    metadata: str | None


class AuditPageData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date | None
    end_date: date | None
    actor_email: str
    action: str
    category: str
    outcome: str
    object_type: str
    page: int
    page_size: int
    total_items: int
    total_pages: int
    has_previous: bool
    has_next: bool
    items: list[AuditEventItem]


class AuditPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AuditPageData


class AuditEventDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: AuditEventItem
