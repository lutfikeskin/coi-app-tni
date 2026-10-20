"""Inbox triage (shadow mode): the shared mailbox, what was flagged, and verdicts."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError
from core.application.inbox_triage import MailboxAuthorizationError
from core.application.inbox_triage.review import PAGE_SIZE, VIEWS
from core.audit import AuditActor
from core.logger import logger
from core.platform.inbox_triage_scheduler import check_inbox_now
from web.htmx import is_htmx_request
from web.presenters.inbox_triage import (
    check_notice,
    check_query,
    mailbox_notice,
    present_mailbox,
    present_metrics,
    present_row,
    present_rows,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability, require_recent_http_capability

router = APIRouter(prefix="/admin/inbox-triage", tags=["inbox-triage"])
templates = Jinja2Templates(directory="web/templates")
MANAGE = require_http_capability(Capability.INBOX_TRIAGE_MANAGE)
# Connecting or disconnecting grants or removes read access to a shared
# mailbox, so it needs a recent sign-in.
MANAGE_RECENT = require_recent_http_capability(Capability.INBOX_TRIAGE_MANAGE)
PAGE_PATH = "/admin/inbox-triage"


def _actor(context: RequestContext) -> AuditActor:
    return context.actor or AuditActor(
        user_id=context.user_id,
        email=context.user_email or "",
        role=context.role.value if context.role is not None else "user",
    )


def _page_url(**params) -> str:
    params = {key: value for key, value in params.items() if value not in ("", None)}
    return f"{PAGE_PATH}?{urlencode(params)}" if params else PAGE_PATH


def _view_and_page(view: str, page: int | str) -> tuple[str, int]:
    try:
        number = max(1, min(int(page), 1000))
    except (TypeError, ValueError):
        number = 1
    return (view if view in VIEWS else "requests"), number


@router.get("", response_class=HTMLResponse)
def inbox_triage_page(
    request: Request,
    view: str = "requests",
    page: str = "1",
    context: RequestContext = Depends(MANAGE),
):
    view, number = _view_and_page(view, page)
    runtime = request.app.state.runtime
    settings = runtime.inbox_triage_settings
    with runtime.unit_of_work() as uow:
        review = runtime.inbox_triage_review(uow.session, context)
        rows, has_more = review.list(view, page=number)
        policies = review.policies_for(rows)
        metrics = review.metrics(days=7)
        store = runtime.inbox_mailbox_store(uow.session)
        status = store.status(settings.mailbox) if store is not None and settings.mailbox else None
        row_views = present_rows(rows, policies, mailbox=settings.mailbox)
    params = dict(request.query_params)
    shell = build_shell_context(request, context)
    shell.update(
        page_title="Inbox Triage",
        settings=settings,
        connect_ready=runtime.inbox_oauth_config() is not None,
        mailbox=present_mailbox(status),
        metrics=present_metrics(metrics),
        rows=row_views,
        view=view,
        page=number,
        page_size=PAGE_SIZE,
        has_more=has_more,
        prev_href=_page_url(view=view, page=number - 1) if number > 1 else "",
        next_href=_page_url(view=view, page=number + 1) if has_more else "",
        notices=[
            notice
            for notice in (
                mailbox_notice(params.get("mailbox", "")),
                check_notice(params),
            )
            if notice is not None
        ],
    )
    return templates.TemplateResponse(
        request=request, name="pages/inbox_triage.html", context=shell
    )


@router.post("/connect")
def connect_mailbox(request: Request, context: RequestContext = Depends(MANAGE_RECENT)):
    runtime = request.app.state.runtime
    config = runtime.inbox_oauth_config()
    mailbox = runtime.inbox_triage_settings.mailbox
    if config is None or not mailbox:
        return RedirectResponse(_page_url(mailbox="unconfigured"), status_code=303)
    with runtime.unit_of_work() as uow:
        url = runtime.inbox_mailbox_connection(uow.session).build_connect_url(
            config=config,
            mailbox=mailbox,
            app_user_id=context.user_id,
            web_session_id=request.state.web_session.id,
        )
        uow.commit()
    return RedirectResponse(url, status_code=303)


@router.get("/callback")
def connect_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    context: RequestContext = Depends(MANAGE),
):
    runtime = request.app.state.runtime
    config = runtime.inbox_oauth_config()
    mailbox = runtime.inbox_triage_settings.mailbox
    if config is None or not mailbox:
        return RedirectResponse(_page_url(mailbox="unconfigured"), status_code=303)
    if error or not code or not state:
        return RedirectResponse(_page_url(mailbox="cancelled"), status_code=303)
    try:
        with runtime.unit_of_work() as uow:
            runtime.inbox_mailbox_connection(uow.session).complete(
                config=config,
                mailbox=mailbox,
                code=code,
                state=state,
                app_user_id=context.user_id,
                web_session_id=request.state.web_session.id,
                actor=_actor(context),
            )
            uow.commit()
    except MailboxAuthorizationError as exc:
        # The code only: provider errors can carry tokens or identity values.
        logger.warning(f"Inbox triage mailbox connect failed: {exc.code}")
        with runtime.unit_of_work() as uow:
            runtime.inbox_mailbox_connection(uow.session).record_failure(
                mailbox=mailbox, reason_code=exc.code, actor=_actor(context)
            )
            uow.commit()
        return RedirectResponse(_page_url(mailbox=exc.code), status_code=303)
    return RedirectResponse(_page_url(mailbox="connected"), status_code=303)


@router.post("/disconnect")
def disconnect_mailbox(
    request: Request,
    confirm: str = Form(""),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    if confirm != "disconnect":
        return RedirectResponse(_page_url(mailbox="confirmation_required"), status_code=303)
    runtime = request.app.state.runtime
    config = runtime.inbox_oauth_config()
    mailbox = runtime.inbox_triage_settings.mailbox
    if config is None or not mailbox:
        return RedirectResponse(_page_url(mailbox="unconfigured"), status_code=303)
    with runtime.unit_of_work() as uow:
        revoked = runtime.inbox_mailbox_connection(uow.session).disconnect(
            config=config, mailbox=mailbox, actor=_actor(context)
        )
        uow.commit()
    result = "disconnected" if revoked else "disconnect_partial"
    return RedirectResponse(_page_url(mailbox=result), status_code=303)


@router.post("/check")
def check_now(request: Request, context: RequestContext = Depends(MANAGE)):
    result = check_inbox_now(request.app.state.runtime)
    return RedirectResponse(_page_url(**check_query(result)), status_code=303)


@router.post("/messages/{row_id}/review", response_class=HTMLResponse)
def review_message(
    row_id: int,
    request: Request,
    field: str = Form(...),
    value: str = Form(...),
    view: str = Form("requests"),
    page: str = Form("1"),
    context: RequestContext = Depends(MANAGE),
):
    view, number = _view_and_page(view, page)
    runtime = request.app.state.runtime
    mailbox = runtime.inbox_triage_settings.mailbox
    error = ""
    with runtime.unit_of_work() as uow:
        review = runtime.inbox_triage_review(uow.session, context)
        try:
            row = review.record_verdict(row_id, field=field, value=value)
            uow.commit()
        except ApplicationValidationError as exc:
            uow.rollback()
            error = exc.detail
            row = review.get(row_id)
        row_view = present_row(
            row, review.policies_for([row]).get(row.matched_policy_id or 0), mailbox=mailbox
        )
    if not is_htmx_request(request):
        return RedirectResponse(_page_url(view=view, page=number), status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="fragments/inbox_triage_row.html",
        context={
            "row": row_view,
            "view": view,
            "page": number,
            "row_error": error,
            "csrf_token": request.state.web_session.csrf_token,
        },
        status_code=422 if error else 200,
        headers={"Vary": "HX-Request"},
    )
