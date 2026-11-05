"""Admin Bitrix Cancellations: preview canceled deals, pick reasons, confirm, apply."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from core.application.authorization import Capability
from core.application.bitrix_preview_store import BitrixCancellationPreviewStore
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.presenters.bitrix_cancellations import (
    BitrixCancellationsPageView,
    present_bitrix_cancellations_page,
)
from web.routes.bitrix import load_bitrix_sync_view, templates
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["bitrix"])
logger = logging.getLogger(__name__)

PAGE_PATH = "/admin/bitrix-cancellations"
WORKSPACE_FRAGMENT = "fragments/bitrix_cancellations_workspace.html"


def _store(request: Request) -> BitrixCancellationPreviewStore:
    return request.app.state.bitrix_cancellation_preview_store


def _tenant_id(context: RequestContext) -> int:
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Bitrix cancellation import requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    return int(tenant_id)


def _page(request: Request, **kwargs) -> BitrixCancellationsPageView:
    stored = _store(request).get(request.state.web_session.id)
    return present_bitrix_cancellations_page(
        connected=bool(resolve_bitrix_webhook_url(request.app.state.runtime.settings)),
        preview=stored.preview if stored is not None else None,
        preview_token=stored.preview_token if stored is not None else "",
        **kwargs,
    )


def _render(
    request: Request,
    context: RequestContext,
    page: BitrixCancellationsPageView,
    *,
    status_code: int = 200,
) -> HTMLResponse:
    csrf_token = request.state.web_session.csrf_token
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name=WORKSPACE_FRAGMENT,
            context={"page": page, "csrf_token": csrf_token},
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Bitrix Cancellations",
            "page": page,
            "csrf_token": csrf_token,
            "bitrix": load_bitrix_sync_view(request, context),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/bitrix_cancellations.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get(PAGE_PATH, response_class=HTMLResponse)
def bitrix_cancellations_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    return _render(request, context, _page(request))


@router.post(f"{PAGE_PATH}/preview", response_class=HTMLResponse)
def bitrix_cancellations_preview(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    tenant_id = _tenant_id(context)
    if not resolve_bitrix_webhook_url(runtime.settings):
        page = _page(
            request,
            notice="Bitrix is not connected. Add BITRIX_WEBHOOK_URL, then try again.",
            notice_tone="error",
        )
        return _render(request, context, page)
    try:
        client = runtime.bitrix_client()
        with runtime.unit_of_work() as uow:
            preview = runtime.bitrix_cancellation_import(
                uow.session, actor=context.actor
            ).fetch_preview(client, tenant_id=tenant_id)
    except Exception:
        logger.exception("Bitrix cancellation preview failed")
        page = _page(request, notice="Preview failed. Try again.", notice_tone="error")
        return _render(request, context, page, status_code=500)
    _store(request).put(request.state.web_session.id, preview)
    if preview.complete:
        notice = (
            f"Read {preview.canceled_deals:,} canceled deals; "
            f"{len(preview.rows):,} match a policy here."
        )
        tone = "success"
    else:
        notice = "Bitrix could not be read in full. Preview again before applying."
        tone = "error"
    return _render(request, context, _page(request, notice=notice, notice_tone=tone))


@router.post(f"{PAGE_PATH}/apply", response_class=HTMLResponse)
def bitrix_cancellations_apply(
    request: Request,
    preview_token: str = Form(""),
    confirm: str = Form(""),
    row_deal_id: list[str] = Form(default_factory=list),
    row_reason: list[str] = Form(default_factory=list),
    row_comment: list[str] = Form(default_factory=list),
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    tenant_id = _tenant_id(context)
    # Keyed by Bitrix deal: each row is one deal, even if two share a policy.
    choices: dict[str, tuple[str, str]] = {}
    for raw_id, reason, comment in zip(row_deal_id, row_reason, row_comment, strict=False):
        if raw_id.strip().isdigit():
            choices[raw_id.strip()] = (reason.strip(), comment)

    store = _store(request)
    stored = store.get(request.state.web_session.id)
    if stored is None or stored.preview_token != (preview_token or "").strip():
        page = _page(
            request, notice="This preview is stale or expired. Preview again.", notice_tone="error"
        )
        return _render(request, context, page, status_code=409)
    if not stored.preview.complete:
        page = _page(
            request,
            choices=choices,
            notice="This preview came from an incomplete Bitrix read. Preview again.",
            notice_tone="error",
        )
        return _render(request, context, page, status_code=409)
    if str(confirm).strip().lower() not in {"1", "true", "yes", "on"}:
        page = _page(
            request, choices=choices, notice="Check the box to apply.", notice_tone="error"
        )
        return _render(request, context, page, status_code=422)

    actor_user_id = context.actor.user_id if context.actor is not None else None
    try:
        with runtime.unit_of_work() as uow:
            result = runtime.bitrix_cancellation_import(uow.session, actor=context.actor).apply(
                stored.preview,
                tenant_id=tenant_id,
                choices=choices,
                actor_user_id=actor_user_id,
                correlation_id=context.correlation_id,
            )
    except Exception:
        logger.exception("Bitrix cancellation import failed")
        page = _page(
            request,
            choices=choices,
            notice="Apply failed. Rows finished before the failure were kept; preview again.",
            notice_tone="error",
        )
        return _render(request, context, page, status_code=500)
    store.clear(request.state.web_session.id)
    numbers = {row.policy_id: row.policy_number for row in stored.preview.rows}
    return _render(request, context, _page(request, applied=result, policy_numbers=numbers))
