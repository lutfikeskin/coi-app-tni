"""Admin evaluation-corpus authoring: intake, extract, review, filesystem save."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.operations import JobStatus
from core.application.errors import (
    ApplicationError,
    ApplicationValidationError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    StaleVersionError,
    UnsupportedMediaError,
)
from core.application.evaluation_corpus import (
    CORPUS_UPLOAD_MAX_FILES,
    build_expected_payload,
    intake_from_corpus_metadata,
    private_corpus_configured,
    validate_corpus_intake,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    parse_review_collection_overrides,
    sanitize_extraction_payload,
)
from core.application.job_operations import JobIdempotencyConflictError
from core.application.pdf_upload import validate_pdf_magic_and_type
from core.application.policy_collection_edits import form_items
from policyextract.ontology.limits import FLAT_LIMIT_POLICY_KEYS
from web.htmx import HTMX_VARY_HEADERS, is_htmx_request, wants_partial_page
from web.pdfjs import pdfjs_available
from web.presenters.evaluation_corpus import (
    present_corpus_intake,
    present_corpus_job,
    present_corpus_json_panes,
    present_corpus_review,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["evaluation-corpus"])
templates = Jinja2Templates(directory="web/templates")

_FORM_RESERVED = frozenset({"_csrf", "idempotency_key", "expected_draft_version", "replace"})
_COLLECTION_PREFIXES = ("vehicles.", "drivers.", "coverages.", "interests.")
_COLLECTION_MARKERS = frozenset(
    {
        "vehicles_present",
        "drivers_present",
        "coverages_present",
        "interests_present",
    }
)


def _per_file_idempotency_key(request_key: str, file_sha256: str) -> str:
    combined = f"{request_key}:{file_sha256.lower()}".encode()
    return hashlib.sha256(combined).hexdigest()


async def _read_upload_limited(upload: UploadFile, *, max_bytes: int) -> tuple[bytes, str]:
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
        validate_pdf_magic_and_type(head=b"".join(parts)[:8], content_type=upload.content_type)
    return b"".join(parts), digest.hexdigest()


def _intake_page(
    request: Request,
    context: RequestContext,
    *,
    selected_policy_type: str = "commercial_auto",
    selected_document_type: str = "declarations_page",
    selected_tier: str = "private",
    selected_compare_mode: str = "structured",
    selected_scanned: str = "false",
):
    settings = request.app.state.web_settings
    with request.app.state.runtime.unit_of_work() as uow:
        jobs = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).list_corpus_jobs(limit=80)
    view = present_corpus_intake(
        enabled=settings.extraction_jobs_enabled,
        private_root_available=private_corpus_configured(),
        max_bytes=settings.extraction_upload_max_bytes,
        jobs=jobs,
        selected_policy_type=selected_policy_type,
        selected_document_type=selected_document_type,
        selected_tier=selected_tier,
        selected_compare_mode=selected_compare_mode,
        selected_scanned=selected_scanned,
    )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Evaluation Corpus", "corpus": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/evaluation_corpus.html",
        context=shell,
    )


@router.get("/admin/evaluation-corpus", response_class=HTMLResponse)
def evaluation_corpus_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    return _intake_page(request, context)


@router.get("/admin/evaluation-corpus/queue", response_class=HTMLResponse)
def evaluation_corpus_queue(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    settings = request.app.state.web_settings
    with request.app.state.runtime.unit_of_work() as uow:
        jobs = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).list_corpus_jobs(limit=80)
    view = present_corpus_intake(
        enabled=settings.extraction_jobs_enabled,
        private_root_available=private_corpus_configured(),
        max_bytes=settings.extraction_upload_max_bytes,
        jobs=jobs,
    )
    return templates.TemplateResponse(
        request=request,
        name="fragments/evaluation_corpus_queue.html",
        context={"corpus": view, "csrf_token": request.state.web_session.csrf_token},
    )


@router.post("/admin/evaluation-corpus/uploads")
async def evaluation_corpus_upload(
    request: Request,
    file: list[UploadFile] = File(...),
    idempotency_key: str = Form(...),
    policy_type: str = Form(...),
    document_type: str = Form(...),
    carrier: str = Form(...),
    tier: str = Form(...),
    compare_mode: str = Form(...),
    scanned: str = Form("false"),
    state: str = Form(""),
    covers_variants: str = Form(""),
    known_issues: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.EVALUATION_CORPUS_WRITE)),
):
    settings = request.app.state.web_settings
    if not settings.extraction_jobs_enabled:
        raise ResourceNotFoundError("Durable extraction upload is not enabled.")
    if not private_corpus_configured():
        raise ApplicationValidationError(
            "Private corpus upload is not configured.",
            field_errors=(
                FieldError(
                    "tier",
                    "Set EXTRACTION_PRIVATE_ACCURACY_ROOT before uploading fixtures.",
                ),
            ),
        )
    if tier.strip() != "private":
        raise ApplicationValidationError(
            "Web-authored corpus fixtures must use the private holdout tier.",
            field_errors=(FieldError("tier", "Only private holdouts can be uploaded here."),),
        )

    uploads = [item for item in file if item is not None and item.filename]
    if not uploads:
        raise ApplicationValidationError(
            "At least one PDF file is required.",
            field_errors=(FieldError("file", "Required."),),
        )
    if len(uploads) > CORPUS_UPLOAD_MAX_FILES:
        raise ApplicationValidationError(
            f"Upload up to {CORPUS_UPLOAD_MAX_FILES} PDFs at a time.",
            field_errors=(FieldError("file", "Too many files in one upload."),),
        )

    scanned_flag = scanned.strip().lower() in {"1", "true", "yes", "on"}
    batch_intake = validate_corpus_intake(
        policy_type=policy_type,
        document_type=document_type,
        carrier=carrier,
        tier=tier,
        scanned=scanned_flag,
        compare_mode=compare_mode,
        source_filename=uploads[0].filename or "document.pdf",
        state=state,
        covers_variants=covers_variants,
        known_issues=known_issues,
    )
    succeeded = 0
    errors = 0
    for upload in uploads:
        label = upload.filename or "document.pdf"
        intake = replace(batch_intake, source_filename=label)
        try:
            content, sha256 = await _read_upload_limited(
                upload, max_bytes=settings.extraction_upload_max_bytes
            )
        except ApplicationError:
            errors += 1
            continue

        per_file_key = _per_file_idempotency_key(idempotency_key, sha256)
        try:
            with request.app.state.runtime.unit_of_work() as uow:
                created = request.app.state.runtime.extraction_jobs(
                    uow.session, actor=context.actor
                ).create_corpus_pdf_job(
                    content=content,
                    filename=upload.filename,
                    content_type=upload.content_type,
                    sha256=sha256,
                    idempotency_key=per_file_key,
                    intake=intake,
                    max_bytes=settings.extraction_upload_max_bytes,
                )
                uow.commit()
        except (ApplicationError, ValueError, JobIdempotencyConflictError):
            errors += 1
            continue

        request.app.state.runtime.dispatch_job(str(created.snapshot.job_id))
        succeeded += 1

    query = {"uploaded": str(succeeded)}
    if errors:
        query["upload_errors"] = str(errors)
    return RedirectResponse(f"/admin/evaluation-corpus?{urlencode(query)}", status_code=303)


def _policy_overrides_from_form(form) -> dict[str, str]:
    reserved = _FORM_RESERVED | _COLLECTION_MARKERS
    overrides: dict[str, str] = {}
    for key in form:
        name = str(key)
        if name in reserved or name.startswith(_COLLECTION_PREFIXES):
            continue
        if name in FLAT_LIMIT_POLICY_KEYS:
            raise ApplicationValidationError("Edit amounts in the coverage editor.")
        if name not in ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS:
            continue
        raw = form.get(name)
        overrides[name] = "" if raw is None else str(raw)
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


def _corpus_json_view(
    service, detail, *, policy_overrides=None, collections=None, outcome=None, expected_version=None
):
    payloads = service.corpus_review_payloads(
        str(detail.snapshot.job_id),
        policy_overrides=policy_overrides,
        collection_overrides=collections,
        expected_version=expected_version,
    )
    if payloads is None:
        raise ApplicationValidationError("The extraction snapshot is no longer available.")
    extracted, edited = payloads
    corpus = dict(detail.corpus or {})
    intake = intake_from_corpus_metadata(
        corpus,
        source_filename=detail.display_filename or "document.pdf",
    )
    expected = build_expected_payload(
        intake,
        extracted=sanitize_extraction_payload(extracted),
        edited=sanitize_extraction_payload(edited),
        expected_disposition=outcome
        if outcome is not None
        else (edited.get("_meta") or {}).get("expected_disposition", ""),
    )
    return present_corpus_json_panes(
        extracted=extracted,
        expected=expected,
        carrier=intake.carrier,
    )


@router.get("/admin/evaluation-corpus/jobs/{job_uuid}", response_class=HTMLResponse)
def evaluation_corpus_job_page(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
        detail = service.corpus_detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("Evaluation corpus job was not found.")
        hx = wants_partial_page(request)
        if detail.snapshot.status == JobStatus.SUCCEEDED:
            if hx:
                return Response(
                    status_code=204,
                    headers={"HX-Redirect": f"/admin/evaluation-corpus/jobs/{job_uuid}"},
                )
            review = service.get_corpus_review_for_job(job_uuid)
            if review is None:
                raise ResourceNotFoundError("Evaluation corpus job was not found.")
            json_panes = _corpus_json_view(service, detail) if review.available else None
        else:
            review = None
    if review is not None:
        shell = build_shell_context(request, context)
        shell.update(
            page_title=review.display_filename,
            review=present_corpus_review(review),
            job=present_corpus_job(detail),
            json_panes=json_panes,
            pdfjs_available=pdfjs_available(),
        )
        return templates.TemplateResponse(
            request=request,
            name="pages/evaluation_corpus_review.html",
            context=shell,
            headers={"Vary": HTMX_VARY_HEADERS, "Cache-Control": "private, no-store"},
        )
    view = present_corpus_job(detail)
    if hx:
        return templates.TemplateResponse(
            request=request,
            name="fragments/evaluation_corpus_job_status.html",
            context={"job": view, "csrf_token": request.state.web_session.csrf_token},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": view.filename, "job": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/evaluation_corpus_job.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/admin/evaluation-corpus/jobs/{job_uuid}/document")
def evaluation_corpus_job_document(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        document = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).get_corpus_document(job_uuid)
    if document is None:
        raise ResourceNotFoundError("The source document is not available.")
    content, filename, content_type = document
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Length": str(len(content)),
        },
    )


@router.post("/admin/evaluation-corpus/jobs/{job_uuid}/expected", response_class=HTMLResponse)
async def evaluation_corpus_expected_json(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
):
    form = await request.form()
    try:
        overrides = _policy_overrides_from_form(form)
        collections = _collection_overrides_from_form(form)
        with request.app.state.runtime.unit_of_work() as uow:
            service = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
            detail = service.corpus_detail(job_uuid)
            if detail is None:
                raise ResourceNotFoundError("Evaluation corpus job was not found.")
            json_panes = _corpus_json_view(
                service,
                detail,
                policy_overrides=overrides,
                collections=collections,
                outcome=form.get("expected_disposition"),
                expected_version=form.get("golden_version"),
            )
    except (ApplicationValidationError, StaleVersionError) as exc:
        return _corpus_error(request, exc, preview=True)
    return templates.TemplateResponse(
        request=request,
        name="fragments/evaluation_corpus_json.html",
        context={"json_panes": json_panes, "csrf_token": request.state.web_session.csrf_token},
        headers={"Cache-Control": "private, no-store"},
    )


def _corpus_error(request, error, *, preview=False):
    return templates.TemplateResponse(
        request=request,
        name="fragments/evaluation_corpus_error.html",
        context={"error": error, "preview": preview},
        status_code=409 if isinstance(error, StaleVersionError) else 422,
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/admin/evaluation-corpus/jobs/{job_uuid}/save")
async def evaluation_corpus_save(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.EVALUATION_CORPUS_WRITE)),
):
    form = await request.form()
    try:
        overrides = _policy_overrides_from_form(form)
        collections = _collection_overrides_from_form(form)
        replace = str(form.get("replace") or "").strip().lower() in {"1", "true", "yes", "on"}
        with request.app.state.runtime.unit_of_work() as uow:
            service = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
            service.save_corpus_case_for_job(
                job_uuid,
                policy_overrides=overrides,
                collection_overrides=collections,
                replace=replace,
                expected_disposition=form.get("expected_disposition"),
                expected_version=form.get("golden_version"),
            )
            uow.commit()
            next_job_uuid = service.next_corpus_job_to_review(job_uuid)
    except (ApplicationValidationError, StaleVersionError) as exc:
        if not is_htmx_request(request):
            raise
        return _corpus_error(request, exc)

    destination = (
        f"/admin/evaluation-corpus/jobs/{next_job_uuid}?previous_saved=1"
        if next_job_uuid
        else "/admin/evaluation-corpus?all_saved=1"
    )
    if is_htmx_request(request):
        return Response(status_code=204, headers={"HX-Redirect": destination})
    return RedirectResponse(destination, status_code=303)
