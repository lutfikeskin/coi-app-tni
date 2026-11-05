"""Admin-only, server-paginated audit log."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from core import business_time
from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError
from web.htmx import HTMX_VARY_HEADERS, wants_partial_page
from web.presenters.audit import (
    AuditFilters,
    object_type_label,
    present_audit_results,
    validate_audit_filters,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["audit-log"])
templates = Jinja2Templates(directory="web/templates")


def _filters(
    *,
    start_date: str,
    end_date: str,
    actor_email: str,
    action: str,
    category: str,
    outcome: str,
    object_type: str,
    page: int,
) -> AuditFilters:
    try:
        parsed_start = date.fromisoformat(start_date) if start_date else None
        parsed_end = date.fromisoformat(end_date) if end_date else None
    except ValueError as exc:
        raise ApplicationValidationError(
            "The audit date range is invalid.",
            field_errors=(FieldError("dates", "Use dates in YYYY-MM-DD format."),),
        ) from exc
    return AuditFilters(
        start_date=parsed_start,
        end_date=parsed_end,
        actor_email=actor_email.strip().lower(),
        action=action.strip(),
        category=category.strip(),
        outcome=outcome.strip(),
        object_type=object_type.strip(),
        page=page,
    )


def _load(request: Request, filters: AuditFilters):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.audit(uow.session)
        options = service.filter_options()
        try:
            validate_audit_filters(filters, options)
        except ValueError as exc:
            raise ApplicationValidationError(
                "The audit filters are invalid.",
                field_errors=(FieldError("filters", str(exc)),),
            ) from exc
        rows, total = service.query(
            start_date=filters.start_date,
            end_date=filters.end_date,
            actor_email=filters.actor_email or None,
            action=filters.action or None,
            category=filters.category or None,
            outcome=filters.outcome or None,
            object_type=filters.object_type or None,
            page=filters.page,
            per_page=100,
        )
        if total and filters.page > max(1, (total + 99) // 100):
            raise ApplicationValidationError(
                "That audit page is no longer available.",
                field_errors=(FieldError("page", "Choose an available page."),),
            )
        results = present_audit_results(rows, total, filters)
    return options, results


@router.get("/admin/audit-log", response_class=HTMLResponse)
def audit_log(
    request: Request,
    start_date: str = "",
    end_date: str = "",
    actor_email: str = "",
    action: str = "",
    category: str = "",
    outcome: str = "",
    object_type: str = "",
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
):
    filters = _filters(
        start_date=start_date,
        end_date=end_date,
        actor_email=actor_email,
        action=action,
        category=category,
        outcome=outcome,
        object_type=object_type,
        page=page,
    )
    options, results = _load(request, filters)
    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/audit_results.html",
            context={"results": results, "export_oob": True},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Audit Log",
            "filters": filters,
            "options": options,
            "results": results,
            "object_type_label": object_type_label,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/audit_log.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/admin/audit-log/export")
def export_audit_log(
    request: Request,
    start_date: str = "",
    end_date: str = "",
    actor_email: str = "",
    action: str = "",
    category: str = "",
    outcome: str = "",
    object_type: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
):
    require_capability(context, Capability.AUDIT_EXPORT)
    filters = _filters(
        start_date=start_date,
        end_date=end_date,
        actor_email=actor_email,
        action=action,
        category=category,
        outcome=outcome,
        object_type=object_type,
        page=1,
    )
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.audit(uow.session)
        try:
            validate_audit_filters(filters, service.filter_options())
        except ValueError as exc:
            raise ApplicationValidationError(
                "The audit export filters are invalid.",
                field_errors=(FieldError("filters", str(exc)),),
            ) from exc
        payload = service.export_sanitized(
            start_date=filters.start_date,
            end_date=filters.end_date,
            actor_email=filters.actor_email or None,
            action=filters.action or None,
            category=filters.category or None,
            outcome=filters.outcome or None,
            object_type=filters.object_type or None,
        )
        service.record_export(actor=context.actor, source="web_audit_log")
    filename = f"audit-log-{business_time.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )
