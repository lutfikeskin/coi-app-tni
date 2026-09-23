"""Authenticated Gmail OAuth connection boundary."""

from __future__ import annotations

from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.audit import AuditActor
from core.logger import logger
from web.presenters.gmail import load_gmail_status
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/gmail", tags=["gmail-connection"])
templates = Jinja2Templates(directory="web/templates")
_ALLOWED_RETURNS = frozenset({"/dashboard", "/coi/create"})


def safe_gmail_return(value: str | None) -> str:
    return value if value in _ALLOWED_RETURNS else "/dashboard"


def _actor(context: RequestContext) -> AuditActor:
    return context.actor or AuditActor(
        user_id=context.user_id,
        email=context.user_email or "",
        role=context.role.value if context.role is not None else "user",
    )


@router.get("/status", response_class=HTMLResponse)
def gmail_status(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.GMAIL_CONNECT)),
):
    status = load_gmail_status(
        request.app.state.runtime,
        request.app.state.web_settings,
        context,
    )
    return templates.TemplateResponse(
        request=request,
        name="fragments/gmail_status.html",
        context={"gmail": status, "csrf_token": request.state.web_session.csrf_token},
    )


@router.post("/connect")
async def gmail_connect(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.GMAIL_CONNECT)),
):
    settings = request.app.state.web_settings
    config = settings.gmail_oauth_config
    return_to = safe_gmail_return(request.query_params.get("return_to"))
    if config is None:
        return RedirectResponse(f"{return_to}?gmail=unconfigured", status_code=303)

    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        workflow = runtime.auth_workflow(uow.session)
        user = workflow.current_user(context.user_id)
        if user is None or not user.google_subject:
            workflow.record_auth_event(
                "gmail.connect_started",
                "failure",
                actor=_actor(context),
                object_id=context.user_id,
                metadata={"provider": "google", "reason_code": "identity_unavailable"},
            )
            uow.commit()
            return RedirectResponse(f"{return_to}?gmail=identity_unavailable", status_code=303)
        authorization_url = workflow.build_gmail_connect_url(
            gmail_config=config,
            app_user_email=str(user.email),
            redirect_after=return_to,
            app_user_id=context.user_id,
            web_session_id=request.state.web_session.id,
        )
        workflow.record_auth_event(
            "gmail.connect_started",
            "success",
            actor=_actor(context),
            object_id=context.user_id,
            metadata={"provider": "google", "return_route_name": return_to},
        )
        uow.commit()
    return RedirectResponse(authorization_url, status_code=303)


@router.get("/callback")
async def gmail_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    context: RequestContext = Depends(require_http_capability(Capability.GMAIL_CONNECT)),
):
    runtime = request.app.state.runtime
    settings = request.app.state.web_settings
    config = settings.gmail_oauth_config
    if config is None:
        return RedirectResponse("/dashboard?gmail=unconfigured", status_code=303)
    if error or not code or not state:
        return RedirectResponse("/dashboard?gmail=cancelled", status_code=303)

    try:
        with runtime.unit_of_work() as uow:
            workflow = runtime.auth_workflow(uow.session)
            user = workflow.current_user(context.user_id)
            if user is None or not user.google_subject:
                raise ValueError("identity_unavailable")
            result = workflow.store_gmail_authorization(
                code=code,
                state=state,
                gmail_config=config,
                app_user_id=context.user_id,
                expected_email=str(user.email),
                expected_subject=str(user.google_subject),
                encryption_key=settings.gmail_token_encryption_key,
                web_session_id=request.state.web_session.id,
            )
            workflow.record_auth_event(
                "gmail.connect",
                "success",
                actor=_actor(context),
                object_id=context.user_id,
                metadata={"provider": "google"},
            )
            uow.commit()
        request.app.state.shell_status_cache.invalidate_gmail(context.user_id)
        return RedirectResponse(
            f"{safe_gmail_return(result.redirect_after)}?gmail=connected",
            status_code=303,
        )
    except Exception as exc:
        # Class name only: provider errors can carry tokens or identity values.
        logger.warning(f"Gmail callback failed: {type(exc).__name__}")
        with runtime.unit_of_work() as uow:
            runtime.auth_workflow(uow.session).record_auth_event(
                "gmail.connect",
                "failure",
                actor=_actor(context),
                object_id=context.user_id,
                metadata={"provider": "google", "reason_code": "callback_failed"},
            )
            uow.commit()
        return RedirectResponse("/dashboard?gmail=error", status_code=303)


@router.post("/disconnect")
async def gmail_disconnect(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.GMAIL_CONNECT)),
):
    form = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    return_to = safe_gmail_return((form.get("return_to") or [None])[0])
    if (form.get("confirm") or [""])[0] != "disconnect":
        return RedirectResponse(f"{return_to}?gmail=confirmation_required", status_code=303)

    settings = request.app.state.web_settings
    config = settings.gmail_oauth_config
    if config is None:
        return RedirectResponse(f"{return_to}?gmail=unconfigured", status_code=303)
    runtime = request.app.state.runtime
    try:
        with runtime.unit_of_work() as uow:
            runtime.auth_workflow(uow.session).disconnect_gmail(
                app_user_id=context.user_id,
                encryption_key=settings.gmail_token_encryption_key,
                oauth_config=config,
                actor=_actor(context),
            )
            uow.commit()
        request.app.state.shell_status_cache.invalidate_gmail(context.user_id)
        result = "disconnected"
    except Exception:
        result = "disconnect_error"
    return RedirectResponse(f"{return_to}?{urlencode({'gmail': result})}", status_code=303)
