"""Authenticated application shell and capability-guarded destinations."""

from __future__ import annotations

import contextlib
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
    icon: str = "grid"
    children: tuple[NavItem, ...] = ()
    # Also mark this item current on any path under this prefix (tabbed areas).
    active_prefix: str = ""


NAV_ITEMS = (
    NavItem("Dashboard", "/dashboard", Capability.POLICY_READ, icon="grid"),
    NavItem("Process Policies", "/policies/process", Capability.POLICY_WRITE, icon="document"),
    NavItem("Database", "/database", Capability.POLICY_READ, icon="database"),
    NavItem(
        "Create Documents",
        "#",
        Capability.POLICY_READ,
        icon="document-plus",
        children=(
            NavItem("Create COI", "/coi/create", Capability.COI_COMPOSE, "documents", "document"),
            NavItem(
                "Create No Loss Statement",
                "/no-loss/create",
                Capability.NO_LOSS_COMPOSE,
                "documents",
                "document",
            ),
            NavItem(
                "Create Cancellation",
                "/cancellation/create",
                Capability.CANCELLATION_COMPOSE,
                "documents",
                "document",
            ),
        ),
    ),
    NavItem(
        "Verify Document", "/documents/verify", Capability.DOCUMENT_VERIFY, icon="check-circle"
    ),
    NavItem(
        "Bitrix",
        "/admin/bitrix-premiums",
        Capability.BITRIX_MANAGE,
        "admin",
        "sync",
        active_prefix="/admin/bitrix",
    ),
    NavItem("Telemetry", "/admin/telemetry", Capability.TELEMETRY_READ, "admin", "pulse"),
    NavItem(
        "Evaluation Corpus",
        "/admin/evaluation-corpus",
        Capability.TELEMETRY_READ,
        "admin",
        "document",
    ),
    NavItem("Audit Log", "/admin/audit-log", Capability.AUDIT_READ, "admin", "audit"),
    NavItem("Assistant", "/admin/assistant", Capability.AGENT_SKILLS_MANAGE, "admin", "activity"),
)


PAGE_TITLES = {
    "/dashboard": "Dashboard",
    "/policies/process": "Process Policies",
    "/database": "Database",
    "/coi/create": "Create COI",
    "/no-loss/create": "Create No Loss Statement",
    "/cancellation/create": "Create Cancellation",
    "/admin/bitrix": "Bitrix",
    "/admin/bitrix-premiums": "Bitrix Premiums",
    "/admin/bitrix-contacts": "Bitrix Contacts",
    "/admin/bitrix-cancellations": "Bitrix Cancellations",
    "/admin/telemetry": "Telemetry",
    "/admin/evaluation-corpus": "Evaluation Corpus",
    "/admin/audit-log": "Audit Log",
    "/documents/verify": "Verify Document",
    "/admin/settings": "Settings",
    "/admin/assistant": "Assistant",
}


def build_shell_context(request: Request, context: RequestContext) -> dict:
    visible: list[NavItem] = []
    for item in NAV_ITEMS:
        if item.children:
            child_items = tuple(
                child for child in item.children if child.capability in context.capabilities
            )
            if child_items:
                visible.append(
                    NavItem(
                        item.label,
                        item.href,
                        item.capability,
                        item.group,
                        item.icon,
                        child_items,
                    )
                )
        elif item.capability in context.capabilities:
            visible.append(item)
    settings_visible = any(
        capability in context.capabilities
        for capability in {
            Capability.ADMIN_USERS,
            Capability.ADMIN_SECRETS,
            Capability.ADMIN_USAGE,
            Capability.ADMIN_RETENTION,
        }
    )
    usage_visible = (
        Capability.ADMIN_USAGE in context.capabilities
        or Capability.TELEMETRY_READ in context.capabilities
    )
    usage_status = "Usage unavailable"
    daily_cost = None
    daily_calls = None
    cache = request.app.state.shell_status_cache
    # Organisation-wide spend is admin information; operators never query it.
    usage_summary = cache.get_usage() if usage_visible else None
    gmail = cache.get_gmail(context.user_id) if context.user_id is not None else None

    if (usage_visible and usage_summary is None) or gmail is None:
        with contextlib.suppress(Exception), request.app.state.runtime.unit_of_work() as uow:
            if usage_visible and usage_summary is None:
                usage_summary = request.app.state.runtime.usage(uow.session).get_today_summary()
                cache.put_usage(usage_summary)
            if gmail is None:
                gmail = load_gmail_status(
                    request.app.state.runtime,
                    request.app.state.web_settings,
                    context,
                    session=uow.session,
                )
                if context.user_id is not None:
                    cache.put_gmail(context.user_id, gmail)

    if usage_summary is not None:
        daily_cost, daily_calls = usage_summary
        usage_status = "Available"

    if gmail is None:
        gmail = load_gmail_status(
            request.app.state.runtime,
            request.app.state.web_settings,
            context,
        )
    # The bell's first count comes with the page (cached like the rest of the
    # shell); the bell then refreshes itself every 60 s.
    unread_count = cache.get_unread(context.user_id) if context.user_id is not None else 0
    if unread_count is None:
        unread_count = 0
        with contextlib.suppress(Exception), request.app.state.runtime.unit_of_work() as uow:
            unread_count = request.app.state.runtime.notifications(uow.session).unread_count(
                context.user_id
            )
            cache.put_unread(context.user_id, unread_count)
    extraction_config = request.app.state.runtime.settings.extraction_config
    extraction_provider_label = {
        "openai": "OpenAI",
        "gemini": "Gemini",
    }.get(extraction_config.provider, extraction_config.provider.title())
    extraction_api_key = (
        request.app.state.runtime.settings.openai_api_key
        if extraction_config.provider == "openai"
        else request.app.state.runtime.settings.gemini_api_key
    )
    email = context.user_email or ""
    local = email.split("@", 1)[0]
    parts = [part for part in local.replace(".", " ").replace("_", " ").split() if part]
    if len(parts) >= 2:
        initials = (parts[0][0] + parts[1][0]).upper()
    elif local:
        initials = local[:2].upper()
    else:
        initials = "OP"

    agent_visible = (
        Capability.AGENT_USE in context.capabilities
        and request.app.state.runtime.agent_settings.enabled
    )
    return {
        "nav_items": visible,
        "agent_visible": agent_visible,
        "settings_visible": settings_visible,
        "active_path": request.url.path,
        "page_title": PAGE_TITLES.get(request.url.path, "TNI COI Platform"),
        "asset_version": request.app.state.web_settings.asset_version,
        "identity_email": context.user_email,
        "identity_initials": initials,
        "role_label": "Admin" if context.is_admin else "Operator",
        "csrf_token": request.state.web_session.csrf_token,
        "gmail": gmail,
        "extraction_provider_label": extraction_provider_label,
        "extraction_status": "Configured" if extraction_api_key else "Not configured",
        "usage_visible": usage_visible,
        "usage_status": usage_status,
        "daily_cost": daily_cost,
        "daily_calls": daily_calls,
        "unread_count": unread_count,
        "notification_poll_seconds": request.app.state.web_settings.notification_poll_seconds,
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
