"""Capability-guarded administration settings workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm.exc import NoResultFound

from core import business_time
from core.application.authorization import Capability
from core.application.context import RequestContext
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability, require_recent_http_capability

router = APIRouter(tags=["settings"])
templates = Jinja2Templates(directory="web/templates")

# One section shows at a time; each is its own URL (?section=), like a tab.
SETTINGS_SECTIONS = ("users", "extraction", "usage", "retention")


def _load_settings(request: Request, context: RequestContext, section: str = "users") -> dict:
    runtime = request.app.state.runtime
    extraction_config = runtime.settings.extraction_config
    extraction_provider = extraction_config.provider
    extraction_provider_label = {
        "openai": "OpenAI",
        "gemini": "Gemini",
    }.get(extraction_provider, extraction_provider.title())
    extraction_api_key = (
        runtime.settings.openai_api_key
        if extraction_provider == "openai"
        else runtime.settings.gemini_api_key
    )
    with runtime.unit_of_work() as uow:
        admin = runtime.admin(uow.session, context=context)
        overview = admin.user_approval_overview(context.user_email or "")
        users = {
            "pending": [
                {
                    "id": user.id,
                    "email": user.email,
                    "name": user.name,
                    "domain": user.domain,
                    "requested_at": business_time.to_eastern(user.created_at)
                    if user.created_at
                    else None,
                }
                for user in overview.pending
            ],
            "recent": [
                {
                    "email": user.email,
                    "name": user.name,
                    "domain": user.domain,
                    "role": user.role,
                    "status": user.status,
                    "last_seen_at": business_time.to_eastern(user.last_seen_at)
                    if user.last_seen_at
                    else None,
                }
                for user in overview.recent
            ],
        }
        usage = runtime.usage(uow.session).get_today_summary()
        # What a cleanup would delete now; counted only where it is shown.
        retention_preview = admin.retention_preview() if section == "retention" else None
    return {
        "section": section,
        "retention_preview": retention_preview,
        "overview": users,
        "daily_cost": usage[0],
        "daily_calls": usage[1],
        "extraction_provider": extraction_provider,
        "extraction_provider_label": extraction_provider_label,
        "extraction_configured": bool(extraction_api_key),
        "extraction_credential_env": extraction_config.api_key_env_var,
        "extraction_model": extraction_config.extraction_model,
        "routing_model": extraction_config.routing_model,
        "extraction_reasoning_effort": extraction_config.thinking_level,
        "extraction_pdf_detail": extraction_config.pdf_detail,
        "event_retention_days": runtime.settings.event_retention_days,
        "audit_retention_days": runtime.settings.audit_retention_days,
    }


def _render_page(
    request: Request,
    context: RequestContext,
    *,
    section: str = "users",
    notice: dict | None = None,
):
    shell = build_shell_context(request, context)
    shell.update(_load_settings(request, context, section))
    shell["notice"] = notice
    return templates.TemplateResponse(request=request, name="pages/settings.html", context=shell)


def _render_fragment(
    request: Request,
    context: RequestContext,
    name: str,
    *,
    notice: dict | None = None,
    status_code: int = 200,
):
    data = _load_settings(request, context, name)
    # The side menu shows the pending count, which an approval or denial changes.
    data.update(
        {"csrf_token": request.state.web_session.csrf_token, "notice": notice, "nav_oob": True}
    )
    return templates.TemplateResponse(
        request=request,
        name=f"fragments/settings_{name}.html",
        context=data,
        status_code=status_code,
    )


@router.get("/admin/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    section: str = "users",
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    return _render_page(
        request, context, section=section if section in SETTINGS_SECTIONS else "users"
    )


@router.post("/admin/settings/users/{user_id}/{action}", response_class=HTMLResponse)
def update_user(
    user_id: int,
    action: str,
    request: Request,
    context: RequestContext = Depends(require_recent_http_capability(Capability.ADMIN_USERS)),
):
    if action not in {"approve", "deny"}:
        return _render_fragment(
            request,
            context,
            "users",
            notice={"kind": "error", "message": "Unknown user action."},
            status_code=400,
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            admin = request.app.state.runtime.admin(uow.session, context=context)
            operation = admin.approve_app_user if action == "approve" else admin.deny_app_user
            result = operation(user_id, context.user_email or "")
            uow.commit()
    except NoResultFound:
        return _render_fragment(
            request,
            context,
            "users",
            notice={"kind": "error", "message": "This user is no longer available."},
            status_code=409,
        )
    return _render_fragment(
        request,
        context,
        "users",
        notice={"kind": "success" if result.success else "error", "message": result.message},
        status_code=200 if result.success else 403,
    )


@router.post("/admin/settings/usage/reset", response_class=HTMLResponse)
def reset_usage(
    request: Request,
    confirm: str = Form(""),
    context: RequestContext = Depends(require_recent_http_capability(Capability.ADMIN_USAGE)),
):
    if confirm != "reset":
        return _render_fragment(
            request,
            context,
            "usage",
            notice={"kind": "error", "message": "Confirm the reset before continuing."},
            status_code=400,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.admin(
            uow.session, context=context
        ).reset_daily_usage_meter()
        uow.commit()
    request.app.state.shell_status_cache.invalidate_usage()
    return _render_fragment(
        request,
        context,
        "usage",
        notice={"kind": "success" if result.success else "error", "message": result.message},
        status_code=200 if result.success else 500,
    )


@router.post("/admin/settings/retention/{target}", response_class=HTMLResponse)
def purge_retention(
    target: str,
    request: Request,
    confirm: str = Form(""),
    context: RequestContext = Depends(require_recent_http_capability(Capability.ADMIN_RETENTION)),
):
    if target not in {"telemetry", "audit"} or confirm != target:
        return _render_fragment(
            request,
            context,
            "retention",
            notice={"kind": "error", "message": "Confirm the cleanup before continuing."},
            status_code=400,
        )
    with request.app.state.runtime.unit_of_work() as uow:
        admin = request.app.state.runtime.admin(uow.session, context=context)
        result = admin.purge_telemetry() if target == "telemetry" else admin.purge_audit()
        uow.commit()
    return _render_fragment(
        request, context, "retention", notice={"kind": "success", "message": result.message}
    )
