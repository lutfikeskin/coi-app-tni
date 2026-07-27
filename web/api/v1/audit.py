"""Capability-protected, sanitized Audit Log resources for React."""

from __future__ import annotations

import json
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from core.audit import DEFAULT_AUDIT_RETENTION_DAYS, sanitize_audit_metadata
from web.api.v1.schemas.audit import (
    AuditEventDetailResponse,
    AuditEventItem,
    AuditFilterOptionsData,
    AuditFilterOptionsResponse,
    AuditPageData,
    AuditPageResponse,
)
from web.security.authorization import require_http_capability


router = APIRouter(prefix="/audit", tags=["api-v1-audit"])
_PAGE_SIZE = 100


def _date(value: str, field: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The audit date range is invalid.",
            field_errors=(FieldError(field, "Use dates in YYYY-MM-DD format."),),
        ) from exc


def _validated_filters(
    *,
    start_date: str,
    end_date: str,
    actor_email: str,
    action: str,
    category: str,
    outcome: str,
    object_type: str,
    page: int,
    options,
) -> dict:
    start = _date(start_date, "start_date")
    end = _date(end_date, "end_date")
    if start and end and start > end:
        raise ApplicationValidationError(
            "The audit date range is invalid.",
            field_errors=(FieldError("dates", "Start date must not be after end date."),),
        )
    values = {
        "start_date": start,
        "end_date": end,
        "actor_email": actor_email.strip().lower(),
        "action": action.strip(),
        "category": category.strip(),
        "outcome": outcome.strip(),
        "object_type": object_type.strip(),
        "page": page,
    }
    allowed = {
        "actor_email": options.users,
        "action": options.actions,
        "category": options.categories,
        "outcome": options.outcomes,
        "object_type": options.object_types,
    }
    for field, choices in allowed.items():
        if values[field] and values[field] not in choices:
            raise ApplicationValidationError(
                "The audit filters are invalid.",
                field_errors=(FieldError(field, f"Unsupported {field.replace('_', ' ')} filter."),),
            )
    return values


def _item(row) -> AuditEventItem:
    metadata = sanitize_audit_metadata(row.metadata_json)
    return AuditEventItem(
        event_uuid=row.event_uuid,
        timestamp=row.timestamp,
        actor_email=row.actor_email,
        actor_role=row.actor_role,
        action=row.action,
        category=row.category,
        outcome=row.outcome,
        correlation_id=row.correlation_id,
        object_type=row.object_type,
        object_id=row.object_id,
        object_url=(
            f"/database/policies/{row.object_id}"
            if row.object_type == "policy" and str(row.object_id or "").isdigit()
            else None
        ),
        metadata=json.dumps(metadata, sort_keys=True, indent=2) if metadata else None,
    )


@router.get("/options", response_model=AuditFilterOptionsResponse)
def get_audit_options(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
) -> AuditFilterOptionsResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        options = request.app.state.runtime.audit(uow.session).filter_options()
    return AuditFilterOptionsResponse(data=AuditFilterOptionsData(
        actions=options.actions,
        categories=options.categories,
        outcomes=options.outcomes,
        users=options.users,
        object_types=options.object_types,
        retention_days=DEFAULT_AUDIT_RETENTION_DAYS,
        can_export=Capability.AUDIT_EXPORT in context.capabilities,
    ))


@router.get("/events", response_model=AuditPageResponse)
def list_audit_events(
    request: Request,
    start_date: str = Query(default="", max_length=10),
    end_date: str = Query(default="", max_length=10),
    actor_email: str = Query(default="", max_length=320),
    action: str = Query(default="", max_length=160),
    category: str = Query(default="", max_length=160),
    outcome: str = Query(default="", max_length=160),
    object_type: str = Query(default="", max_length=160),
    page: int = Query(default=1, ge=1),
    _context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
) -> AuditPageResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.audit(uow.session)
        filters = _validated_filters(
            start_date=start_date, end_date=end_date, actor_email=actor_email, action=action,
            category=category, outcome=outcome, object_type=object_type, page=page,
            options=service.filter_options(),
        )
        rows, total = service.query(
            start_date=filters["start_date"], end_date=filters["end_date"],
            actor_email=filters["actor_email"] or None, action=filters["action"] or None,
            category=filters["category"] or None, outcome=filters["outcome"] or None,
            object_type=filters["object_type"] or None, page=page, per_page=_PAGE_SIZE,
        )
        total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
        if total and page > total_pages:
            raise ApplicationValidationError(
                "That audit page is no longer available.",
                field_errors=(FieldError("page", "Choose an available page."),),
            )
        items = [_item(row) for row in rows]
    return AuditPageResponse(data=AuditPageData(
        start_date=filters["start_date"], end_date=filters["end_date"],
        actor_email=filters["actor_email"], action=filters["action"], category=filters["category"],
        outcome=filters["outcome"], object_type=filters["object_type"], page=page,
        page_size=_PAGE_SIZE, total_items=total, total_pages=total_pages,
        has_previous=page > 1, has_next=page < total_pages, items=items,
    ))


@router.get("/events/{event_uuid}", response_model=AuditEventDetailResponse)
def get_audit_event(
    event_uuid: str,
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
) -> AuditEventDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        row = request.app.state.runtime.audit(uow.session).get_event(event_uuid)
        if row is None:
            raise ResourceNotFoundError("The requested audit event is no longer available.")
        item = _item(row)
    return AuditEventDetailResponse(data=item)


@router.get("/export")
def export_audit_events(
    request: Request,
    start_date: str = Query(default="", max_length=10),
    end_date: str = Query(default="", max_length=10),
    actor_email: str = Query(default="", max_length=320),
    action: str = Query(default="", max_length=160),
    category: str = Query(default="", max_length=160),
    outcome: str = Query(default="", max_length=160),
    object_type: str = Query(default="", max_length=160),
    context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
):
    require_capability(context, Capability.AUDIT_EXPORT)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.audit(uow.session)
        filters = _validated_filters(
            start_date=start_date, end_date=end_date, actor_email=actor_email, action=action,
            category=category, outcome=outcome, object_type=object_type, page=1,
            options=service.filter_options(),
        )
        payload = service.export_sanitized(
            start_date=filters["start_date"], end_date=filters["end_date"],
            actor_email=filters["actor_email"] or None, action=filters["action"] or None,
            category=filters["category"] or None, outcome=filters["outcome"] or None,
            object_type=filters["object_type"] or None,
        )
        service.record_export(actor=context.actor, source="react_audit_log")
    filename = f"audit-log-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"},
    )
