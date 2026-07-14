"""Wave 0 application authentication and access-status routes."""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import UserRole
from core.audit import AuditActor
from core.database import AppUser
from web.security.cookies import clear_session_cookie, set_session_cookie

router = APIRouter(tags=["authentication"])
templates = Jinja2Templates(directory="web/templates")
_LOGIN_CSRF_COOKIE = "coi_login_csrf"


def safe_return_target(value: str | None, *, fallback: str = "/dashboard") -> str:
    target = (value or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    return target


def _login_csrf(request: Request) -> str:
    return request.cookies.get(_LOGIN_CSRF_COOKIE) or secrets.token_urlsafe(32)


def _set_login_csrf(response, token: str, request: Request) -> None:
    settings = request.app.state.web_settings
    response.set_cookie(
        _LOGIN_CSRF_COOKIE,
        token,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
        path="/",
    )


@router.get("/", response_class=HTMLResponse)
def auth_gate(request: Request, next: str | None = None):
    context = request.state.context
    if context.user_id is not None:
        return RedirectResponse(safe_return_target(next), status_code=303)

    csrf_token = _login_csrf(request)
    settings = request.app.state.web_settings
    response = templates.TemplateResponse(
        request=request,
        name="auth/sign_in.html",
        context={
            "csrf_token": csrf_token,
            "next_target": safe_return_target(next),
            "google_enabled": bool(settings.google_client_id and settings.google_client_secret),
            "local_login_enabled": bool(settings.local_password and not settings.is_production),
            "error": request.query_params.get("error"),
        },
    )
    _set_login_csrf(response, csrf_token, request)
    return response


@router.get("/auth/login")
def google_login_unavailable(request: Request, next: str | None = None):
    settings = request.app.state.web_settings
    if not settings.google_client_id or not settings.google_client_secret:
        return RedirectResponse("/?error=google_unavailable", status_code=303)
    return RedirectResponse(
        "/?error=google_not_implemented&next=" + safe_return_target(next),
        status_code=303,
    )


@router.post("/auth/local-login")
async def local_login(request: Request):
    settings = request.app.state.web_settings
    if settings.is_production or not settings.local_password:
        return RedirectResponse("/?error=invalid_login", status_code=303)

    form = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    supplied_csrf = (form.get("_csrf") or [""])[0]
    cookie_csrf = request.cookies.get(_LOGIN_CSRF_COOKIE) or ""
    supplied_password = (form.get("password") or [""])[0]
    next_target = safe_return_target((form.get("next") or [None])[0])
    if not cookie_csrf or not hmac.compare_digest(cookie_csrf, supplied_csrf):
        return RedirectResponse("/?error=invalid_login", status_code=303)
    if not hmac.compare_digest(settings.local_password, supplied_password):
        return RedirectResponse("/?error=invalid_login", status_code=303)

    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        user = (
            uow.session.query(AppUser)
            .filter(AppUser.email == settings.local_admin_email)
            .one_or_none()
        )
        now = datetime.utcnow()
        if user is None:
            user = AppUser(
                email=settings.local_admin_email,
                name="Local administrator",
                domain=settings.local_admin_email.rsplit("@", 1)[-1],
                role="admin",
                status="approved",
                approved_by="LOCAL_DEVELOPMENT",
                approved_at=now,
                created_at=now,
            )
            uow.session.add(user)
            uow.session.flush()
        else:
            user.role = "admin"
            user.status = "approved"
        user.last_login_at = now
        user.last_seen_at = now
        user.updated_at = now
        created = runtime.web_sessions(
            uow.session,
            absolute_hours=settings.session_absolute_hours,
            idle_minutes=settings.session_idle_minutes,
        ).create(int(user.id), now=now)
        actor = AuditActor(user_id=int(user.id), email=user.email, role="admin")
        runtime.auth_workflow(uow.session).record_auth_event(
            "auth.login",
            "success",
            actor=actor,
            object_id=int(user.id),
            metadata={"provider": "local_development", "status": "approved"},
        )
        uow.commit()

    response = RedirectResponse(next_target, status_code=303)
    set_session_cookie(response, created.raw_token, settings)
    response.delete_cookie(_LOGIN_CSRF_COOKIE, path="/")
    return response


@router.post("/auth/logout")
def logout(request: Request):
    settings = request.app.state.web_settings
    resolved = request.state.web_session
    runtime = request.app.state.runtime
    if resolved is not None:
        with runtime.unit_of_work() as uow:
            runtime.web_sessions(uow.session).revoke_by_id(resolved.id, "logout")
            actor = AuditActor(
                user_id=resolved.app_user_id,
                email=resolved.email,
                role=resolved.role.value,
            )
            runtime.auth_workflow(uow.session).record_auth_event(
                "auth.logout",
                "success",
                actor=actor,
                object_id=resolved.app_user_id,
                metadata={"provider": "application"},
            )
            uow.commit()
    response = RedirectResponse("/", status_code=303)
    clear_session_cookie(response, settings)
    return response
