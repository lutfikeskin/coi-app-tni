"""Authenticated application shell and capability-guarded destinations."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import PolicySearchQuery
from web.presenters.dashboard import present_dashboard
from web.security.authorization import require_http_capability
from web.shell_state import load_shell_state

router = APIRouter(tags=["application-shell"])
templates = Jinja2Templates(directory="web/templates")


def build_shell_context(request: Request, context: RequestContext) -> dict:
    state = load_shell_state(request, context)
    return {
        "nav_items": state.navigation,
        "settings_visible": state.settings_visible,
        "active_path": request.url.path,
        "page_title": state.page_title,
        "identity_email": state.identity_email,
        "role_label": state.role_label,
        "csrf_token": state.csrf_token,
        "gmail": state.gmail,
        "gemini_status": state.gemini_label,
        "usage_status": state.usage.label,
        "daily_cost": state.usage.daily_cost,
        "daily_calls": state.usage.daily_calls,
    }


def _render(
    request: Request,
    context: RequestContext,
    *,
    template_name: str,
    status_code: int = 200,
    extra: dict | None = None,
) -> HTMLResponse:
    template_context = build_shell_context(request, context)
    if extra:
        template_context.update(extra)
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context=template_context,
        status_code=status_code,
    )


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(
    request: Request,
    query: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    lookup_query = query.strip()
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session)
        data = portfolio.dashboard()
        lookup = (
            portfolio.list_policy_summaries(
                PolicySearchQuery(query=lookup_query, page=1, page_size=10)
            )
            if lookup_query
            else None
        )
    return _render(
        request,
        context,
        template_name="pages/dashboard.html",
        extra={"dashboard": present_dashboard(data, lookup_query=lookup_query, lookup=lookup)},
    )


@router.get("/admin/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")
