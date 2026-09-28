"""Wave 0 application authentication and access-status routes."""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.app_auth import AuthConfig, IdentityRebindError
from core.audit import AuditActor
from core.database import AppUser
from core.logger import logger
from web.security.cookies import clear_session_cookie, set_session_cookie
from web.security.google_oidc import (
    build_google_authorization_url,
    exchange_google_callback,
    gmail_scope_granted,
)
from web.security.return_to import safe_return_target

router = APIRouter(tags=["authentication"])
templates = Jinja2Templates(directory="web/templates")
_LOGIN_CSRF_COOKIE = "coi_login_csrf"
_AUTH_ATTEMPT_COOKIE = "coi_auth_attempt"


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
def auth_gate(request: Request, next: str | None = None, reauth: str | None = None):
    context = request.state.context
    reauthenticating = reauth == "1"
    if context.user_id is not None and not reauthenticating:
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
            "reauth": reauthenticating,
        },
    )
    _set_login_csrf(response, csrf_token, request)
    return response


@router.get("/auth/login")
def google_login(request: Request, next: str | None = None, reauth: str | None = None):
    settings = request.app.state.web_settings
    if not (
        settings.google_client_id and settings.google_client_secret and settings.google_redirect_uri
    ):
        return RedirectResponse("/?error=google_unavailable", status_code=303)

    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        attempt = runtime.web_auth_attempts(uow.session).create(return_to=safe_return_target(next))
        uow.commit()
    response = RedirectResponse(
        build_google_authorization_url(
            settings,
            state=attempt.state,
            code_challenge=attempt.code_challenge,
            nonce=attempt.nonce,
            request_gmail=settings.gmail_oauth_config is not None,
            request_auth_time=reauth == "1",
        ),
        status_code=302,
    )
    response.set_cookie(
        _AUTH_ATTEMPT_COOKIE,
        attempt.browser_binding,
        max_age=600,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
        path="/auth/callback",
    )
    return response


@router.get("/auth/callback")
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    settings = request.app.state.web_settings
    runtime = request.app.state.runtime
    binding = request.cookies.get(_AUTH_ATTEMPT_COOKIE)
    if error or not code:
        return templates.TemplateResponse(
            request=request,
            name="auth/error.html",
            context={"message": "Google sign-in was not completed. Start a new sign-in attempt."},
            status_code=400,
        )

    with runtime.unit_of_work() as uow:
        attempt = runtime.web_auth_attempts(uow.session).consume(
            state=state,
            browser_binding=binding,
        )
        if attempt is not None:
            uow.commit()
    if attempt is None:
        return templates.TemplateResponse(
            request=request,
            name="auth/error.html",
            context={"message": "This sign-in attempt is invalid or expired. Start again."},
            status_code=400,
        )

    try:
        identity = await exchange_google_callback(
            settings,
            code=code,
            code_verifier=attempt.code_verifier,
            nonce=attempt.nonce,
        )
        if _missing_required_google_auth_time(request, identity):
            response = templates.TemplateResponse(
                request=request,
                name="auth/error.html",
                context={
                    "message": (
                        "Google did not report when you signed in, so this action cannot "
                        "confirm a recent sign-in. Ask an administrator to enable Session "
                        "age claims for the Google OAuth app."
                    )
                },
                status_code=403,
            )
            response.delete_cookie(_AUTH_ATTEMPT_COOKIE, path="/auth/callback")
            return response
        if _reused_stale_google_sign_in(request, identity):
            response = templates.TemplateResponse(
                request=request,
                name="auth/error.html",
                context={
                    "message": (
                        "Your Google sign-in is older than "
                        f"{settings.recent_auth_minutes} minutes. Sign out of your Google "
                        "account, sign in again, then retry the action."
                    )
                },
                status_code=403,
            )
            response.delete_cookie(_AUTH_ATTEMPT_COOKIE, path="/auth/callback")
            return response
        with runtime.unit_of_work() as uow:
            workflow = runtime.auth_workflow(uow.session)
            resolution = workflow.resolve_google_login(
                email=identity.email,
                name=identity.name,
                google_subject=identity.subject,
                google_issuer=identity.issuer,
                config=AuthConfig(
                    admin_emails=set(runtime.settings.admin_emails),
                    auto_approved_domains=set(runtime.settings.auto_approved_domains),
                ),
            )
            user = resolution.user
            user_id = int(user.id)
            user_email = str(user.email)
            user_role = str(user.role)
            user_status = str(user.status)
            approval_mode = str(user.approved_by or "manual")
            actor = AuditActor(user_id=user_id, email=user_email, role=user_role)
            outcome = "success" if user_status == "approved" else user_status
            workflow.record_auth_event(
                "auth.login",
                outcome,
                actor=actor,
                object_id=user_id,
                metadata={
                    "provider": "google",
                    "status": user_status,
                    "approval_mode": approval_mode,
                },
            )
            if (
                user_status == "approved"
                and resolution.prior_status != "approved"
                and approval_mode in {"ADMIN_EMAILS", "AUTO_APPROVED_DOMAINS"}
            ):
                workflow.record_auth_event(
                    "user.auto_approved",
                    "success",
                    actor=actor,
                    object_id=user_id,
                    metadata={"approval_mode": approval_mode},
                )
            created = None
            if user_status == "approved":
                created = runtime.web_sessions(
                    uow.session,
                    absolute_hours=settings.session_absolute_hours,
                    idle_minutes=settings.session_idle_minutes,
                ).create(user_id, authenticated_at=_session_authenticated_at(settings, identity))
            uow.commit()
    except IdentityRebindError:
        with runtime.unit_of_work() as uow:
            runtime.auth_workflow(uow.session).record_auth_event(
                "auth.login",
                "failure",
                metadata={"provider": "google", "reason_code": "subject_mismatch"},
            )
            uow.commit()
        response = templates.TemplateResponse(
            request=request,
            name="auth/error.html",
            context={
                "message": (
                    "This email address is already linked to a different Google account. "
                    "Ask an administrator to review the account before signing in."
                )
            },
            status_code=403,
        )
        response.delete_cookie(_AUTH_ATTEMPT_COOKIE, path="/auth/callback")
        return response
    except Exception:
        response = templates.TemplateResponse(
            request=request,
            name="auth/error.html",
            context={"message": "Google sign-in could not be verified. Start a new attempt."},
            status_code=400,
        )
        response.delete_cookie(_AUTH_ATTEMPT_COOKIE, path="/auth/callback")
        return response

    if user_status != "denied":
        # Also for a pending user: Google issues the refresh token only with
        # this first consent, so it must be kept for when access is approved.
        _store_login_gmail_consent(request, identity, actor)
    if created is not None:
        response = RedirectResponse(attempt.return_to, status_code=303)
        set_session_cookie(response, created.raw_token, settings)
    else:
        template = "auth/denied.html" if user_status == "denied" else "auth/pending.html"
        response = templates.TemplateResponse(
            request=request,
            name=template,
            context={"email": user_email},
            status_code=403 if user_status == "denied" else 202,
        )
    response.delete_cookie(_AUTH_ATTEMPT_COOKIE, path="/auth/callback")
    return response


