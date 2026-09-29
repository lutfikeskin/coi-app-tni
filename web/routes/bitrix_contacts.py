"""Admin Bitrix Contacts: preview deal contacts, confirm, then apply."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from core.application.authorization import Capability
from core.application.bitrix_preview_store import BitrixContactPreviewStore
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from integrations.bitrix.contact_import import ADOPTABLE
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.presenters.bitrix_contacts import (
    AppliedView,
    BitrixContactsPageView,
    present_apply_result,
    present_bitrix_contacts_page,
)
from web.routes.bitrix import load_bitrix_sync_view, templates
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["bitrix"])
logger = logging.getLogger(__name__)

PAGE_PATH = "/admin/bitrix-contacts"
WORKSPACE_FRAGMENT = "fragments/bitrix_contacts_workspace.html"


def _store(request: Request) -> BitrixContactPreviewStore:
    return request.app.state.bitrix_contact_preview_store


def _tenant_id(context: RequestContext) -> int:
    tenant_id = context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ApplicationValidationError(
            "Bitrix contact import requires trusted tenant context.",
            field_errors=(FieldError("tenant", "Trusted tenant context is required."),),
        )
    return int(tenant_id)


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _page(
    request: Request,
    *,
    selected_adoptions: set[int] | None = None,
    adopt_all: bool = False,
    notice: str | None = None,
    notice_tone: str = "neutral",
    applied: AppliedView | None = None,
) -> BitrixContactsPageView:
    stored = _store(request).get(request.state.web_session.id)
    return present_bitrix_contacts_page(
        connected=bool(resolve_bitrix_webhook_url(request.app.state.runtime.settings)),
        preview=stored.preview if stored is not None else None,
        preview_token=stored.preview_token if stored is not None else "",
        selected_adoptions=selected_adoptions,
        adopt_all=adopt_all,
        notice=notice,
        notice_tone=notice_tone,
        applied=applied,
    )


def _render(
    request: Request,
    context: RequestContext,
    page: BitrixContactsPageView,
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
            "page_title": "Bitrix Contacts",
            "page": page,
            "csrf_token": csrf_token,
            "bitrix": load_bitrix_sync_view(request, context),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/bitrix_contacts.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get(PAGE_PATH, response_class=HTMLResponse)
def bitrix_contacts_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    return _render(request, context, _page(request))


@router.post(f"{PAGE_PATH}/preview", response_class=HTMLResponse)
def bitrix_contacts_preview(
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
            preview = runtime.bitrix_contact_import(uow.session, actor=context.actor).fetch_preview(
                client, tenant_id=tenant_id
            )
    except Exception:
        logger.exception("Bitrix contact preview failed")
        page = _page(request, notice="Preview failed. Try again.", notice_tone="error")
        return _render(request, context, page, status_code=500)

    _store(request).put(request.state.web_session.id, preview)
    if preview.complete:
        notice, tone = f"Checked {len(preview.rows):,} policies.", "success"
    else:
        notice, tone = (
            "Bitrix could not be read in full. Rows it could not answer are marked for review; "
            "preview again before applying if you can.",
            "error",
        )
    return _render(request, context, _page(request, notice=notice, notice_tone=tone))


@router.post(f"{PAGE_PATH}/apply", response_class=HTMLResponse)
def bitrix_contacts_apply(
    request: Request,
    preview_token: str = Form(""),
    confirm: str = Form(""),
    adopt_all: str = Form(""),
    adopt: list[str] = Form(default_factory=list),
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    tenant_id = _tenant_id(context)
    selected = {int(raw) for raw in (value.strip() for value in adopt) if raw.isdigit()}
    all_adoptions = _truthy(adopt_all)

    store = _store(request)
    stored = store.get(request.state.web_session.id)
    if stored is None or stored.preview_token != (preview_token or "").strip():
        page = _page(
            request,
            notice="This preview is stale or expired. Preview again.",
            notice_tone="error",
        )
        return _render(request, context, page, status_code=409)
    if not _truthy(confirm):
        page = _page(
            request,
            selected_adoptions=selected,
            adopt_all=all_adoptions,
            notice="Check the box to apply.",
            notice_tone="error",
        )
        return _render(request, context, page, status_code=422)

    adoptable = {row.policy_id for row in stored.preview.rows if row.status == ADOPTABLE}
    chosen = adoptable if all_adoptions else selected & adoptable
    try:
        with runtime.unit_of_work() as uow:
            result = runtime.bitrix_contact_import(uow.session, actor=context.actor).apply(
                stored.preview,
                tenant_id=tenant_id,
                selected_adoptions=chosen,
                correlation_id=context.correlation_id,
            )
    except Exception:
        logger.exception("Bitrix contact import failed")
        page = _page(
            request,
            selected_adoptions=selected,
            adopt_all=all_adoptions,
            notice="Apply failed. Rows finished before the failure were kept; preview again.",
            notice_tone="error",
        )
        return _render(request, context, page, status_code=500)

    store.clear(request.state.web_session.id)
    numbers = {row.policy_id: row.policy_number for row in stored.preview.rows}
    return _render(request, context, _page(request, applied=present_apply_result(result, numbers)))
