"""Admin Bitrix premium sync, preview, export, and confirm-apply."""

from __future__ import annotations

import csv
import io
import logging
from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.bitrix_preview_store import BitrixPreviewStore
from core.application.context import RequestContext
from core.audit import AuditActor
from core.platform.bitrix_config import resolve_bitrix_webhook_url
from core.platform.bitrix_scheduler import run_bitrix_sync_once
from core.spreadsheet_safety import spreadsheet_safe_row
from integrations.bitrix.client import BitrixApiError
from integrations.bitrix.premium_import import (
    BitrixRecheck,
    recheck_with_bitrix,
    with_bitrix_changes,
)
from integrations.bitrix.preview_support import (
    apply_candidates,
    filter_matches,
    match_rows,
)
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response, wants_partial_page
from web.presenters.bitrix import (
    DEFAULT_MAX_RECORDS,
    BitrixPageView,
    apply_result_notice_tone,
    format_apply_result_notice,
    format_sync_result_notice,
    present_bitrix_criteria,
    present_bitrix_page,
    present_bitrix_sync_status,
    present_number_issues,
    sync_result_notice_tone,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["bitrix"])
templates = Jinja2Templates(directory="web/templates")
logger = logging.getLogger(__name__)


def _actor(context: RequestContext) -> AuditActor | None:
    return context.actor


def _preview_store(request: Request) -> BitrixPreviewStore:
    return request.app.state.bitrix_preview_store


