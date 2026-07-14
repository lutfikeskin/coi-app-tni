"""Authenticated application shell and capability-guarded destinations."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import PolicySearchQuery
from web.presenters.dashboard import present_dashboard
from web.presenters.gmail import load_gmail_status
from web.security.authorization import require_http_capability

router = APIRouter(tags=["application-shell"])
templates = Jinja2Templates(directory="web/templates")


@dataclass(frozen=True)
class NavItem:
    label: str
    href: str
    capability: Capability
    group: str = "primary"


NAV_ITEMS = (
    NavItem("Dashboard", "/dashboard", Capability.POLICY_READ),
    NavItem("Process Policies", "/policies/process", Capability.POLICY_WRITE),
    NavItem("Database", "/database", Capability.POLICY_READ),
    NavItem("Create COI", "/coi/create", Capability.COI_COMPOSE),
    NavItem("Bitrix Premiums", "/admin/bitrix-premiums", Capability.BITRIX_MANAGE, "admin"),
    NavItem("Telemetry", "/admin/telemetry", Capability.TELEMETRY_READ, "admin"),
    NavItem("Audit Log", "/admin/audit-log", Capability.AUDIT_READ, "admin"),
)


PAGE_TITLES = {
    "/dashboard": "Dashboard",
    "/policies/process": "Process Policies",
    "/database": "Database",
    "/coi/create": "Create COI",
    "/admin/bitrix-premiums": "Bitrix Premiums",
    "/admin/telemetry": "Telemetry",
    "/admin/audit-log": "Audit Log",
    "/admin/settings": "Settings",
}


def build_shell_context(request: Request, context: RequestContext) -> dict:
    visible = [item for item in NAV_ITEMS if item.capability in context.capabilities]
    settings_visible = any(
        capability in context.capabilities
        for capability in {
            Capability.ADMIN_USERS,
            Capability.ADMIN_SECRETS,
            Capability.ADMIN_USAGE,
            Capability.ADMIN_RETENTION,
            Capability.ADMIN_BACKUP,
            Capability.ADMIN_RESTORE,
        }
    )
    usage_status = "Usage unavailable"
    daily_cost = None
    daily_calls = None
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            usage = request.app.state.runtime.usage(uow.session)
            daily_cost = float(usage.get_daily_usage())
            daily_calls = int(usage.get_todays_call_count())
            usage_status = "Available"
    except Exception:
        pass

    gmail = load_gmail_status(
        request.app.state.runtime,
        request.app.state.web_settings,
        context,
    )
    return {
        "nav_items": visible,
        "settings_visible": settings_visible,
        "active_path": request.url.path,
        "page_title": PAGE_TITLES.get(request.url.path, "TNI COI Platform"),
        "identity_email": context.user_email,
        "role_label": "Admin" if context.is_admin else "Operator",
        "csrf_token": request.state.web_session.csrf_token,
        "gmail": gmail,
        "gemini_status": (
            "Configured" if request.app.state.runtime.settings.gemini_api_key else "Not configured"
        ),
        "usage_status": usage_status,
        "daily_cost": daily_cost,
        "daily_calls": daily_calls,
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


@router.get("/policies/process", response_class=HTMLResponse)
def process_policies(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")


@router.get("/coi/create", response_class=HTMLResponse)
def create_coi(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")


@router.get("/admin/bitrix-premiums", response_class=HTMLResponse)
def bitrix_premiums(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")


@router.get("/admin/telemetry", response_class=HTMLResponse)
def telemetry_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")


@router.get("/admin/audit-log", response_class=HTMLResponse)
def audit_log(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.AUDIT_READ)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")


@router.get("/admin/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    return _render(request, context, template_name="pages/migration_placeholder.html")
