"""Admin-only operational telemetry workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError
from core.application.telemetry_queries import RANGE_OPTIONS
from web.presenters.telemetry import present_telemetry
from web.routes.shell import build_shell_context
from web.htmx import HTMX_VARY_HEADERS, wants_partial_page
from web.security.authorization import require_http_capability

router = APIRouter(tags=["telemetry"])
templates = Jinja2Templates(directory="web/templates")


@router.get("/admin/telemetry", response_class=HTMLResponse)
def telemetry_page(
    request: Request,
    range: str = "Last 30 days",
    event_page: int = 1,
    usage_page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    try:
        if range not in RANGE_OPTIONS:
            raise ValueError("Unsupported telemetry range.")
        with request.app.state.runtime.unit_of_work() as uow:
            snapshot = request.app.state.runtime.telemetry_queries(uow.session).snapshot(
                range,
                event_page=event_page,
                usage_page=usage_page,
                page_size=25,
            )
            view = present_telemetry(snapshot)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The telemetry options are invalid.",
            field_errors=(FieldError("filters", str(exc)),),
        ) from exc

    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/telemetry_content.html",
            context={"telemetry": view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Telemetry", "telemetry": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/telemetry.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )
