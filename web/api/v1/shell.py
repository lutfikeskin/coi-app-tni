"""Application-shell bootstrap endpoint for React clients."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from core.application.context import RequestContext
from web.api.v1.schemas.shell import (
    ShellData,
    ShellGmailStatus,
    ShellNavigationItem,
    ShellResponse,
    ShellServiceStatus,
    ShellUsageStatus,
)
from web.security.authorization import require_http_authenticated
from web.shell_state import load_shell_state

router = APIRouter(tags=["api-v1-shell"])


@router.get("/shell", response_model=ShellResponse)
def get_shell(
    request: Request,
    context: RequestContext = Depends(require_http_authenticated),
) -> ShellResponse:
    """Return capability-filtered navigation and safe operational status."""

    state = load_shell_state(request, context)
    dashboard_enabled = "dashboard" in request.app.state.web_settings.react_enabled_workflows
    database_enabled = "database" in request.app.state.web_settings.react_enabled_workflows
    telemetry_enabled = "telemetry" in request.app.state.web_settings.react_enabled_workflows
    audit_enabled = "audit-log" in request.app.state.web_settings.react_enabled_workflows
    process_policies_enabled = (
        "process-policies" in request.app.state.web_settings.react_enabled_workflows
    )
    create_coi_enabled = "create-coi" in request.app.state.web_settings.react_enabled_workflows
    return ShellResponse(
        data=ShellData(
            navigation=[
                ShellNavigationItem(
                    key=item.key,
                    label=item.label,
                    href=(
                        "/app/dashboard" if dashboard_enabled and item.key == "dashboard"
                        else "/app/database/policies" if database_enabled and item.key == "database"
                        else "/app/telemetry" if telemetry_enabled and item.key == "telemetry"
                        else "/app/audit-log" if audit_enabled and item.key == "audit-log"
                        else (
                            "/app/policies/process"
                            if process_policies_enabled and item.key == "process-policies"
                            else (
                                "/app/coi/create"
                                if create_coi_enabled and item.key == "create-coi"
                                else item.href
                            )
                        )
                    ),
                    group=item.group,
                )
                for item in state.navigation
            ],
            settings_href="/admin/settings" if state.settings_visible else None,
            gmail=ShellGmailStatus(
                configured=state.gmail.configured,
                state=state.gmail.state,
                label=state.gmail.label,
                authorized_email=state.gmail.authorized_email,
                connect_allowed=state.gmail.connect_allowed,
                disconnect_allowed=state.gmail.disconnect_allowed,
            ),
            gemini=ShellServiceStatus(
                state=state.gemini_state,
                label=state.gemini_label,
            ),
            usage=ShellUsageStatus(
                state=state.usage.state,
                label=state.usage.label,
                daily_cost=state.usage.daily_cost,
                daily_calls=state.usage.daily_calls,
            ),
        )
    )
