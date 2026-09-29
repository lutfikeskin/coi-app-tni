"""Cancel and reinstate policies, and the Pending Cancellations Database tab."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    ResourceNotFoundError,
    StaleVersionError,
)
from core.application.policy_cancellations import CancellationError, PolicyCancellationService
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response, wants_partial_page
from web.presenters.policy_cancellations import present_pending_cancellations
from web.routes.database import (
    load_policy_cancellation_view,
    render_policy_detail_page,
    templates,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["policy-cancellations"])

PENDING_PATH = "/database/pending-cancellations"
PAGE_SIZE = 25


def _tenant_id(context: RequestContext) -> int:
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Cancellation requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    return int(tenant_id)


def _actor_user_id(context: RequestContext) -> int | None:
    actor = context.actor
    return int(actor.user_id) if actor is not None and actor.user_id is not None else None


def _service(request: Request, session, context: RequestContext) -> PolicyCancellationService:
    return request.app.state.runtime.policy_cancellations(session, actor=context.actor)


def _parse_date(raw: str) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _parse_version(raw: str) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return max(0, value)


def _key(raw: str) -> str:
    key = (raw or "").strip()
    return key if 0 < len(key) <= 120 else ""


def _render_card_error(
    request: Request,
    context: RequestContext,
    policy_id: int,
    *,
    form: dict,
    status_code: int,
):
    if not wants_fragment_response(request):
        return render_policy_detail_page(
            request, context, policy_id, status_code=status_code, cancellation_form=form
        )
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.portfolio(uow.session).get_policy_detail_dto(policy_id)
        if detail is None:
            raise ResourceNotFoundError(
                "The requested policy no longer exists.", error_code="policy.not_found"
            )
        view = load_policy_cancellation_view(request, context, uow.session, detail, **form)
    return templates.TemplateResponse(
        request=request,
        name="fragments/policy_cancellation_card.html",
        context={"cancellation": view, "csrf_token": request.state.web_session.csrf_token},
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _done(request: Request, policy_id: int, outcome: str) -> Response:
    target = f"/database/policies/{policy_id}?cancellation={outcome}"
    if wants_fragment_response(request):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def _apply(request, context, policy_id: int, form: dict, write) -> Response | None:
    """Run ``write(service, tenant_id)``; return an error response, or None on success."""
    tenant_id = _tenant_id(context)
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            write(_service(request, uow.session, context), tenant_id)
            uow.commit()
    except CancellationError as exc:
        return _render_card_error(
            request,
            context,
            policy_id,
            form={**form, "errors": {exc.field: str(exc)}, "message": str(exc)},
            status_code=422,
        )
    except StaleVersionError as exc:
        # Reload the current version; keep what the user typed.
        form = {k: v for k, v in form.items() if k != "idempotency_key"}
        return _render_card_error(
            request,
            context,
            policy_id,
            form={**form, "message": str(exc)},
            status_code=409,
        )
    return None


@router.post("/database/policies/{policy_id}/cancel", response_class=HTMLResponse)
def cancel_policy(
    policy_id: int,
    request: Request,
    version: str = Form(""),
    idempotency_key: str = Form(""),
    reason_code: str = Form(""),
    effective_date: str = Form(""),
    comment: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    key = _key(idempotency_key) or str(uuid4())
    form = {
        "idempotency_key": key,
        "reason_code": reason_code.strip(),
        "effective_date": effective_date.strip(),
        "comment": comment,
    }
    error = _apply(
        request,
        context,
        policy_id,
        form,
        lambda service, tenant_id: service.cancel(
            policy_id=policy_id,
            tenant_id=tenant_id,
            reason_code=reason_code.strip(),
            effective_date=_parse_date(effective_date),
            comment=comment,
            expected_version=_parse_version(version),
            idempotency_key=key,
            actor_user_id=_actor_user_id(context),
            correlation_id=context.correlation_id,
        ),
    )
    return error or _done(request, policy_id, "canceled")


@router.post("/database/policies/{policy_id}/reinstate", response_class=HTMLResponse)
def reinstate_policy(
    policy_id: int,
    request: Request,
    version: str = Form(""),
    idempotency_key: str = Form(""),
    effective_date: str = Form(""),
    comment: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    key = _key(idempotency_key) or str(uuid4())
    form = {"idempotency_key": key, "effective_date": effective_date.strip(), "comment": comment}
    error = _apply(
        request,
        context,
        policy_id,
        form,
        lambda service, tenant_id: service.reinstate(
            policy_id=policy_id,
            tenant_id=tenant_id,
            effective_date=_parse_date(effective_date),
            comment=comment,
            expected_version=_parse_version(version),
            idempotency_key=key,
            actor_user_id=_actor_user_id(context),
            correlation_id=context.correlation_id,
        ),
    )
    return error or _done(request, policy_id, "reinstated")


def _render_pending(
    request: Request,
    context: RequestContext,
    *,
    page: int = 1,
    notice: str | None = None,
    notice_tone: str = "success",
    failed_policy_id: int | None = None,
    failed_comment: str = "",
    failed_error: str = "",
    status_code: int = 200,
):
    tenant_id = _tenant_id(context)
    with request.app.state.runtime.unit_of_work() as uow:
        result = _service(request, uow.session, context).pending_cancellations(
            tenant_id=tenant_id, page=max(1, page), page_size=PAGE_SIZE
        )
    view = present_pending_cancellations(
        result,
        idempotency_key=str(uuid4()),
        notice=notice,
        notice_tone=notice_tone,
        failed_policy_id=failed_policy_id,
        failed_comment=failed_comment,
        failed_error=failed_error,
    )
    content = {
        "pending": view,
        "can_write": context.has_capability(Capability.POLICY_WRITE),
        "csrf_token": request.state.web_session.csrf_token,
        "active_database_tab": "pending_cancellations",
    }
    if wants_partial_page(request) and hx_target_id(request) == "database-page-content":
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_tab_response.html",
            context={
                **content,
                "database_content_template": "fragments/database_pending_content.html",
                "database_tab_oob": True,
                "database_tab_target": True,
            },
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/database_pending_results.html",
            context=content,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({**content, "page_title": "Pending Cancellations", "database_tab_target": True})
    return templates.TemplateResponse(
        request=request,
        name="pages/database_pending_cancellations.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get(PENDING_PATH, response_class=HTMLResponse)
def pending_cancellations(
    request: Request,
    page: int = 1,
    dismissed: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    notice = "Marked as not canceling. The policy left this list." if dismissed else None
    return _render_pending(request, context, page=page, notice=notice)


@router.post(f"{PENDING_PATH}/{{policy_id}}/dismiss", response_class=HTMLResponse)
def dismiss_pending_cancellation(
    policy_id: int,
    request: Request,
    version: str = Form(""),
    idempotency_key: str = Form(""),
    comment: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    tenant_id = _tenant_id(context)
    key = _key(idempotency_key) or str(uuid4())
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            _service(request, uow.session, context).dismiss_pending(
                policy_id=policy_id,
                tenant_id=tenant_id,
                comment=comment,
                expected_version=_parse_version(version),
                idempotency_key=key,
                actor_user_id=_actor_user_id(context),
                correlation_id=context.correlation_id,
            )
            uow.commit()
    except CancellationError as exc:
        return _render_pending(
            request,
            context,
            failed_policy_id=policy_id,
            failed_comment=comment,
            failed_error=str(exc),
            status_code=422,
        )
    except StaleVersionError as exc:
        # Show the current list; the policy may have left it.
        return _render_pending(
            request, context, notice=str(exc), notice_tone="error", status_code=409
        )
    target = f"{PENDING_PATH}?dismissed=1"
    if wants_fragment_response(request):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)