def _missing_required_google_auth_time(request: Request, identity) -> bool:
    """True when a step-up re-sign-in must prove freshness but Google gave no auth_time."""
    settings = request.app.state.web_settings
    return (
        settings.require_google_auth_time
        and identity.authenticated_at is None
        and request.state.context.user_id is not None
    )


def _session_authenticated_at(settings, identity) -> datetime | None:
    """The sign-in time a new session should record as its recent-auth mark.

    Without ``auth_time`` the session creation time would count as a fresh
    sign-in. When the deployment requires the claim, backdate the mark past
    the recent-auth window so step-up actions ask for a real re-sign-in.
    """
    if identity.authenticated_at is not None or not settings.require_google_auth_time:
        return identity.authenticated_at
    return datetime.utcnow() - timedelta(minutes=settings.recent_auth_minutes + 1)


def _reused_stale_google_sign_in(request: Request, identity) -> bool:
    """True when a signed-in user re-signed in with a Google session that is too old.

    Only decidable when Google reports ``auth_time`` (see GoogleIdentity).
    """
    if identity.authenticated_at is None or request.state.context.user_id is None:
        return False
    window = timedelta(minutes=request.app.state.web_settings.recent_auth_minutes)
    return datetime.utcnow() - identity.authenticated_at > window


def _store_login_gmail_consent(request: Request, identity, actor: AuditActor) -> None:
    """Keep the Gmail grant from sign-in consent. Never blocks the login itself."""
    settings = request.app.state.web_settings
    runtime = request.app.state.runtime
    config = settings.gmail_oauth_config
    if config is None:
        return
    outcome = "success"
    reason_code = None
    if not gmail_scope_granted(identity.granted_scopes):
        # Declined on the consent screen (Google may then omit the refresh
        # token as well). Recorded so the decline is visible in the audit log.
        outcome, reason_code = "failure", "scope_not_granted"
    elif not identity.refresh_token:
        # Returning user: Google repeats no refresh token for an existing
        # grant, and a stored one stays valid. Nothing to record.
        return
    else:
        try:
            with runtime.unit_of_work() as uow:
                runtime.auth_workflow(uow.session).store_login_gmail_authorization(
                    app_user_id=actor.user_id,
                    expected_email=actor.email,
                    expected_subject=identity.subject,
                    gmail_config=config,
                    encryption_key=settings.gmail_token_encryption_key,
                    identity={
                        "email": identity.email,
                        "name": identity.name,
                        "sub": identity.subject,
                        "iss": identity.issuer,
                    },
                    access_token=identity.access_token,
                    refresh_token=identity.refresh_token,
                    granted_scopes=identity.granted_scopes,
                )
                uow.commit()
            request.app.state.shell_status_cache.invalidate_gmail(actor.user_id)
        except Exception as exc:
            outcome, reason_code = "failure", "login_consent_store_failed"
            # Class name only: provider errors can carry tokens or identity values.
            logger.warning(f"Gmail sign-in consent not stored: {type(exc).__name__}")
    with runtime.unit_of_work() as uow:
        metadata = {"provider": "google", "source": "login"}
        if reason_code:
            metadata["reason_code"] = reason_code
        runtime.auth_workflow(uow.session).record_auth_event(
            "gmail.connect",
            outcome,
            actor=actor,
            object_id=actor.user_id,
            metadata=metadata,
        )
        uow.commit()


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
    # Evict pages rendered for this session from the browser's HTTP cache.
    response.headers["Clear-Site-Data"] = '"cache"'
    return response
