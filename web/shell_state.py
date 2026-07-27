"""Shared presentation state for the Jinja and React application shells."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from core.application.authorization import Capability
from core.application.context import RequestContext
from web.presenters.gmail import GmailStatusView, load_gmail_status


@dataclass(frozen=True)
class NavItem:
    """A presentation destination guarded by a backend capability."""

    key: str
    label: str
    href: str
    capability: Capability
    group: str = "primary"


@dataclass(frozen=True)
class UsageStatusView:
    """Safe, noncritical usage data displayed by application shells."""

    state: str
    label: str
    daily_cost: float | None = None
    daily_calls: int | None = None


@dataclass(frozen=True)
class ShellState:
    """Detached, display-safe state shared by presentation adapters."""

    navigation: tuple[NavItem, ...]
    settings_visible: bool
    page_title: str
    identity_email: str
    role_label: str
    csrf_token: str
    gmail: GmailStatusView
    gemini_state: str
    gemini_label: str
    usage: UsageStatusView


NAV_ITEMS = (
    NavItem("dashboard", "Dashboard", "/dashboard", Capability.POLICY_READ),
    NavItem(
        "process-policies",
        "Process Policies",
        "/policies/process",
        Capability.POLICY_WRITE,
    ),
    NavItem("database", "Database", "/database", Capability.POLICY_READ),
    NavItem("create-coi", "Create COI", "/coi/create", Capability.COI_COMPOSE),
    NavItem(
        "bitrix-premiums",
        "Bitrix Premiums",
        "/admin/bitrix-premiums",
        Capability.BITRIX_MANAGE,
        "admin",
    ),
    NavItem(
        "telemetry",
        "Telemetry",
        "/admin/telemetry",
        Capability.TELEMETRY_READ,
        "admin",
    ),
    NavItem(
        "audit-log",
        "Audit Log",
        "/admin/audit-log",
        Capability.AUDIT_READ,
        "admin",
    ),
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

_SETTINGS_CAPABILITIES = frozenset(
    {
        Capability.ADMIN_USERS,
        Capability.ADMIN_SECRETS,
        Capability.ADMIN_USAGE,
        Capability.ADMIN_RETENTION,
        Capability.ADMIN_BACKUP,
        Capability.ADMIN_RESTORE,
    }
)


def load_shell_state(request: Request, context: RequestContext) -> ShellState:
    """Load shell state while degrading noncritical integrations safely."""

    navigation = tuple(
        item for item in NAV_ITEMS if item.capability in context.capabilities
    )
    settings_visible = bool(_SETTINGS_CAPABILITIES.intersection(context.capabilities))

    usage = UsageStatusView(state="unavailable", label="Usage unavailable")
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            service = request.app.state.runtime.usage(uow.session)
            usage = UsageStatusView(
                state="available",
                label="Usage available",
                daily_cost=float(service.get_daily_usage()),
                daily_calls=int(service.get_todays_call_count()),
            )
    except Exception:
        pass

    gmail = load_gmail_status(
        request.app.state.runtime,
        request.app.state.web_settings,
        context,
    )
    gemini_configured = bool(request.app.state.runtime.settings.gemini_api_key)
    resolved = request.state.web_session

    return ShellState(
        navigation=navigation,
        settings_visible=settings_visible,
        page_title=PAGE_TITLES.get(request.url.path, "TNI COI Platform"),
        identity_email=context.user_email or "",
        role_label="Admin" if context.is_admin else "Operator",
        csrf_token=resolved.csrf_token,
        gmail=gmail,
        gemini_state="configured" if gemini_configured else "unconfigured",
        gemini_label="Configured" if gemini_configured else "Not configured",
        usage=usage,
    )