def _truthy(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_criteria(
    *,
    max_records: str = "",
    status: str = "All",
    changed_only: str | bool = False,
    fetch_all: str | bool = False,
    stage_mode: str = "sold",
    premium_mode: str = "with_premium",
    settings,
):
    try:
        parsed_max = int(str(max_records).strip() or DEFAULT_MAX_RECORDS)
    except ValueError:
        parsed_max = DEFAULT_MAX_RECORDS
    return present_bitrix_criteria(
        settings,
        max_records=parsed_max,
        status=status or "All",
        changed_only=_truthy(changed_only),
        fetch_all=_truthy(fetch_all),
        stage_mode=stage_mode or "sold",
        premium_mode=premium_mode or "with_premium",
    )


def load_bitrix_sync_view(request: Request, context: RequestContext):
    """Sync status for the shared Bitrix header on every tab."""
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        sync = runtime.bitrix_sync(uow.session, actor=_actor(context))
        summary = sync.latest_run_summary()
        sync_running = sync.has_active_run()
    return present_bitrix_sync_status(runtime.settings, summary, sync_running=sync_running)


@router.get("/admin/bitrix")
def bitrix_hub(
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    """The Bitrix area opens on its first tab."""
    return RedirectResponse("/admin/bitrix-premiums", status_code=303)


def _load_page(
    request: Request,
    context: RequestContext,
    *,
    criteria=None,
    status: str | None = None,
    changed_only: bool | None = None,
    sync_notice: str | None = None,
    sync_notice_tone: str = "neutral",
    preview_notice: str | None = None,
    preview_notice_tone: str = "neutral",
) -> BitrixPageView:
    runtime = request.app.state.runtime
    store = _preview_store(request)
    stored = store.get(request.state.web_session.id)
    with runtime.unit_of_work() as uow:
        sync = runtime.bitrix_sync(uow.session, actor=_actor(context))
        summary = sync.latest_run_summary()
        sync_running = sync.has_active_run()
    return present_bitrix_page(
        runtime.settings,
        summary,
        stored,
        sync_running=sync_running,
        sync_notice=sync_notice,
        sync_notice_tone=sync_notice_tone,
        criteria=criteria,
        preview_notice=preview_notice,
        preview_notice_tone=preview_notice_tone,
        status=status,
        changed_only=changed_only,
    )


def _render_page(
    request: Request,
    context: RequestContext,
    page: BitrixPageView,
    *,
    status_code: int = 200,
    fragment: str | None = None,
) -> HTMLResponse:
    csrf_token = request.state.web_session.csrf_token
    if wants_fragment_response(request):
        name = fragment or "fragments/bitrix_preview_workspace.html"
        if fragment == "fragments/bitrix_sync_status.html":
            context_data: dict[str, Any] = {"bitrix": page.sync, "csrf_token": csrf_token}
        else:
            context_data = {"page": page, "csrf_token": csrf_token}
        return templates.TemplateResponse(
            request=request,
            name=name,
            context=context_data,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        issues = runtime.bitrix_sync(uow.session, actor=_actor(context)).number_issues()
    shell.update(
        {
            "page_title": "Bitrix Premiums",
            "page": page,
            "bitrix": page.sync,
            "csrf_token": csrf_token,
            "number_issues": present_number_issues(runtime.settings, issues),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/bitrix_premiums.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/admin/bitrix-premiums", response_class=HTMLResponse)
def bitrix_premiums_page(
    request: Request,
    status: str = "All",
    changed_only: str = "0",
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    changed = _truthy(changed_only)
    page = _load_page(
        request,
        context,
        status=status or "All",
        changed_only=changed,
        criteria=present_bitrix_criteria(
            request.app.state.runtime.settings,
            status=status or "All",
            changed_only=changed,
        ),
    )
    fragment = None
    if wants_partial_page(request):
        fragment = "fragments/bitrix_preview_results.html"
    return _render_page(request, context, page, fragment=fragment)


@router.post("/admin/bitrix-premiums/sync", response_class=HTMLResponse)
def bitrix_sync_now(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    with runtime.unit_of_work() as uow:
        sync = runtime.bitrix_sync(uow.session, actor=_actor(context))
        if sync.has_active_run():
            page = _load_page(
                request,
                context,
                sync_notice=(
                    "A Bitrix sync is already running. "
                    "Wait for it to finish before starting another."
                ),
                sync_notice_tone="error",
            )
            # Force sync_running true in presented sync panel.
            page = BitrixPageView(
                sync=present_bitrix_sync_status(
                    runtime.settings,
                    sync.latest_run_summary(),
                    sync_running=True,
                    notice=page.sync.notice,
                    notice_tone="error",
                ),
                criteria=page.criteria,
                results=page.results,
            )
            return _render_page(
                request,
                context,
                page,
                status_code=409,
                fragment="fragments/bitrix_sync_status.html",
            )

    try:
        result = run_bitrix_sync_once(runtime, runtime.engine)
    except Exception:
        logger.exception("Bitrix sync failed")
        page = _load_page(
            request,
            context,
            sync_notice="Sync failed. Try again.",
            sync_notice_tone="error",
        )
        return _render_page(
            request,
            context,
            page,
            status_code=500,
            fragment="fragments/bitrix_sync_status.html",
        )

    if result is None:
        page = _load_page(
            request,
            context,
            sync_notice="Bitrix is not connected. Add BITRIX_WEBHOOK_URL, then try again.",
            sync_notice_tone="error",
        )
        return _render_page(
            request,
            context,
            page,
            fragment="fragments/bitrix_sync_status.html",
        )

    page = _load_page(
        request,
        context,
        sync_notice=format_sync_result_notice(result),
        sync_notice_tone=sync_result_notice_tone(result),
    )
    return _render_page(
        request,
        context,
        page,
        fragment="fragments/bitrix_sync_status.html",
    )


@router.post("/admin/bitrix-premiums/preview", response_class=HTMLResponse)
def bitrix_fetch_preview(
    request: Request,
    max_records: str = Form(""),
    status: str = Form("All"),
    changed_only: str = Form(""),
    fetch_all: str = Form(""),
    stage_mode: str = Form("sold"),
    premium_mode: str = Form("with_premium"),
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    criteria = _parse_criteria(
        max_records=max_records,
        status=status,
        changed_only=changed_only,
        fetch_all=fetch_all,
        stage_mode=stage_mode,
        premium_mode=premium_mode,
        settings=runtime.settings,
    )
    if not resolve_bitrix_webhook_url(runtime.settings):
        page = _load_page(
            request,
            context,
            criteria=criteria,
            preview_notice="Bitrix is not connected. Add BITRIX_WEBHOOK_URL, then try again.",
            preview_notice_tone="error",
        )
        return _render_page(request, context, page)

    try:
        client = runtime.bitrix_client()
        stage_ids = client.sold_stage_ids() if criteria.stage_mode == "sold" else None
        stage_fallback_notice = None
        if criteria.stage_mode == "sold" and not stage_ids:
            stage_fallback_notice = (
                "No sold/AOR Bitrix stages were discovered; fetching all stages instead."
            )
            stage_ids = None
        with runtime.unit_of_work() as uow:
            matches = runtime.bitrix_premium_import(
                uow.session,
                actor=_actor(context),
            ).fetch_preview(
                client,
                max_records=None if criteria.fetch_all else criteria.max_records,
                stage_ids=stage_ids,
                require_premium=criteria.premium_mode == "with_premium",
            )
    except Exception:
        logger.exception("Bitrix premium preview failed")
        page = _load_page(
            request,
            context,
            criteria=criteria,
            preview_notice="Fetch failed. Try again.",
            preview_notice_tone="error",
        )
        return _render_page(request, context, page, status_code=500)

    _preview_store(request).put(
        request.state.web_session.id,
        matches,
        criteria={
            "max_records": criteria.max_records,
            "status": criteria.status,
            "changed_only": criteria.changed_only,
            "fetch_all": criteria.fetch_all,
            "stage_mode": criteria.stage_mode,
            "premium_mode": criteria.premium_mode,
        },
    )
    notice = stage_fallback_notice or f"Loaded {len(matches):,} records."
    page = _load_page(
        request,
        context,
        criteria=criteria,
        status=criteria.status,
        changed_only=criteria.changed_only,
        preview_notice=notice,
        preview_notice_tone="neutral" if stage_fallback_notice else "success",
    )
    return _render_page(request, context, page)


@router.get("/admin/bitrix-premiums/export.csv")
def bitrix_export_preview(
    request: Request,
    status: str = "All",
    changed_only: str = "0",
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    stored = _preview_store(request).get(request.state.web_session.id)
    if stored is None:
        return Response(status_code=410, content="Preview expired. Fetch again.")
    filtered = filter_matches(
        stored.matches,
        status=status if status else "All",
        changed_only=_truthy(changed_only),
    )
    rows = match_rows(filtered)
    buffer = io.StringIO()
    fieldnames = (
        list(rows[0].keys())
        if rows
        else [
            "Status",
            "Reason",
            "Local Policy #",
            "Bitrix Policy #",
            "Local Premium",
            "Bitrix Premium",
            "Bitrix Has Premium",
            "Changed",
            "Carrier",
            "Stage",
            "Expiration",
            "Bitrix Deal ID",
            "Local Policy ID",
        ]
    )
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(spreadsheet_safe_row(row) for row in rows)
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="bitrix_premium_preview.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/admin/bitrix-premiums/apply", response_class=HTMLResponse)
def bitrix_apply_preview(
    request: Request,
    preview_token: str = Form(""),
    confirm: str = Form(""),
    status: str = Form("All"),
    changed_only: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.BITRIX_MANAGE)),
):
    runtime = request.app.state.runtime
    store = _preview_store(request)
    stored = store.get(request.state.web_session.id)
    criteria = present_bitrix_criteria(
        runtime.settings,
        status=status or "All",
        changed_only=_truthy(changed_only),
    )
    if stored is None or stored.preview_token != (preview_token or "").strip():
        page = _load_page(
            request,
            context,
            criteria=criteria,
            preview_notice="This list is stale. Fetch again.",
            preview_notice_tone="error",
        )
        return _render_page(request, context, page, status_code=409)

    if not _truthy(confirm):
        page = _load_page(
            request,
            context,
            criteria=criteria,
            status=criteria.status,
            changed_only=criteria.changed_only,
            preview_notice="Check the box to import.",
            preview_notice_tone="error",
        )
        return _render_page(request, context, page, status_code=422)

    importable = apply_candidates(stored.matches)
    # The stored preview can be up to its TTL old. Read the deals again (before
    # any database transaction opens) and apply only those Bitrix still shows
    # as previewed. Without that answer nothing is applied.
    try:
        if importable and not resolve_bitrix_webhook_url(runtime.settings):
            raise BitrixApiError("Bitrix is not connected.")
        recheck = (
            recheck_with_bitrix(runtime.bitrix_client(), importable)
            if importable
            else BitrixRecheck(current=[], changed=[])
        )
    except Exception as exc:
        logger.warning("Bitrix premium apply could not recheck the preview: %s", type(exc).__name__)
        page = _load_page(
            request,
            context,
            criteria=criteria,
            status=criteria.status,
            changed_only=criteria.changed_only,
            preview_notice=(
                "Bitrix could not be reached to confirm the preview, so nothing was "
                "imported. Try again."
            ),
            preview_notice_tone="error",
        )
        # 409 like a stale list: the preview could not be confirmed, so the
        # workspace swaps in with the reason and keeps the preview for a retry.
        return _render_page(request, context, page, status_code=409)

    try:
        with runtime.unit_of_work() as uow:
            result = runtime.bitrix_premium_import(
                uow.session,
                actor=_actor(context),
            ).apply_auto_matches(recheck.current)
            uow.commit()
    except Exception:
        logger.exception("Bitrix premium import failed")
        page = _load_page(
            request,
            context,
            criteria=criteria,
            status=criteria.status,
            changed_only=criteria.changed_only,
            preview_notice="Import failed. Try again.",
            preview_notice_tone="error",
        )
        return _render_page(request, context, page, status_code=500)

    result = with_bitrix_changes(result, recheck.changed)
    if not result.failed_count:
        store.clear(request.state.web_session.id)
    page = _load_page(
        request,
        context,
        criteria=criteria,
        preview_notice=format_apply_result_notice(result),
        preview_notice_tone=apply_result_notice_tone(result),
    )
    return _render_page(request, context, page)
