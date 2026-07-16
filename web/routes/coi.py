"""Create COI policy selection, holder library, and single-PDF generation (Wave 4)."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.coi import CoiPageRead
from core.application.errors import ApplicationValidationError, FieldError, ResourceNotFoundError
from core.application.job_operations import JobIdempotencyConflictError
from web.presenters.coi import create_coi_redirect_url, present_create_coi, present_create_coi_job
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["create-coi"])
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


def _normalize_mode(raw: str | None) -> str:
    mode = (raw or "single").strip().lower()
    return mode if mode in {"single", "bulk"} else "single"


def _load_page(
    request: Request,
    context: RequestContext,
    *,
    policy_id: int | None,
    holder: str | None,
    mode: str,
    query: str,
    validation_errors: tuple[str, ...] = (),
    validation_warnings: tuple[str, ...] = (),
):
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=policy_id,
            holder_name=holder,
            mode=mode,
            search_query=query,
        )
    if validation_errors or validation_warnings:
        return CoiPageRead(
            mode=page.mode,
            search_query=page.search_query,
            selected_policy_id=page.selected_policy_id,
            selected_holder_name=page.selected_holder_name,
            policy=page.policy,
            holders=page.holders,
            search_results=page.search_results,
            notice=page.notice,
            missing_policy=page.missing_policy,
            validation_errors=validation_errors,
            validation_warnings=validation_warnings,
        )
    return page


def _render_create_coi(
    request: Request,
    context: RequestContext,
    page,
    *,
    notice: str = "",
    status_code: int = 200,
):
    view = present_create_coi(page, notice=notice)
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/create_coi_workspace.html",
            context={
                "coi": view,
                "csrf_token": request.state.web_session.csrf_token,
            },
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Create COI", "coi": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/create_coi.html",
        context=shell,
        status_code=status_code,
    )


def _render_job_page(request: Request, context: RequestContext, detail, *, status_code: int = 200):
    view = present_create_coi_job(detail)
    shell = build_shell_context(request, context)
    shell.update({"page_title": "COI PDF", "coi_job": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/create_coi_job.html",
        context=shell,
        status_code=status_code,
    )


@router.get("/coi/create", response_class=HTMLResponse)
def create_coi_page(
    request: Request,
    policy_id: str | None = None,
    holder: str | None = None,
    mode: str = "single",
    query: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    page = _load_page(
        request,
        context,
        policy_id=parsed_id,
        holder=(holder or "").strip() or None,
        mode=cleaned_mode,
        query=query,
    )
    notice = ""
    if page.missing_policy:
        notice = "That policy was not found. Search again or open Create COI from Dashboard."
    return _render_create_coi(request, context, page, notice=notice)


@router.get("/coi/create/search", response_class=HTMLResponse)
def create_coi_search(
    request: Request,
    query: str = "",
    policy_id: str | None = None,
    holder: str | None = None,
    mode: str = "single",
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    page = _load_page(
        request,
        context,
        policy_id=parsed_id,
        holder=(holder or "").strip() or None,
        mode=_normalize_mode(mode),
        query=query,
    )
    view = present_create_coi(page)
    return templates.TemplateResponse(
        request=request,
        name="fragments/create_coi_policy_search_results.html",
        context={
            "coi": view,
            "csrf_token": request.state.web_session.csrf_token,
        },
    )


@router.post("/coi/create/select-policy")
def create_coi_select_policy(
    request: Request,
    policy_id: str = Form(...),
    holder: str = Form(""),
    mode: str = Form("single"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    cleaned_mode = _normalize_mode(mode)
    holder_name = (holder or "").strip() or None
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=parsed_id,
            holder_name=holder_name,
            mode=cleaned_mode,
        )
    if page.missing_policy or page.policy is None:
        raise ApplicationValidationError(
            "That policy was not found.",
            field_errors=(FieldError("policy_id", "Select a policy from search results."),),
        )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=page.selected_policy_id,
            holder=page.selected_holder_name,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/select-holder")
def create_coi_select_holder(
    request: Request,
    holder: str = Form(...),
    policy_id: str = Form(""),
    mode: str = Form("single"),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    holder_name = (holder or "").strip()
    if not holder_name:
        raise ApplicationValidationError(
            "Select a certificate holder.",
            field_errors=(FieldError("holder", "Required."),),
        )
    parsed_id = _parse_policy_id(policy_id) if policy_id not in (None, "") else None
    cleaned_mode = _normalize_mode(mode)
    with request.app.state.runtime.unit_of_work() as uow:
        page = request.app.state.runtime.coi_query(
            uow.session,
            actor=context.actor,
        ).build_page(
            policy_id=parsed_id,
            holder_name=holder_name,
            mode=cleaned_mode,
        )
    if not page.selected_holder_name:
        raise ApplicationValidationError(
            "That holder is not in the library.",
            field_errors=(FieldError("holder", "Choose a holder from the library."),),
        )
    return RedirectResponse(
        create_coi_redirect_url(
            policy_id=page.selected_policy_id,
            holder=page.selected_holder_name,
            mode=cleaned_mode,
        ),
        status_code=303,
    )


@router.post("/coi/create/generate")
def create_coi_generate(
    request: Request,
    policy_id: str = Form(...),
    holder: str = Form(...),
    mode: str = Form("single"),
    coi_type: str = Form("Certificate Holder"),
    idempotency_key: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    parsed_id = _parse_policy_id(policy_id)
    assert parsed_id is not None
    holder_name = (holder or "").strip()
    cleaned_mode = _normalize_mode(mode)
    if cleaned_mode != "single":
        raise ApplicationValidationError(
            "Bulk certificate generation is not available on the web yet.",
            field_errors=(FieldError("mode", "Use single mode for web PDF generation."),),
        )
    key = (idempotency_key or "").strip() or str(uuid4())
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            outcome = request.app.state.runtime.coi_composition(
                uow.session,
                actor=context.actor,
            ).generate_single(
                policy_id=parsed_id,
                holder_name=holder_name,
                coi_type=coi_type,
                idempotency_key=key,
            )
            uow.commit()
    except JobIdempotencyConflictError as exc:
        raise ApplicationValidationError(
            str(exc) or "The idempotency key was already used for different options.",
            field_errors=(FieldError("idempotency_key", "Conflict."),),
        ) from exc

    if outcome.job is None:
        page = _load_page(
            request,
            context,
            policy_id=parsed_id,
            holder=holder_name,
            mode=cleaned_mode,
            query="",
            validation_errors=outcome.validation.errors,
            validation_warnings=outcome.validation.warnings,
        )
        return _render_create_coi(
            request,
            context,
            page,
            notice="Fix the validation errors before generating a certificate.",
            status_code=422,
        )
    return RedirectResponse(
        f"/coi/create/jobs/{outcome.job.job_uuid}",
        status_code=303,
    )


@router.get("/coi/create/jobs/{job_uuid}", response_class=HTMLResponse)
def create_coi_job_page(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        ).job_detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("COI generation job was not found.")
    return _render_job_page(request, context, detail)


def _serve_coi_artifact(
    *,
    job_uuid: str,
    request: Request,
    context: RequestContext,
    disposition: str,
) -> Response:
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.coi_composition(
            uow.session,
            actor=context.actor,
        )
        content, filename, content_type, artifact_uuid = service.load_ready_artifact_bytes(
            job_uuid
        )
        if disposition == "attachment":
            service.record_download(
                job_uuid=job_uuid,
                artifact_uuid=artifact_uuid,
                byte_count=len(content),
            )
            uow.commit()
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


@router.get("/coi/create/jobs/{job_uuid}/artifact")
def download_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _serve_coi_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="attachment",
    )


@router.get("/coi/create/jobs/{job_uuid}/preview")
def preview_coi_job_artifact(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.COI_COMPOSE)),
):
    return _serve_coi_artifact(
        job_uuid=job_uuid,
        request=request,
        context=context,
        disposition="inline",
    )
