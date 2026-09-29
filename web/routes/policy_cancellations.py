"""Cancel and reinstate policies, and the Pending Cancellations Database tab."""

from __future__ import annotations

from dataclasses import dataclass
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
from core.application.policy_cancellations import (
    PENDING_AGES,
    PENDING_DEFAULT_SORT,
    PENDING_SORTS,
    CancellationError,
    PolicyCancellationService,
)
from core.platform.bitrix_config import bitrix_portal_url
from web.htmx import HTMX_VARY_HEADERS, hx_target_id, wants_fragment_response, wants_partial_page
from web.presenters.policy_cancellations import pending_href, present_pending_cancellations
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


@dataclass(frozen=True)
class _PendingListState:
    """The list's search, waiting-time filter, sort, and page, as sent by the page."""

    query: str = ""
    age: str = ""
    sort: str = PENDING_DEFAULT_SORT
    page: int = 1

    @classmethod
    def parse(cls, *, query: str, age: str, sort: str, page: str | int) -> _PendingListState:
        try:
            number = max(1, int(page))
        except (TypeError, ValueError):
            number = 1
        return cls(
            query=(query or "").strip()[:200],
            age=age if age in PENDING_AGES else "",
            sort=sort if sort in PENDING_SORTS else PENDING_DEFAULT_SORT,
            page=number,
        )

    def href(self) -> str:
        return pending_href(query=self.query, age=self.age, sort=self.sort, page=self.page)


def _render_pending(
    request: Request,
    context: RequestContext,
    *,
    state: _PendingListState,
    notice: str | None = None,
    notice_tone: str = "success",
    failed_policy_id: int | None = None,
    failed_comment: str = "",
    failed_error: str = "",
    status_code: int = 200,
):
    tenant_id = _tenant_id(context)
    with request.app.state.runtime.unit_of_work() as uow:
        service = _service(request, uow.session, context)

        def fetch(page: int):
            return service.pending_cancellations(
                tenant_id=tenant_id,
                page=page,
                page_size=PAGE_SIZE,
                search=state.query,
                age=state.age,
                sort=state.sort,
            )

        result = fetch(state.page)
        if not result.items and state.page > 1 and result.total_items:
            # The page emptied (a policy left the list); show the last one instead.
            result = fetch(result.total_pages)
        counts = service.count_pending_by_age(tenant_id=tenant_id, search=state.query)
        queue_total = service.count_pending(tenant_id=tenant_id) if state.query else counts.all
    view = present_pending_cancellations(
        result,
        idempotency_key=str(uuid4()),
        counts=counts,
        query=state.query,
        age=state.age,
        sort=state.sort,
        notice=notice,
        notice_tone=notice_tone,
        failed_policy_id=failed_policy_id,
        failed_comment=failed_comment,
        failed_error=failed_error,
        bitrix_portal_url=bitrix_portal_url(request.app.state.runtime.settings),
    )
    content = {
        "pending": view,
        "queue_total": queue_total,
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
            name="fragments/pending_ledger_response.html",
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
    page: str = "1",
    query: str = "",
    age: str = "",
    sort: str = PENDING_DEFAULT_SORT,
    dismissed: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    notice = "Marked as not canceling. The policy left this list." if dismissed else None
    state = _PendingListState.parse(query=query, age=age, sort=sort, page=page)
    return _render_pending(request, context, state=state, notice=notice)


@router.post(f"{PENDING_PATH}/{{policy_id}}/dismiss", response_class=HTMLResponse)
def dismiss_pending_cancellation(
    policy_id: int,
    request: Request,
    version: str = Form(""),
    idempotency_key: str = Form(""),
    comment: str = Form(""),
    query: str = Form(""),
    age: str = Form(""),
    sort: str = Form(PENDING_DEFAULT_SORT),
    page: str = Form("1"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    tenant_id = _tenant_id(context)
    state = _PendingListState.parse(query=query, age=age, sort=sort, page=page)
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
            state=state,
            failed_policy_id=policy_id,
            failed_comment=comment,
            failed_error=str(exc),
            status_code=422,
        )
    except StaleVersionError as exc:
        # Show the current list; the policy may have left it.
        return _render_pending(
            request, context, state=state, notice=str(exc), notice_tone="error", status_code=409
        )
    listing = state.href()
    target = listing + ("&" if "?" in listing else "?") + "dismissed=1"
    if wants_fragment_response(request):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)
