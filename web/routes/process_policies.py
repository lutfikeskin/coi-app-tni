"""Process Policies extraction-run history and secure upload jobs."""

from __future__ import annotations

import contextlib
import hashlib
from dataclasses import replace
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import (
    ApplicationError,
    ApplicationValidationError,
    FieldError,
    ForbiddenError,
    OperationNotRetryableError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    StaleVersionError,
    UnsupportedMediaError,
)
from core.application.extraction_jobs import (
    SUPPORTED_POLICY_TYPE_OVERRIDES,
    JobReviewSaveCommand,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    build_manual_entry_policy_payload,
    parse_manual_entry_form,
    parse_review_collection_overrides,
)
from core.application.identity_service import ReviewIdentityDecision
from core.application.job_operations import JobIdempotencyConflictError
from core.application.pdf_upload import validate_pdf_magic_and_type
from core.application.policy_collection_edits import form_items
from core.platform.bitrix_scheduler import queue_changed_sync_after_save
from web.errors import _application_status
from web.htmx import (
    HTMX_VARY_HEADERS,
    hx_target_id,
    is_htmx_request,
    wants_fragment_response,
    wants_partial_page,
)
from web.pdfjs import pdfjs_available
from web.presenters.process_policies import (
    present_ocr_approval,
    present_process_policies_detail,
    present_process_policies_job,
    present_process_policies_list,
    present_process_policies_manual_entry,
    present_process_policies_queue,
    present_process_policies_review,
    present_process_policies_upload,
)
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["process-policies"])
templates = Jinja2Templates(directory="web/templates")

EXTRACTION_UPLOAD_MAX_FILES = 10
EXTRACTION_QUEUE_LIMIT = 25

# HTMX serializes these keys when `htmx.ajax` submits a review form. They carry
# no review state and are ignored only by the draft-autosave route.
_HTMX_AUTOSAVE_INTERNAL_KEYS = frozenset({"0", "htmx-internal-data"})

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
    {
        "_csrf",
        "idempotency_key",
        "expected_draft_version",
        "replace_legacy_limit_edits",
        "duplicate_action",
        "confirm_existing_update",
        "confirm_customer_id",
        "deny_customer_match",
        "commercial_owner_name",
        "related_policy_id",
        "relationship_type",
        "customer_match_action",
        "new_customer_first_name",
        "new_customer_last_name",
        "create_documents",
        "return_to",
        *_COLLECTION_MARKERS,
    }
)


def _match_meta_from_form(form) -> dict[str, object]:
    meta: dict[str, object] = {}
    action = str(form.get("duplicate_action") or "").strip()
    if action in {"update_existing", "create_new"}:
        meta["duplicate_action"] = action
    confirm_raw = str(form.get("confirm_customer_id") or "").strip()
    if confirm_raw:
        with contextlib.suppress(ValueError):
            meta["confirm_customer_id"] = int(confirm_raw)
    customer_action = str(form.get("customer_match_action") or "").strip().lower()
    if customer_action == "deny":
        meta["deny_customer_match"] = True
        meta["confirm_customer_id"] = None
    elif customer_action == "confirm" and confirm_raw:
        meta["deny_customer_match"] = False
    elif customer_action == "create":
        first_name = str(form.get("new_customer_first_name") or "").strip()
        last_name = str(form.get("new_customer_last_name") or "").strip()
        if not first_name or not last_name:
            raise ApplicationValidationError(
                "Enter both first and last name for a new servicing customer.",
                field_errors=(
                    FieldError("new_customer_first_name", "Required."),
                    FieldError("new_customer_last_name", "Required."),
                ),
            )
        meta["create_customer_name"] = f"{first_name} {last_name}"
    elif str(form.get("deny_customer_match") or "").strip().lower() in {"1", "true", "on", "yes"}:
        meta["deny_customer_match"] = True
        meta["confirm_customer_id"] = None
    owner = str(form.get("commercial_owner_name") or "").strip()
    if owner:
        meta["commercial_owner_name"] = owner
    return meta


def _relationship_from_form(form) -> tuple[int | None, str | None]:
    related_raw = str(form.get("related_policy_id") or "").strip()
    relationship_type = str(form.get("relationship_type") or "").strip()
    if not related_raw or not relationship_type:
        return None, None
    try:
        related_id = int(related_raw)
    except ValueError:
        return None, None
    if related_id < 1:
        return None, None
    return related_id, relationship_type


def _policy_overrides_from_form(
    form, *, ignore_htmx_autosave_internal_keys: bool = False
) -> dict[str, str]:
    """Collect editable policy scalars; reject unexpected field names."""
    reserved = _FORM_RESERVED
    overrides: dict[str, str] = {}
    unknown: list[str] = []
    for key in form:
        name = str(key)
        if ignore_htmx_autosave_internal_keys and name in _HTMX_AUTOSAVE_INTERNAL_KEYS:
            continue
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
    confidence_filter: str = "",
    review=None,
    status_code: int = 200,
):
    with request.app.state.runtime.unit_of_work() as uow:
        jobs = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
        if review is None:
            review = jobs.get_review_for_job(job_uuid, confidence_filter=confidence_filter)
        detail = jobs.detail(job_uuid) if review is not None else None
    if review is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    ocr_approval = _ocr_approval(context, detail)
    view = present_process_policies_review(
        review,
        notice=notice,
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
    )
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_review.html",
            context={
                "review": view,
                "ocr_approval": ocr_approval,
                "csrf_token": request.state.web_session.csrf_token,
            },
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Extraction review",
            "review": view,
            "ocr_approval": ocr_approval,
            "pdfjs_available": pdfjs_available(),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_review.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


def _run_history_scope(context: RequestContext) -> int | None:
    """Telemetry readers see every run; everyone else sees only their own."""
    if Capability.TELEMETRY_READ in context.capabilities:
        return None
    if context.user_id is None:
        raise ForbiddenError(
            "You do not have permission to perform this operation.",
            error_code="auth.missing_capability",
        )
    return int(context.user_id)


def _load_list(request: Request, context: RequestContext, *, page: int):
    scope = _run_history_scope(context)
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.extraction_runs(
            uow.session, actor=context.actor
        ).list_runs(
            page=page,
            page_size=25,
            restrict_to_actor_id=scope,
        )


def _load_detail(request: Request, context: RequestContext, run_id: int):
    scope = _run_history_scope(context)
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.extraction_runs(uow.session, actor=context.actor).get_run(
            run_id, restrict_to_actor_id=scope
        )


def _upload_view(request: Request):
    settings = request.app.state.web_settings
    return present_process_policies_upload(
        enabled=settings.extraction_jobs_enabled,
        max_bytes=settings.extraction_upload_max_bytes,
        max_files=EXTRACTION_UPLOAD_MAX_FILES,
    )


def _queue_view(request: Request, context: RequestContext):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor)
        details = service.list_recent_jobs(limit=EXTRACTION_QUEUE_LIMIT)
        reviews = {}
        for detail in details:
            disposition = str(detail.snapshot.result_summary.get("review_disposition") or "")
            if (
                detail.has_review_payload
                and detail.snapshot.status.value == "succeeded"
                and not disposition
            ):
                job_uuid = str(detail.snapshot.job_id)
                try:
                    reviews[job_uuid] = service.get_review_for_job(job_uuid)
                except ApplicationError:
                    # Keep the queue available even when one review artifact is stale
                    # or unavailable. The job page renders the scoped safe error.
                    continue
    return present_process_policies_queue(
        details,
        reviews=reviews,
        saved=(
            request.query_params.get("saved") == "1"
            or request.query_params.get("manual_saved") == "1"
        ),
    )


def _hx_target_id(request: Request) -> str:
    return hx_target_id(request)


def _queue_status_response(
    request: Request,
    context: RequestContext,
    *,
    poll_partial: bool = False,
):
    queue = _queue_view(request, context)
    if is_htmx_request(request):
        template_name = (
            "fragments/process_policies_queue_poll.html"
            if poll_partial
            else "fragments/process_policies_queue_hx.html"
        )
        return templates.TemplateResponse(
            request=request,
            name=template_name,
            context={"queue": queue, "csrf_token": request.state.web_session.csrf_token},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return RedirectResponse("/policies/process", status_code=303)


def _ocr_approval(context: RequestContext, detail, *, error: str = ""):
    return present_ocr_approval(
        detail,
        can_approve=Capability.EXTRACTION_APPROVE_OCR in context.capabilities,
        error=error,
    )


def _job_status_response(
    request: Request,
    context: RequestContext,
    detail,
    *,
    action_error: str = "",
    status_code: int = 200,
):
    review = None
    if detail.has_review_payload and detail.snapshot.status.value == "succeeded":
        with request.app.state.runtime.unit_of_work() as uow:
            try:
                review = request.app.state.runtime.extraction_jobs(
                    uow.session, actor=context.actor
                ).get_review_for_job(str(detail.snapshot.job_id))
            except ApplicationError:
                # Keep the job page available when the review artifact is stale.
                review = None
    view = present_process_policies_job(detail, review=review, action_error=action_error)
    # Succeeded jobs with a usable review continue into the workbench instead of
    # stopping on a second Save/Review decision page.
    if view.review_href and review is not None and review.available and not action_error:
        if request.headers.get("HX-Request", "").lower() == "true":
            return Response(
                status_code=204,
                headers={"HX-Redirect": view.review_href, "Vary": "HX-Request"},
            )
        return RedirectResponse(view.review_href, status_code=303)
    template_context = {
        "job": view,
        "ocr_approval": _ocr_approval(context, detail),
        "csrf_token": request.state.web_session.csrf_token,
    }
    status_fragment = request.url.path.endswith("/status")
    if is_htmx_request(request) and (status_fragment or wants_partial_page(request)):
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_job_status.html",
            context=template_context,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Extraction job", **template_context})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_job.html",
        context=shell,
        status_code=status_code,
        headers={"Vary": HTMX_VARY_HEADERS},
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
        validate_pdf_magic_and_type(head=b"".join(parts)[:8], content_type=upload.content_type)
    return b"".join(parts), digest.hexdigest()


@router.get("/policies/process", response_class=HTMLResponse)
def process_policies_page(
    request: Request,
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        result = _load_list(request, context, page=page)
    except ValueError as exc:
        raise ApplicationValidationError(
            "The extraction run list options are invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc
    view = present_process_policies_list(result, upload=_upload_view(request))
    queue = _queue_view(request, context)
    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_run_list.html",
            context={"runs": view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Process Policies", "runs": view, "queue": queue})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.get("/policies/process/queue/status", response_class=HTMLResponse)
def process_policies_queue_status(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    poll_partial = _hx_target_id(request) != "process-policies-queue"
    return _queue_status_response(request, context, poll_partial=poll_partial)


def _per_file_idempotency_key(request_key: str, file_sha256: str) -> str:
    """Derive a deterministic per-file key so resubmitting the same batch is a no-op."""

    combined = f"{request_key}:{file_sha256.lower()}".encode()
    return hashlib.sha256(combined).hexdigest()


@router.post("/policies/process/uploads")
async def process_policies_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    file: list[UploadFile] = File(...),
    idempotency_key: str = Form(...),
    requested_policy_type: str = Form(""),
    force_refresh: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    settings = request.app.state.web_settings
    if not settings.extraction_jobs_enabled:
        raise ResourceNotFoundError("Durable extraction upload is not enabled.")

    uploads = [item for item in file if item is not None and item.filename]
    if not uploads:
        raise ApplicationValidationError(
            "At least one PDF file is required.",
            field_errors=(FieldError("file", "Required."),),
        )
    if len(uploads) > EXTRACTION_UPLOAD_MAX_FILES:
        raise ApplicationValidationError(
            f"Upload up to {EXTRACTION_UPLOAD_MAX_FILES} PDFs at a time.",
            field_errors=(FieldError("file", "Too many files in one upload."),),
        )

    policy_type = requested_policy_type.strip() or None
    if policy_type is not None and policy_type not in SUPPORTED_POLICY_TYPE_OVERRIDES:
        raise ApplicationValidationError(
            "Choose a supported policy type or use Auto-detect.",
            field_errors=(
                FieldError(
                    "requested_policy_type",
                    "Choose a supported policy type or use Auto-detect.",
                ),
            ),
        )
    force_refresh_flag = force_refresh.strip().lower() in {"1", "true", "yes", "on"}

    succeeded_job_uuids: list[str] = []
    error_messages: list[str] = []
    for upload in uploads:
        label = upload.filename or "document.pdf"
        try:
            content, sha256 = await _read_upload_limited(
                upload, max_bytes=settings.extraction_upload_max_bytes
            )
        except ApplicationError as exc:
            error_messages.append(f"{label}: {exc.detail}")
            continue

        per_file_key = _per_file_idempotency_key(idempotency_key, sha256)
        try:
            with request.app.state.runtime.unit_of_work() as uow:
                created = request.app.state.runtime.extraction_jobs(
                    uow.session, actor=context.actor
                ).create_process_pdf_job(
                    content=content,
                    filename=upload.filename,
                    content_type=upload.content_type,
                    sha256=sha256,
                    idempotency_key=per_file_key,
                    requested_policy_type=policy_type,
                    force_refresh=force_refresh_flag,
                    max_bytes=settings.extraction_upload_max_bytes,
                )
                uow.commit()
        except (ApplicationError, ValueError) as exc:
            message = exc.detail if isinstance(exc, ApplicationError) else str(exc)
            error_messages.append(f"{label}: {message}")
            continue

        job_uuid = str(created.snapshot.job_id)
        if settings.extraction_jobs_inline_enabled:
            background_tasks.add_task(request.app.state.runtime.dispatch_job, job_uuid)
        else:
            request.app.state.runtime.dispatch_job(job_uuid)
        succeeded_job_uuids.append(job_uuid)

    # Stay on Process Policies — the live queue will show extraction progress
    # and the 3 save/review options when ready. No auto-redirect to job page.
    query: dict[str, str] = {"uploaded": str(len(succeeded_job_uuids))}
    if error_messages:
        query["upload_errors"] = str(len(error_messages))
    return RedirectResponse(f"/policies/process?{urlencode(query)}", status_code=303)


@router.get("/policies/process/jobs/{job_uuid}", response_class=HTMLResponse)
def process_policies_job_page(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor).detail(
            job_uuid
        )
    if detail is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    return _job_status_response(request, context, detail)


@router.get("/policies/process/jobs/{job_uuid}/status", response_class=HTMLResponse)
def process_policies_job_status(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor).detail(
            job_uuid
        )
    if detail is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    return _job_status_response(request, context, detail)


@router.post("/policies/process/jobs/{job_uuid}/cancel", response_class=HTMLResponse)
def process_policies_job_cancel(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor).cancel_job(
            job_uuid
        )
        uow.commit()
    return _queue_status_response(request, context)


@router.post("/policies/process/jobs/{job_uuid}/discard", response_class=HTMLResponse)
def process_policies_job_discard_failed(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).discard_failed_job(job_uuid)
            uow.commit()
    except OperationNotRetryableError as exc:
        with request.app.state.runtime.unit_of_work() as uow:
            detail = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).detail(job_uuid)
        return _job_status_response(request, context, detail, action_error=exc.detail)
    return _queue_status_response(request, context)


@router.post("/policies/process/jobs/{job_uuid}/retry")
def process_policies_job_retry(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            created = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).retry_failed_job(job_uuid, idempotency_key=idempotency_key)
            uow.commit()
    except (ApplicationError, JobIdempotencyConflictError, ValueError) as exc:
        with request.app.state.runtime.unit_of_work() as uow:
            detail = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        message = exc.detail if isinstance(exc, ApplicationError) else str(exc)
        status_code = 409 if isinstance(exc, (JobIdempotencyConflictError,)) else 422
        if isinstance(exc, ApplicationError) and exc.error_code.startswith(
            ("operation.", "idempotency.", "resource.conflict")
        ):
            status_code = 409
        return _job_status_response(
            request,
            context,
            detail,
            action_error=message,
            status_code=status_code,
        )

    new_job_uuid = str(created.snapshot.job_id)
    if created.created:
        request.app.state.runtime.dispatch_job(new_job_uuid)
    location = f"/policies/process/jobs/{new_job_uuid}"
    if request.headers.get("HX-Request", "").lower() == "true":
        return Response(status_code=204, headers={"HX-Redirect": location})
    return RedirectResponse(location, status_code=303)


@router.post("/policies/process/jobs/{job_uuid}/approve-ocr")
def process_policies_job_approve_ocr(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Form(...),
    context: RequestContext = Depends(require_http_capability(Capability.EXTRACTION_APPROVE_OCR)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            created = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).approve_ocr_for_job(job_uuid, idempotency_key=idempotency_key)
            uow.commit()
    except (ApplicationError, JobIdempotencyConflictError, ValueError) as exc:
        if isinstance(exc, (ResourceNotFoundError, ForbiddenError)):
            raise
        with request.app.state.runtime.unit_of_work() as uow:
            detail = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("Extraction job was not found.") from None
        message = exc.detail if isinstance(exc, ApplicationError) else str(exc)
        status_code = 409 if isinstance(exc, JobIdempotencyConflictError) else 422
        if isinstance(exc, ApplicationError) and exc.error_code.startswith(
            ("operation.", "idempotency.", "resource.conflict")
        ):
            status_code = 409
        if not is_htmx_request(request):
            return _job_status_response(
                request, context, detail, action_error=message, status_code=status_code
            )
        # Keep a visible notice even when the job is no longer approvable.
        approval = _ocr_approval(context, detail, error=message) or present_ocr_approval(
            replace(detail, ocr_approval_available=True),
            can_approve=False,
            error=message,
        )
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_ocr_approval.html",
            context={
                "ocr_approval": approval,
                "csrf_token": request.state.web_session.csrf_token,
            },
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )

    new_job_uuid = str(created.snapshot.job_id)
    if created.created:
        request.app.state.runtime.dispatch_job(new_job_uuid)
    location = f"/policies/process/jobs/{new_job_uuid}"
    if request.headers.get("HX-Request", "").lower() == "true":
        return Response(status_code=204, headers={"HX-Redirect": location})
    return RedirectResponse(location, status_code=303)


@router.get("/policies/process/jobs/{job_uuid}/review", response_class=HTMLResponse)
def process_policies_job_review(
    job_uuid: str,
    request: Request,
    confidence: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    notice = ""
    if request.query_params.get("saved") == "1":
        notice = "Confirm & Save completed."
    elif request.query_params.get("noop") == "1":
        notice = "Exact match acknowledged with no policy mutation."
    elif request.query_params.get("prior_saved") == "1":
        notice = "Previous item saved. Continuing to the next pending review."
    elif request.query_params.get("prior_noop") == "1":
        notice = (
            "Previous item was an exact match with no policy mutation. "
            "Continuing to the next pending review."
        )
    elif request.query_params.get("prior_discarded") == "1":
        notice = "Previous item discarded. Continuing to the next pending review."
    return _review_page(
        request, context, job_uuid, notice=notice, confidence_filter=confidence.strip().lower()
    )


@router.get("/policies/process/jobs/{job_uuid}/document")
def process_policies_job_document(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    """Stream the owner-scoped promoted source PDF for the review-page viewer."""
    with request.app.state.runtime.unit_of_work() as uow:
        document = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).get_source_document(job_uuid)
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
        overrides = _policy_overrides_from_form(form, ignore_htmx_autosave_internal_keys=True)
        collections = _collection_overrides_from_form(form)
        match_meta = _match_meta_from_form(form)
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).upsert_review_draft(
                job_uuid,
                expected_draft_version=expected_version,
                replace_legacy_limit_edits=str(form.get("replace_legacy_limit_edits") or "") == "1",
                policy_overrides=overrides or None,
                collection_overrides=collections,
                match_meta=match_meta or None,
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


def _process_saved_redirect(policy_id: int | None) -> str:
    """Return to Process Policies with an optional deep-link to the saved policy."""
    if policy_id is None:
        return "/policies/process?saved=1"
    return f"/policies/process?saved=1&policy_id={int(policy_id)}"


def _next_review_location(job_uuid: str) -> str:
    return f"/policies/process/jobs/{job_uuid}/review"


def _oldest_pending_review_job_uuid(
    request: Request, context: RequestContext, *, exclude_job_uuid: str
) -> str | None:
    """Find the next per-document decision: the oldest job still awaiting review."""
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).oldest_pending_review_job_uuid(exclude_job_uuid=exclude_job_uuid)


@router.post("/policies/process/jobs/{job_uuid}/save")
async def process_policies_job_save(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    if str(form.get("abandon") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return process_policies_job_discard_failed(job_uuid, request, context)
    idempotency_key = str(form.get("idempotency_key") or "").strip()
    if not idempotency_key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("idempotency_key", "Required."),),
        )
    overrides = _policy_overrides_from_form(form)
    collections = _collection_overrides_from_form(form)
    match_meta = _match_meta_from_form(form)
    related_policy_id, relationship_type = _relationship_from_form(form)
    confirm_customer_id = match_meta.get("confirm_customer_id")
    deny_customer_match = bool(match_meta.get("deny_customer_match"))
    commercial_owner_name = str(match_meta.get("commercial_owner_name") or "")
    create_customer_name = str(match_meta.get("create_customer_name") or "")
    duplicate_action = str(match_meta.get("duplicate_action") or "") or None
    confirm_existing_update = str(form.get("confirm_existing_update") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    create_documents = str(form.get("create_documents") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    return_to = str(form.get("return_to") or "").strip().lower()
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            result = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key=idempotency_key,
                    policy_overrides=overrides or None,
                    collection_overrides=collections,
                    duplicate_action=duplicate_action,
                    confirm_existing_update=confirm_existing_update,
                    review_identity=ReviewIdentityDecision(
                        confirm_customer_id=int(confirm_customer_id)
                        if confirm_customer_id is not None
                        else None,
                        deny_customer_match=deny_customer_match,
                        create_customer_name=create_customer_name,
                    ),
                    commercial_owner_name=commercial_owner_name,
                    related_policy_id=related_policy_id,
                    relationship_type=relationship_type,
                    require_pass=return_to == "queue",
                )
            )
            uow.commit()
    except ApplicationError as exc:
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).build_review_with_submitted_values(
                job_uuid,
                policy_overrides=overrides,
                collection_overrides=collections,
                policy_field_errors={item.field: item.message for item in exc.field_errors},
            )
        return _review_page(
            request,
            context,
            job_uuid,
            review=review,
            draft_notice=exc.detail,
            draft_notice_tone="error",
            status_code=_application_status(exc),
        )
    if result.disposition == "saved":
        # Bring the new policy's Bitrix deal, premium, and people in soon.
        queue_changed_sync_after_save(request.app.state.runtime)
    # "Save and create documents" → go directly to COI creation for the saved policy
    if create_documents:
        if result.policy_id is not None:
            return RedirectResponse(
                f"/coi/create?policy_id={int(result.policy_id)}", status_code=303
            )
        return RedirectResponse("/coi/create", status_code=303)
    next_job_uuid = _oldest_pending_review_job_uuid(request, context, exclude_job_uuid=job_uuid)
    # After Review → always return to the main workspace, not the per-job review page
    is_queue_save = return_to == "queue" or request.headers.get("HX-Request", "").lower() == "true"
    if result.disposition == "noop_acknowledged":
        if next_job_uuid and not is_queue_save:
            return RedirectResponse(
                _next_review_location(next_job_uuid),
                status_code=303,
            )
        return RedirectResponse(_process_saved_redirect(result.policy_id), status_code=303)
    if next_job_uuid and not is_queue_save:
        return RedirectResponse(
            _next_review_location(next_job_uuid),
            status_code=303,
        )
    return RedirectResponse(_process_saved_redirect(result.policy_id), status_code=303)


@router.post("/policies/process/jobs/{job_uuid}/skip")
def process_policies_job_skip(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Form(...),
    return_to: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor).skip_review(
            job_uuid, idempotency_key=idempotency_key
        )
        uow.commit()
    if request.headers.get("HX-Request", "").lower() == "true":
        return _queue_status_response(request, context)
    is_queue = return_to == "queue"
    next_job_uuid = _oldest_pending_review_job_uuid(request, context, exclude_job_uuid=job_uuid)
    if next_job_uuid and not is_queue:
        return RedirectResponse(
            _next_review_location(next_job_uuid),
            status_code=303,
        )
    return RedirectResponse("/policies/process?discarded=1", status_code=303)


@router.get("/policies/process/manual", response_class=HTMLResponse)
def process_policies_manual_entry_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    view = present_process_policies_manual_entry()
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Manual policy entry", "manual_entry": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_manual.html",
        context=shell,
    )


@router.post("/policies/process/manual")
async def process_policies_manual_entry_submit(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    submitted = {str(key): str(form.get(key) or "") for key in form}
    try:
        values = parse_manual_entry_form(form)
    except ApplicationValidationError as exc:
        field_errors = {item.field: item.message for item in exc.field_errors}
        view = present_process_policies_manual_entry(
            values=submitted, field_errors=field_errors, error=exc.detail
        )
        shell = build_shell_context(request, context)
        shell.update({"page_title": "Manual policy entry", "manual_entry": view})
        return templates.TemplateResponse(
            request=request,
            name="pages/process_policies_manual.html",
            context=shell,
            status_code=422,
        )

    payload = build_manual_entry_policy_payload(values)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.policy_review(uow.session, actor=context.actor)
        payload["account_type"] = service.account_type_for_policy_type(values["policy_type"])
        success, message = service.save_manual_policy(payload)
        if success:
            uow.commit()
    if success:
        queue_changed_sync_after_save(request.app.state.runtime)
        return RedirectResponse("/policies/process?manual_saved=1", status_code=303)
    view = present_process_policies_manual_entry(values=submitted, error=message)
    shell = build_shell_context(request, context)
    shell.update({"page_title": "Manual policy entry", "manual_entry": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_manual.html",
        context=shell,
        status_code=422,
    )


@router.get("/policies/process/runs/{run_id}", response_class=HTMLResponse)
def process_policies_run_detail(
    run_id: int,
    request: Request,
    page: int = 1,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    detail = _load_detail(request, context, run_id)
    if detail is None:
        raise ResourceNotFoundError("Extraction run not found.")
    back = f"/policies/process?page={max(1, page)}"
    view = present_process_policies_detail(detail, back_href=back)
    if wants_partial_page(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_run_detail.html",
            context={"run": view},
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update({"page_title": f"Extraction run {run_id}", "run": view})
    return templates.TemplateResponse(
        request=request,
        name="pages/process_policies_run_detail.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )
