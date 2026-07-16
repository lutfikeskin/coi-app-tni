"""Process Policies extraction-run history and secure upload jobs."""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    StaleVersionError,
    UnsupportedMediaError,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    parse_review_collection_overrides,
)
from core.application.job_operations import JobIdempotencyConflictError
from core.application.pdf_upload import validate_pdf_magic_and_type
from core.application.policy_collection_edits import form_items
from web.presenters.process_policies import (
    present_process_policies_detail,
    present_process_policies_job,
    present_process_policies_list,
    present_process_policies_review,
    present_process_policies_upload,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["process-policies"])
templates = Jinja2Templates(directory="web/templates")

_COLLECTION_MARKERS = frozenset(
    {
        "vehicles_present",
        "drivers_present",
        "coverages_present",
        "interests_present",
    }
)
_COLLECTION_PREFIXES = ("vehicles.", "drivers.", "coverages.", "interests.")
_FORM_RESERVED = frozenset(
    {"_csrf", "idempotency_key", "expected_draft_version", *_COLLECTION_MARKERS}
)


def _policy_overrides_from_form(form) -> dict[str, str]:
    """Collect editable policy scalars; reject unexpected field names."""
    reserved = _FORM_RESERVED
    overrides: dict[str, str] = {}
    unknown: list[str] = []
    for key in form.keys():
        name = str(key)
        if name in reserved or name.startswith(_COLLECTION_PREFIXES):
            continue
        if name not in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS:
            unknown.append(name)
            continue
        raw = form.get(name)
        overrides[name] = "" if raw is None else str(raw)
    if unknown:
        raise ApplicationValidationError(
            "One or more review fields are not editable.",
            field_errors=tuple(
                FieldError(name, "This field cannot be edited on web review.")
                for name in sorted(set(unknown))
            ),
        )
    return overrides


def _collection_overrides_from_form(form):
    flags = {
        "vehicles": str(form.get("vehicles_present") or "") == "1",
        "drivers": str(form.get("drivers_present") or "") == "1",
        "coverages": str(form.get("coverages_present") or "") == "1",
        "interests": str(form.get("interests_present") or "") == "1",
    }
    if not any(flags.values()):
        return None
    return parse_review_collection_overrides(form_items(form), flags=flags)


def _parse_expected_draft_version(raw) -> int:
    try:
        value = int(str(raw if raw is not None else "0"))
    except (TypeError, ValueError):
        raise ApplicationValidationError(
            "A valid draft version is required.",
            field_errors=(FieldError("expected_draft_version", "Required."),),
        ) from None
    if value < 0:
        raise ApplicationValidationError(
            "A valid draft version is required.",
            field_errors=(FieldError("expected_draft_version", "Required."),),
        )
    return value


def _review_page(
    request: Request,
    context: RequestContext,
    job_uuid: str,
    *,
    notice: str = "",
    draft_notice: str = "",
    draft_notice_tone: str = "",
    review=None,
    status_code: int = 200,
):
    if review is None:
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).get_review_for_job(job_uuid)
    if review is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    view = present_process_policies_review(
        review,
        notice=notice,
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
    )
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_review.html",
            context={"review": view, "csrf_token": request.state.web_session.csrf_token},
            status_code=status_code,
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Extraction review", "review": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_review.html",
        context=shell,
        status_code=status_code,
    )


def _load_list(request: Request, *, page: int):
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.extraction_runs(uow.session).list_runs(
            page=page,
            page_size=25,
        )


def _load_detail(request: Request, run_id: int):
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.extraction_runs(uow.session).get_run(run_id)


def _upload_view(request: Request):
    settings = request.app.state.web_settings
    return present_process_policies_upload(
        enabled=settings.extraction_jobs_enabled,
        max_bytes=settings.extraction_upload_max_bytes,
    )


async def _read_upload_limited(
    upload: UploadFile,
    *,
    max_bytes: int,
) -> tuple[bytes, str]:
    digest = hashlib.sha256()
    parts: list[bytes] = []
    total = 0
    magic_checked = False
    while True:
        chunk = await upload.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(f"PDFs are limited to {max_bytes} bytes.")
        if not magic_checked:
            head = b"".join(parts) + chunk
            if len(head) >= 4:
                validate_pdf_magic_and_type(head=head[:8], content_type=upload.content_type)
                magic_checked = True
        parts.append(chunk)
        digest.update(chunk)
    if total == 0:
        raise UnsupportedMediaError("Only PDF documents are accepted.")
    if not magic_checked:
        validate_pdf_magic_and_type(
            head=b"".join(parts)[:8], content_type=upload.content_type
        )
    return b"".join(parts), digest.hexdigest()


@router.get("/policies/process", response_class=HTMLResponse)
def process_policies_page(
    request: Request,
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        result = _load_list(request, page=page)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The extraction run list options are invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc
    view = present_process_policies_list(result, upload=_upload_view(request))
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_run_list.html",
            context={"runs": view},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Process Policies", "runs": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies.html",
        context=shell,
    )


