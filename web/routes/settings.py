"""Capability-guarded administration settings workspace."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm.exc import NoResultFound

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.extraction_contract import EXTRACTION_MODEL, ROUTING_MODEL
from core.backup_bundle import BackupBundleError
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability


router = APIRouter(tags=["settings"])
templates = Jinja2Templates(directory="web/templates")


def _store(request: Request):
    return request.app.state.prepared_backup_store


def _load_settings(request: Request, context: RequestContext) -> dict:
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        admin = runtime.admin(uow.session, context=context)
        overview = admin.user_approval_overview(context.user_email or "")
        users = {
            "pending": [
                {"id": user.id, "email": user.email, "name": user.name, "domain": user.domain}
                for user in overview.pending
            ],
            "recent": [
                {
                    "email": user.email,
                    "name": user.name,
                    "domain": user.domain,
                    "role": user.role,
                    "status": user.status,
                    "last_seen_at": user.last_seen_at,
                }
                for user in overview.recent
            ],
        }
        usage = runtime.usage(uow.session).get_today_summary()
    prepared = _store(request).get(request.state.web_session.id)
    return {
        "overview": users,
        "daily_cost": usage[0],
        "daily_calls": usage[1],
        "gemini_configured": bool(runtime.settings.gemini_api_key),
        "extraction_model": EXTRACTION_MODEL,
        "routing_model": ROUTING_MODEL,
        "event_retention_days": runtime.settings.event_retention_days,
        "audit_retention_days": runtime.settings.audit_retention_days,
        "prepared_backup": prepared,
    }


def _render_page(request: Request, context: RequestContext, *, notice: dict | None = None):
    shell = build_shell_context(request, context)
    shell.update(_load_settings(request, context))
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
    data = _load_settings(request, context)
    data.update({"csrf_token": request.state.web_session.csrf_token, "notice": notice})
    return templates.TemplateResponse(
        request=request,
        name=f"fragments/settings_{name}.html",
        context=data,
        status_code=status_code,
    )


@router.get("/admin/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    return _render_page(request, context)


@router.post("/admin/settings/users/{user_id}/{action}", response_class=HTMLResponse)
def update_user(
    user_id: int,
    action: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    if action not in {"approve", "deny"}:
        return _render_fragment(request, context, "users", notice={"kind": "error", "message": "Unknown user action."}, status_code=400)
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            admin = request.app.state.runtime.admin(uow.session, context=context)
            operation = admin.approve_app_user if action == "approve" else admin.deny_app_user
            result = operation(user_id, context.user_email or "")
            uow.commit()
    except NoResultFound:
        return _render_fragment(request, context, "users", notice={"kind": "error", "message": "This user is no longer available."}, status_code=409)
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
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USAGE)),
):
    if confirm != "reset":
        return _render_fragment(request, context, "usage", notice={"kind": "error", "message": "Confirm the reset before continuing."}, status_code=400)
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.admin(uow.session, context=context).reset_daily_usage_meter()
        uow.commit()
    request.app.state.shell_status_cache.invalidate_usage()
    return _render_fragment(request, context, "usage", notice={"kind": "success" if result.success else "error", "message": result.message}, status_code=200 if result.success else 500)


@router.post("/admin/settings/retention/{target}", response_class=HTMLResponse)
def purge_retention(
    target: str,
    request: Request,
    confirm: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_RETENTION)),
):
    if target not in {"telemetry", "audit"} or confirm != target:
        return _render_fragment(request, context, "retention", notice={"kind": "error", "message": "Confirm the cleanup before continuing."}, status_code=400)
    with request.app.state.runtime.unit_of_work() as uow:
        admin = request.app.state.runtime.admin(uow.session, context=context)
        result = admin.purge_telemetry() if target == "telemetry" else admin.purge_audit()
        uow.commit()
    return _render_fragment(request, context, "retention", notice={"kind": "success", "message": result.message})


@router.post("/admin/settings/backup/prepare", response_class=HTMLResponse)
def prepare_backup(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_BACKUP)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            prepared = request.app.state.runtime.backup(uow.session, context=context).prepare_unified_backup_file()
        _store(request).put(
            request.state.web_session.id,
            path=prepared.path,
            filename=prepared.filename,
            size_bytes=prepared.size_bytes,
            created_at=prepared.created_at,
        )
        notice = {"kind": "success", "message": "Backup prepared and ready to download."}
        status = 200
    except BackupBundleError as exc:
        notice = {"kind": "error", "message": str(exc)}
        status = 400
    return _render_fragment(request, context, "backup", notice=notice, status_code=status)


@router.post("/admin/settings/backup/discard", response_class=HTMLResponse)
def discard_backup(
    request: Request,
    token: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_BACKUP)),
):
    removed = _store(request).clear(request.state.web_session.id, token=token)
    message = "Prepared backup discarded." if removed else "The prepared backup is no longer available."
    return _render_fragment(request, context, "backup", notice={"kind": "success" if removed else "error", "message": message}, status_code=200 if removed else 404)


@router.get("/admin/settings/backup/{token}/download")
def download_backup(
    token: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_BACKUP)),
):
    session_id = request.state.web_session.id
    entry = _store(request).get(session_id, token=token)
    if entry is None:
        return Response("Prepared backup is unavailable or expired.", status_code=404, media_type="text/plain")
    try:
        content = entry.path.read_bytes()
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.backup(uow.session, context=context).record_backup_export(
                "admin.backup_exported",
                metadata={"source": "unified_backup", "size_bytes": entry.size_bytes},
            )
            uow.commit()
    finally:
        _store(request).clear(session_id, token=token)
    return Response(
        content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{entry.filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )
