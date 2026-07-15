"""Admin Bitrix premium sync status and Sync now."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.audit import AuditActor
from core.platform.bitrix_scheduler import run_bitrix_sync_once
from web.presenters.bitrix import (
    BitrixSyncStatusView,
    format_sync_result_notice,
    present_bitrix_sync_status,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["bitrix"])
templates = Jinja2Templates(directory="web/templates")


def _actor(context: RequestContext) -> AuditActor | None:
    return context.actor


def _load_status(
    request: Request,
    context: RequestContext,
    *,
    notice: str | None = None,
    notice_tone: str = "neutral",
) -> BitrixSyncStatusView:
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        sync = runtime.bitrix_sync(uow.session, actor=_actor(context))
        summary = sync.latest_run_summary()
        sync_running = sync.has_active_run()
    return present_bitrix_sync_status(
        runtime.settings,
        summary,
        sync_running=sync_running,
        notice=notice,
        notice_tone=notice_tone,
    )


def _render_status(
    request: Request,
    context: RequestContext,
    view: BitrixSyncStatusView,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    csrf_token = request.state.web_session.csrf_token
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/bitrix_sync_status.html",
            context={"bitrix": view, "csrf_token": csrf_token},
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Bitrix Premiums",
            "bitrix": view,
            "csrf_token": csrf_token,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/bitrix_premiums.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/admin/bitrix-premiums", response_class=HTMLResponse)
def bitrix_premiums_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    return _render_status(request, context, _load_status(request, context))


@router.post("/admin/bitrix-premiums/sync", response_class=HTMLResponse)
def bitrix_sync_now(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        sync = runtime.bitrix_sync(uow.session, actor=_actor(context))
        if sync.has_active_run():
            view = present_bitrix_sync_status(
                runtime.settings,
                sync.latest_run_summary(),
                sync_running=True,
                notice=(
                    "A Bitrix sync is already running. "
                    "Wait for it to finish before starting another."
                ),
                notice_tone="error",
            )
            return _render_status(request, context, view, status_code=409)

    try:
        result = run_bitrix_sync_once(runtime, runtime.engine)
    except Exception as exc:
        view = _load_status(
            request,
            context,
            notice=f"Bitrix sync failed: {exc}",
            notice_tone="error",
        )
        return _render_status(request, context, view, status_code=500)

    if result is None:
        view = _load_status(
            request,
            context,
            notice="Bitrix webhook URL is not configured.",
            notice_tone="error",
        )
        return _render_status(request, context, view)

    view = _load_status(
        request,
        context,
        notice=format_sync_result_notice(result),
        notice_tone="success",
    )
    return _render_status(request, context, view)