@router.post("/policies/process/uploads")
async def process_policies_upload(
    request: Request,
    file: UploadFile = File(...),
    idempotency_key: str = Form(...),
    requested_policy_type: str = Form(""),
    force_refresh: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    settings = request.app.state.web_settings
    if not settings.extraction_jobs_enabled:
        raise ResourceNotFoundError("Durable extraction upload is not enabled.")

    content, sha256 = await _read_upload_limited(
        file, max_bytes=settings.extraction_upload_max_bytes
    )

    try:
        with request.app.state.runtime.unit_of_work() as uow:
            created = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).create_process_pdf_job(
                content=content,
                filename=file.filename,
                content_type=file.content_type,
                sha256=sha256,
                idempotency_key=idempotency_key,
                requested_policy_type=requested_policy_type or None,
                force_refresh=force_refresh.strip().lower() in {"1", "true", "yes", "on"},
                max_bytes=settings.extraction_upload_max_bytes,
            )
            uow.commit()
    except JobIdempotencyConflictError as exc:
        raise ApplicationValidationError(
            "The idempotency key was already used for different upload options.",
            field_errors=(FieldError("idempotency_key", str(exc)),),
        ) from exc
    except ValueError as exc:
        raise ApplicationValidationError(
            "The upload options are invalid.",
            field_errors=(FieldError("idempotency_key", str(exc)),),
        ) from exc

    job_uuid = str(created.snapshot.job_id)
    request.app.state.runtime.dispatch_job(job_uuid)
    return RedirectResponse(f"/policies/process/jobs/{job_uuid}", status_code=303)


@router.get("/policies/process/jobs/{job_uuid}", response_class=HTMLResponse)
def process_policies_job_page(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    view = present_process_policies_job(detail)
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_job_status.html",
            context={"job": view},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Extraction job", "job": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_job.html",
        context=shell,
    )


@router.get("/policies/process/jobs/{job_uuid}/status", response_class=HTMLResponse)
def process_policies_job_status(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).detail(job_uuid)
    if detail is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    view = present_process_policies_job(detail)
    return templates.TemplateResponse(
        request=request,
        name="fragments/process_policies_job_status.html",
        context={"job": view},
    )


@router.get("/policies/process/jobs/{job_uuid}/review", response_class=HTMLResponse)
def process_policies_job_review(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    notice = ""
    if request.query_params.get("saved") == "1":
        notice = "Confirm & Save completed."
    elif request.query_params.get("noop") == "1":
        notice = "Exact match acknowledged with no policy mutation."
    return _review_page(request, context, job_uuid, notice=notice)


@router.post("/policies/process/jobs/{job_uuid}/review/draft", response_class=HTMLResponse)
async def process_policies_job_review_draft(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    overrides = None
    collections = None
    expected_version = 0
    try:
        expected_version = _parse_expected_draft_version(form.get("expected_draft_version"))
        overrides = _policy_overrides_from_form(form)
        collections = _collection_overrides_from_form(form)
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).upsert_review_draft(
                job_uuid,
                expected_draft_version=expected_version,
                policy_overrides=overrides or None,
                collection_overrides=collections,
            )
            uow.commit()
    except StaleVersionError as exc:
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).build_review_with_submitted_values(
                job_uuid,
                policy_overrides=overrides,
                collection_overrides=collections,
                policy_field_errors={
                    "expected_draft_version": str(exc.detail),
                },
            )
        return _review_page(
            request,
            context,
            job_uuid,
            review=review,
            draft_notice=str(exc.detail),
            draft_notice_tone="error",
            status_code=409,
        )
    except ApplicationValidationError as exc:
        field_errors = {item.field: item.message for item in exc.field_errors}
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).build_review_with_submitted_values(
                job_uuid,
                policy_overrides=overrides,
                collection_overrides=collections,
                policy_field_errors=field_errors,
            )
        return _review_page(
            request,
            context,
            job_uuid,
            review=review,
            draft_notice=exc.detail,
            draft_notice_tone="error",
            status_code=422,
        )
    return _review_page(
        request,
        context,
        job_uuid,
        review=review,
        draft_notice="Draft saved.",
        draft_notice_tone="success",
    )


@router.post(
    "/policies/process/jobs/{job_uuid}/review/draft/discard",
    response_class=HTMLResponse,
)
def process_policies_job_review_draft_discard(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        review = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).discard_review_draft(job_uuid)
        uow.commit()
    return _review_page(
        request,
        context,
        job_uuid,
        review=review,
        draft_notice="Draft discarded. Editors restored from the extraction snapshot.",
        draft_notice_tone="success",
    )


@router.post("/policies/process/jobs/{job_uuid}/save")
async def process_policies_job_save(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    idempotency_key = str(form.get("idempotency_key") or "").strip()
    if not idempotency_key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("idempotency_key", "Required."),),
        )
    overrides = _policy_overrides_from_form(form)
    collections = _collection_overrides_from_form(form)
    with request.app.state.runtime.unit_of_work() as uow:
        result = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).save_review_for_job(
            job_uuid,
            idempotency_key=idempotency_key,
            policy_overrides=overrides or None,
            collection_overrides=collections,
        )
        uow.commit()
    if result.disposition == "noop_acknowledged":
        return RedirectResponse(
            f"/policies/process/jobs/{job_uuid}/review?noop=1",
            status_code=303,
        )
    return RedirectResponse(
        f"/policies/process/jobs/{job_uuid}/review?saved=1",
        status_code=303,
    )


@router.post("/policies/process/jobs/{job_uuid}/skip")
def process_policies_job_skip(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).skip_review_for_job(job_uuid, idempotency_key=idempotency_key)
        uow.commit()
    return RedirectResponse("/policies/process?discarded=1", status_code=303)


@router.get("/policies/process/runs/{run_id}", response_class=HTMLResponse)
def process_policies_run_detail(
    run_id: int,
    request: Request,
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    detail = _load_detail(request, run_id)
    if detail is None:
        raise ResourceNotFoundError("Extraction run not found.")
    back = f"/policies/process?page={max(1, page)}"
    view = present_process_policies_detail(detail, back_href=back)
    if request.headers.get("HX-Request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_run_detail.html",
            context={"run": view},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": f"Extraction run {run_id}", "run": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_run_detail.html",
        context=shell,
    )
