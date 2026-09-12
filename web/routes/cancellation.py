"""Create Cancellation Request routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.document_issuances import (
    DOCUMENT_KIND_CANCELLATION,
    record_document_issuance,
)
from core.application.dto.coi import CoiPolicyContext
from core.application.dto.policies import PolicySearchQuery
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from core.telemetry import new_correlation_id
from modules.cancellation import CancellationGenerator
from modules.cancellation.generator import (
    agency_code_for_carrier,
    default_account_type_label,
    safe_cancellation_pdf_filename,
)
from web.pdfjs import pdfjs_available
from web.htmx import HTMX_VARY_HEADERS, wants_fragment_response
from web.presenters.cancellation import (
    CancellationPage,
    CancellationPreviewPanel,
    present_cancellation,
    present_preview,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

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
        return date.today()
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
            PolicySearchQuery(query=query, page=1, page_size=10)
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
                default_policy_type = default_account_type_label(getattr(policy_orm, "account_type", None))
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
                    default_policy_type = default_account_type_label(getattr(policy_orm, "account_type", None))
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
        notice = "That policy was not found. Search again or open Create Cancellation from the sidebar."

    cancellation = present_cancellation(
        search_query=query,
        selected_policy_id=parsed_id,
        policy=policy_ctx,
        search_items=tuple(search_result.items),
        default_policy_type=default_policy_type,
        agency_code=agency_code,
        missing_policy=missing_policy,
        notice=notice,
        default_cancellation_date=date.today().isoformat(),
    )
    preview: CancellationPreviewPanel
    if parsed_id is not None and policy_ctx is not None:
        preview = _build_cancellation_preview(
            request,
            context,
            parsed_id,
            {
                "policy_type": default_policy_type,
                "cancellation_date": date.today(),
            },
        )
    else:
        preview = CancellationPreviewPanel(
            ok=False,
            preview_href="",
            download_href="",
            filename="",
            errors=(),
            warnings=(),
            has_last_good=False,
        )
    return cancellation, preview


def _render_cancellation(
    request: Request,
    context: RequestContext,
    cancellation: CancellationPage,
    preview: CancellationPreviewPanel,
    *,
    page_template: str = "pages/create_cancellation.html",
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
    shell.update({
        "page_title": "Create Cancellation",
        "cancellation": cancellation,
        "preview": preview,
    })
    return templates.TemplateResponse(
        request=request,
        name=page_template,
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


@router.get("/cancellation/create/alt", response_class=HTMLResponse)
def cancellation_alt_page(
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
    return _render_cancellation(
        request,
        context,
        cancellation,
        preview,
        page_template="pages/create_cancellation_alt.html",
    )


@router.get("/cancellation/create/search", response_class=HTMLResponse)
def cancellation_search(
    request: Request,
    query: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        portfolio = request.app.state.runtime.portfolio(uow.session, actor=context.actor)
        search_result = portfolio.list_policy_summaries(
            PolicySearchQuery(query=query, page=1, page_size=10)
        )
    cancellation = present_cancellation(
        search_query=query,
        selected_policy_id=None,
        policy=None,
        search_items=tuple(search_result.items),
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
        policy = request.app.state.runtime.portfolio(uow.session, actor=context.actor).get_policy_by_id(policy_id)
        if policy is None:
            return CancellationPreviewPanel(
                ok=False,
                preview_href="",
                download_href="",
                filename="",
                errors=("That policy was not found.",),
                warnings=(),
                has_last_good=False,
            )

        base_payload = request.app.state.runtime.coi_workflow(
            uow.session,
            actor=context.actor,
        ).build_generation_payload(policy)
        payload = dict(base_payload)
        payload.update(overlay)

        validation_errors: list[str] = []
        if not str(payload.get("insured_name") or "").strip():
            validation_errors.append("Insured name is required.")
        if not str(payload.get("policy_number") or "").strip():
            validation_errors.append("Policy number is required.")
        if validation_errors:
            return CancellationPreviewPanel(
                ok=False,
                preview_href="",
                download_href="",
                filename="",
                errors=tuple(validation_errors),
                warnings=(),
                has_last_good=False,
            )

        try:
            pdf = CancellationGenerator().generate(payload)
            generation_error = None
        except Exception as exc:
            pdf = None
            generation_error = str(exc)

        if pdf is None or generation_error:
            return CancellationPreviewPanel(
                ok=False,
                preview_href="",
                download_href="",
                filename="",
                errors=(generation_error or "The cancellation request could not be generated.",),
                warnings=(),
                has_last_good=False,
            )

        preview_key = str(uuid4())
        request.app.state.runtime.artifact_store().put(
            preview_key,
            pdf,
            content_type="application/pdf",
        )
        correlation_id = new_correlation_id("cancellation")
        delivery = request.app.state.runtime.coi_delivery(uow.session, actor=context.actor)
        policy_id_for_url = int(policy.id)
        delivery.record_coi_audit(
            "cancellation.generated",
            "success",
            policy_id=policy_id_for_url,
            correlation_id=correlation_id,
            category="document",
            metadata={
                "source": "cancellation_pdf",
                "byte_count": len(pdf),
            },
        )
        uow.commit()

    filename = safe_cancellation_pdf_filename(
        str(payload.get("insured_name") or ""),
        str(payload.get("policy_number") or ""),
    )
    return present_preview(
        preview_key=preview_key,
        filename=filename,
        policy_id=policy_id_for_url,
        insured_name=str(payload.get("insured_name") or ""),
        correlation_id=correlation_id,
    )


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
        return templates.TemplateResponse(
            request=request,
            name="fragments/create_cancellation_preview.html",
            context={
                "preview": CancellationPreviewPanel(
                    ok=False,
                    preview_href="",
                    download_href="",
                    filename="",
                    errors=("Select a policy to preview a cancellation request.",),
                    warnings=(),
                    has_last_good=False,
                ),
                "pdfjs_available": pdfjs_available(),
            },
            status_code=200,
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
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_cancellation_preview.html",
        context={
            "preview": preview,
            "pdfjs_available": pdfjs_available(),
        },
    )


@router.get("/cancellation/create/artifact/{key}")
def cancellation_artifact(
    key: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    try:
        pdf = request.app.state.runtime.artifact_store().get(key)
    except Exception as exc:
        raise ResourceNotFoundError("That preview is no longer available.") from exc
    return Response(
        content=bytes(pdf),
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(pdf)),
        },
    )


@router.get("/cancellation/create/artifact/{key}/download")
def cancellation_download(
    key: str,
    request: Request,
    policy_id: str = Query(...),
    insured_name: str = Query(""),
    correlation_id: str = Query(""),
    context: RequestContext = Depends(require_http_capability(Capability.CANCELLATION_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    if parsed_id is None:
        raise ApplicationValidationError("A valid policy id is required.")

    try:
        pdf = request.app.state.runtime.artifact_store().get(key)
    except Exception as exc:
        raise ResourceNotFoundError("That preview is no longer available.") from exc

    filename = safe_cancellation_pdf_filename(insured_name, str(parsed_id))

    with request.app.state.runtime.unit_of_work() as uow:
        policy = request.app.state.runtime.portfolio(uow.session, actor=context.actor).get_policy_by_id(parsed_id)
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")

        delivery = request.app.state.runtime.coi_delivery(uow.session, actor=context.actor)
        delivery.record_coi_audit(
            "cancellation.downloaded",
            "success",
            policy_id=policy.id,
            correlation_id=correlation_id,
            category="document",
            metadata={
                "source": "cancellation_pdf",
                "byte_count": len(pdf),
                "artifact_key": key,
            },
        )
        record_document_issuance(
            uow.session,
            policy=policy,
            document_kind=DOCUMENT_KIND_CANCELLATION,
            holder_name=insured_name,
            delivery_channel="single_pdf",
            actor_user_id=context.actor.user_id if context.actor else None,
            actor_email=context.actor.email if context.actor else None,
            correlation_id=correlation_id,
        )
        uow.commit()

    return Response(
        content=bytes(pdf),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(pdf)),
        },
    )
