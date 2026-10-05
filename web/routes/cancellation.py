"""Create Cancellation Request routes."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core import business_time
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.policies import PolicySearchQuery
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from core.application.letter_documents import LetterDocumentService
from modules.cancellation.generator import (
    agency_code_for_carrier,
    default_account_type_label,
)
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.pdfjs import pdfjs_available
from web.presenters.cancellation import (
    CancellationPage,
    CancellationPreviewPanel,
    present_cancellation,
    present_preview,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability
from web.security.origins import require_same_origin_navigation

# Form fields that overlay the policy's stored values in a letter.
_POLICY_FIELDS = (
    "insured_name",
    "insured_address",
    "insured_city",
    "insured_state_code",
    "insured_zip",
    "carrier_name",
    "naic_number",
)

router = APIRouter(tags=["create-cancellation"])
templates = Jinja2Templates(directory="web/templates")


def _parse_policy_id(raw: str | int | None) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApplicationValidationError(
            "A valid policy id is required.",
            field_errors=(FieldError("policy_id", "Enter a valid policy id."),),
        ) from None
    if value < 1:
        raise ApplicationValidationError(
            "A valid policy id is required.",
            field_errors=(FieldError("policy_id", "Enter a valid policy id."),),
        )
    return value


def _parse_cancellation_date(raw: str | None) -> date:
    if not raw:
        return business_time.today()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ApplicationValidationError(
            "Cancellation date is not valid.",
            field_errors=(FieldError("cancellation_date", "Use YYYY-MM-DD format."),),
        ) from exc


def _is_htmx(request: Request) -> bool:
    return wants_fragment_response(request)


def _hx_workspace_response(response, *, push_url: str):
    response.headers["HX-Push-Url"] = push_url
    response.headers["Vary"] = HTMX_VARY_HEADERS
    return response


def _cancellation_redirect_url(*, policy_id: int | None, query: str = "") -> str:
    params: list[tuple[str, str]] = []
    if policy_id is not None:
        params.append(("policy_id", str(policy_id)))
    if query:
        params.append(("query", query))
    return f"/cancellation/create?{urlencode(params)}" if params else "/cancellation/create"


def _build_cancellation_page(
    request: Request,
    context: RequestContext,
    *,
    policy_id: int | None,
    query: str,
) -> tuple[CancellationPage, CancellationPreviewPanel]:
    parsed_id = policy_id
    default_policy_type = ""
    agency_code = ""
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        search_result = portfolio.list_policy_summaries(
            PolicySearchQuery(query=query, sort="relevance", page=1, page_size=10)
        )
        policy_ctx = None
        policy_orm = None
        missing_policy = False
        if parsed_id is not None:
            policy_orm = portfolio.get_policy_by_id(parsed_id)
            if policy_orm is not None:
                policy_ctx = request.app.state.runtime.coi_query(
                    uow.session,
                    actor=context.actor,
                ).policy_context(parsed_id)
                default_policy_type = default_account_type_label(
                    getattr(policy_orm, "account_type", None)
                )
                base_payload = request.app.state.runtime.coi_workflow(
                    uow.session,
                    actor=context.actor,
                ).build_generation_payload(policy_orm)
                agency_code = agency_code_for_carrier(
                    base_payload.get("carrier_name"),
                    base_payload.get("display_carrier_name"),
                    base_payload.get("underwriter_name"),
                )
            else:
                missing_policy = True
        elif not query:
            recent = portfolio.list_policy_summaries(
                PolicySearchQuery(query="", page=1, page_size=1)
            )
            if recent.items:
                first = recent.items[0]
                parsed_id = int(first.id)
                policy_orm = portfolio.get_policy_by_id(parsed_id)
                if policy_orm is not None:
                    policy_ctx = request.app.state.runtime.coi_query(
                        uow.session,
                        actor=context.actor,
                    ).policy_context(parsed_id)
                    default_policy_type = default_account_type_label(
                        getattr(policy_orm, "account_type", None)
                    )
                    base_payload = request.app.state.runtime.coi_workflow(
                        uow.session,
                        actor=context.actor,
                    ).build_generation_payload(policy_orm)
                    agency_code = agency_code_for_carrier(
                        base_payload.get("carrier_name"),
                        base_payload.get("display_carrier_name"),
                        base_payload.get("underwriter_name"),
                    )

    notice = ""
    if missing_policy:
        notice = (
            "That policy was not found. Search again or open Create Cancellation from the sidebar."
        )

    cancellation = present_cancellation(
        search_query=query,
        selected_policy_id=parsed_id,
        policy=policy_ctx,
        search_items=tuple(search_result.items),
        search_total=search_result.total_items,
        default_policy_type=default_policy_type,
        agency_code=agency_code,
        missing_policy=missing_policy,
        notice=notice,
        default_cancellation_date=business_time.today().isoformat(),
    )
    # Rendering the page only reads. A preview stores a PDF, a fingerprint and
    # an audit event, so it is made by the CSRF-protected preview POST when the
    # user asks for it, never by opening (or being linked to) this page.
    preview = CancellationPreviewPanel(
        ok=False,
        preview_href="",
        download_href="",
        filename="",
        errors=(),
        warnings=(),
        has_last_good=False,
        can_preview=parsed_id is not None and policy_ctx is not None,
    )
    return cancellation, preview


def _render_cancellation(
    request: Request,
    context: RequestContext,
    cancellation: CancellationPage,
    preview: CancellationPreviewPanel,
):
    if _is_htmx(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/create_cancellation_workspace.html",
            context={
                "cancellation": cancellation,
                "preview": preview,
                "csrf_token": request.state.web_session.csrf_token,
            },
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Create Cancellation",
            "cancellation": cancellation,
            "preview": preview,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/create_cancellation.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/cancellation/create", response_class=HTMLResponse)
def cancellation_page(
    request: Request,
    policy_id: str | None = None,
    query: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cancellation, preview = _build_cancellation_page(
        request,
        context,
        policy_id=parsed_id,
        query=query,
    )
    return _render_cancellation(request, context, cancellation, preview)


@router.get("/cancellation/create/search", response_class=HTMLResponse)
def cancellation_search(
    request: Request,
    query: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        search_result = portfolio.list_policy_summaries(
            PolicySearchQuery(query=query, sort="relevance", page=1, page_size=10)
        )
    cancellation = present_cancellation(
        search_query=query,
        selected_policy_id=None,
        policy=None,
        search_items=tuple(search_result.items),
        search_total=search_result.total_items,
        default_policy_type="",
        agency_code="",
    )
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_cancellation_policy_search_results.html",
        context={
            "cancellation": cancellation,
            "csrf_token": request.state.web_session.csrf_token,
        },
    )


@router.post("/cancellation/create/select-policy")
def cancellation_select_policy(
    request: Request,
    policy_id: str = Form(...),
    query: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    redirect_url = _cancellation_redirect_url(policy_id=parsed_id, query=query)
    if _is_htmx(request):
        cancellation, preview = _build_cancellation_page(
            request,
            context,
            policy_id=parsed_id,
            query=query,
        )
        return _hx_workspace_response(
            _render_cancellation(request, context, cancellation, preview),
            push_url=redirect_url,
        )
    return RedirectResponse(redirect_url, status_code=303)


def _build_cancellation_preview(
    request: Request,
    context: RequestContext,
    policy_id: int,
    overlay: dict[str, str | date],
) -> CancellationPreviewPanel:
    """Generate a cancellation request preview and return a panel."""
    with request.app.state.runtime.unit_of_work() as uow:
        letter = LetterDocumentService(
            uow.session,
            request.app.state.runtime.artifact_store(),
            actor=context.actor,
        ).generate("cancellation", policy_id, overlay)
        if letter.ok:
            uow.commit()
    if not letter.ok:
        return CancellationPreviewPanel(
            ok=False,
            preview_href="",
            download_href="",
            filename="",
            errors=letter.errors,
            warnings=(),
            has_last_good=False,
            can_preview=True,
        )
    return present_preview(
        preview_key=letter.preview_key,
        filename=letter.filename,
        policy_id=letter.policy_id,
        insured_name=letter.insured_name,
        correlation_id=letter.correlation_id,
    )


def _cancellation_preview_response(
    request: Request,
    context: RequestContext,
    preview: CancellationPreviewPanel,
    *,
    policy_id: int | None,
    submitted: dict[str, str | date | None] | None = None,
):
    """The preview panel for HTMX; the whole page for a native form submit.

    The page shows what was submitted (the preview was made from it), not the
    policy's stored values, so working input survives a failed preview too.
    """
    if _is_htmx(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/create_cancellation_preview.html",
            context={"preview": preview, "pdfjs_available": pdfjs_available()},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    page, _ = _build_cancellation_page(request, context, policy_id=policy_id, query="")
    values = submitted or {}
    if page.policy is not None:
        fields = {key: values[key] for key in _POLICY_FIELDS if key in values}
        page = replace(page, policy=replace(page.policy, **fields))
    submitted_date = values.get("cancellation_date")
    page = replace(
        page,
        default_policy_type=str(values.get("policy_type") or page.default_policy_type),
        default_cancellation_date=(
            submitted_date.isoformat()
            if isinstance(submitted_date, date)
            else page.default_cancellation_date
        ),
    )
    preview = replace(preview, native=True, can_preview=page.policy is not None)
    return _render_cancellation(request, context, page, preview)


@router.post("/cancellation/create/preview", response_class=HTMLResponse)
def cancellation_preview(
    request: Request,
    policy_id: str = Form(...),
    insured_name: str = Form(""),
    insured_address: str = Form(""),
    insured_city: str = Form(""),
    insured_state_code: str = Form(""),
    insured_zip: str = Form(""),
    carrier_name: str = Form(""),
    naic_number: str = Form(""),
    policy_type: str = Form(""),
    cancellation_date: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    if parsed_id is None:
        return _cancellation_preview_response(
            request,
            context,
            CancellationPreviewPanel(
                ok=False,
                preview_href="",
                download_href="",
                filename="",
                errors=("Select a policy to preview a cancellation request.",),
                warnings=(),
                has_last_good=False,
            ),
            policy_id=None,
        )

    overlay: dict[str, str | date] = {
        "insured_name": insured_name,
        "insured_address": insured_address,
        "insured_city": insured_city,
        "insured_state_code": insured_state_code,
        "insured_zip": insured_zip,
        "carrier_name": carrier_name,
        "naic_number": naic_number,
        "policy_type": policy_type,
        "cancellation_date": _parse_cancellation_date(cancellation_date),
    }
    preview = _build_cancellation_preview(request, context, parsed_id, overlay)
    return _cancellation_preview_response(
        request, context, preview, policy_id=parsed_id, submitted=overlay
    )


@router.get("/cancellation/create/artifact/{key}")
def cancellation_artifact(
    key: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        loaded = LetterDocumentService(
            uow.session, request.app.state.runtime.artifact_store(), actor=context.actor
        ).load("cancellation", key)
    if loaded is None:
        raise ResourceNotFoundError("That preview is no longer available.")
    return Response(
        content=loaded.pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(loaded.pdf)),
        },
    )


@router.get(
    "/cancellation/create/artifact/{key}/download",
    dependencies=[Depends(require_same_origin_navigation)],
)
def cancellation_download(
    key: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    """Serve the stored PDF and record its first download as an issuance.

    Every detail of the issuance comes from the stored preview, so the URL
    carries nothing but the preview id. The first download moves the policy to
    Pending Cancellations and notifies people, so a request another site
    started is refused before anything is recorded.
    """
    with request.app.state.runtime.unit_of_work() as uow:
        service = LetterDocumentService(
            uow.session, request.app.state.runtime.artifact_store(), actor=context.actor
        )
        loaded = service.load("cancellation", key)
        if loaded is None:
            raise ResourceNotFoundError("That preview is no longer available.")
        if service.record_download(loaded):
            uow.commit()
        pdf = loaded.pdf
        filename = loaded.filename

    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(pdf)),
        },
    )
