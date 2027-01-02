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
from core.application.coi_summary_save import MALFORMED_COI_DATA_ERROR_CODE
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
    FAST_SAVE_OVERRIDES_ERROR_CODE,
    FAST_SAVE_VERSION_REQUIRED_ERROR_CODE,
    INVALID_NAIC_ERROR_CODE,
    REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE,
    SUPPORTED_POLICY_TYPE_OVERRIDES,
    JobReviewSaveCommand,
)
from core.application.extraction_review import (
    ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS,
    INVALID_GL_DETAILS_ERROR_CODE,
    build_manual_entry_policy_payload,
    parse_manual_entry_form,
    parse_review_collection_overrides,
    submitted_review_gl_details,
    validate_review_gl_details,
)
from core.application.identity_service import ReviewIdentityDecision
from core.application.job_operations import JobIdempotencyConflictError
from core.application.pdf_upload import store_quarantine_pdf, validate_pdf_magic_and_type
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
    present_process_policies_detail,
    present_process_policies_job,
    present_process_policies_list,
    present_process_policies_manual_entry,
    present_process_policies_queue,
    present_process_policies_review,
    present_process_policies_upload,
    saved_policy_id,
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
        "gl_details_present",
        "gl_classes_present",
    }
)
_COLLECTION_PREFIXES = (
    "vehicles.",
    "drivers.",
    "coverages.",
    "interests.",
    "gl_details.",
    "gl_classes.",
)
_FORM_RESERVED = frozenset(
    {
        "_csrf",
        "idempotency_key",
        "save_mode",
        "expected_draft_version",
        "expected_state_token",
        "replace_legacy_limit_edits",
        "duplicate_action",
        "update_mode",
        "edited_fields",
        "confirm_existing_update",
        "reviewed_diff_token",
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
_HTTP_422_ERROR_CODES = frozenset(
    {
        "validation.required_fields",
        MALFORMED_COI_DATA_ERROR_CODE,
        INVALID_GL_DETAILS_ERROR_CODE,
        INVALID_NAIC_ERROR_CODE,
        FAST_SAVE_OVERRIDES_ERROR_CODE,
        FAST_SAVE_VERSION_REQUIRED_ERROR_CODE,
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
        if "edited_fields" in form and name not in str(form.get("edited_fields")).split(","):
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


def _parse_expected_draft_version(raw) -> int | None:
    # Older clients also supplied a numeric version. New forms use the snapshot token.
    if raw is None or not str(raw).strip():
        return None
    try:
        value = int(str(raw))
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


def _saved_policy(request: Request, context: RequestContext, policy_id: int | None = None):
    if policy_id is None:
        params = request.query_params
        if not any(
            params.get(flag) == "1"
            for flag in ("manual_saved", "saved", "prior_saved", "prior_noop")
        ):
            return None
        raw = params.get("policy_id", "")
        if not raw.isdecimal() or len(raw) > 18:
            return None
        policy_id = int(raw)
    with request.app.state.runtime.unit_of_work() as uow:
        return request.app.state.runtime.coi_query(uow.session, actor=context.actor).policy_context(
            policy_id
        )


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
    submitted_token: str | None = None,
):
    if review is None:
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).get_review_for_job(job_uuid, confidence_filter=confidence_filter)
    if review is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    # Error pages may contain local edits. Never give them a more recent write token.
    if submitted_token is not None and (
        status_code == 409 or submitted_token != review.review_state_token
    ):
        review = replace(review, review_state_token="")
    view = present_process_policies_review(
        review,
        notice=notice,
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
    )
    review_context = {
        "review": view,
        "saved_policy": _saved_policy(request, context, review.review_policy_id),
        "no_change": review.review_disposition == "noop_acknowledged",
        "csrf_token": request.state.web_session.csrf_token,
    }
    if wants_fragment_response(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/process_policies_review.html",
            context=review_context,
            status_code=status_code,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Extraction review",
            **review_context,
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
                # Each review opens its own short UoW so artifact reads run outside DB transactions.
                with request.app.state.runtime.unit_of_work() as uow:
                    reviews[job_uuid] = request.app.state.runtime.extraction_jobs(
                        uow.session, actor=context.actor
                    ).get_review_for_job(job_uuid)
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
    conflict: str = "",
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
            context={
                "queue": queue,
                "csrf_token": request.state.web_session.csrf_token,
                "conflict": conflict,
            },
            status_code=409 if conflict else 200,
            headers={"Vary": HTMX_VARY_HEADERS},
        )
    return RedirectResponse("/policies/process", status_code=303)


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
        "saved_policy": _saved_policy(request, context, saved_policy_id(detail)),
        "no_change": detail.snapshot.result_summary.get("review_disposition")
        == "noop_acknowledged",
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
    shell.update(
        {
            "page_title": "Process Policies",
            "runs": view,
            "queue": queue,
            "saved_policy": _saved_policy(request, context),
        }
    )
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
        quarantined = None
        try:
            # Phase 1: short read-only admission/idempotency check.
            with request.app.state.runtime.unit_of_work() as uow:
                existing = request.app.state.runtime.extraction_jobs(
                    uow.session, actor=context.actor
                ).precheck_process_pdf_upload(
                    sha256=sha256,
                    idempotency_key=per_file_key,
                    requested_policy_type=policy_type,
                    force_refresh=force_refresh_flag,
                )
            if existing is not None:
                created = existing
            else:
                # Phase 2: quarantine upload to artifact store outside any DB transaction (M5).
                quarantined = store_quarantine_pdf(
                    request.app.state.runtime.artifact_store(),
                    content=content,
                    sha256=sha256,
                    filename=upload.filename,
                    content_type=upload.content_type,
                    max_bytes=settings.extraction_upload_max_bytes,
                )
                # Phase 3: short fenced DB write (FOR UPDATE cap check + job/artifact insert).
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
                        quarantined_upload=quarantined,
                    )
                    uow.commit()
                if not created.created:
                    with contextlib.suppress(Exception):
                        request.app.state.runtime.artifact_store().delete(quarantined.storage_key)
                quarantined = None
        except (ApplicationError, ValueError) as exc:
            if quarantined is not None:
                with contextlib.suppress(Exception):
                    request.app.state.runtime.artifact_store().delete(quarantined.storage_key)
            message = exc.detail if isinstance(exc, ApplicationError) else str(exc)
            error_messages.append(f"{label}: {message}")
            continue
        except Exception:
            if quarantined is not None:
                with contextlib.suppress(Exception):
                    request.app.state.runtime.artifact_store().delete(quarantined.storage_key)
            raise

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
    expected_state_token: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).discard_failed_job(job_uuid, expected_state_token=expected_state_token)
            uow.commit()
    except StaleVersionError:
        message = "This review changed. The latest version is still in the queue."
        if is_htmx_request(request):
            return _queue_status_response(request, context, conflict=message)
        return _review_page(
            request,
            context,
            job_uuid,
            draft_notice=message,
            draft_notice_tone="error",
            status_code=409,
        )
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
    elif request.query_params.get("prior_noop") == "1" and not request.query_params.get(
        "policy_id"
    ):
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


def _draft_notice(request, job_uuid, status, message, review=None):
    return templates.TemplateResponse(
        request=request,
        name="fragments/process_policies_draft_notice.html",
        context={
            "job_uuid": job_uuid,
            "message": message,
            "saved": review,
            "conflict": status == 409,
        },
        status_code=status,
        headers={"Vary": HTMX_VARY_HEADERS},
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
    submitted_gl = submitted_review_gl_details(form)
    expected_state_token = str(form.get("expected_state_token") or "").strip()
    autosave = (
        is_htmx_request(request)
        and hx_target_id(request) == "process-policies-draft-notice"
        and not request.query_params.get("refresh_mode")
    )
    try:
        expected_version = _parse_expected_draft_version(form.get("expected_draft_version"))
        overrides = _policy_overrides_from_form(form, ignore_htmx_autosave_internal_keys=True)
        collections = _collection_overrides_from_form(form)
        product_extensions = validate_review_gl_details(submitted_gl)
        match_meta = _match_meta_from_form(form)
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).upsert_review_draft(
                job_uuid,
                expected_draft_version=expected_version,
                expected_state_token=expected_state_token,
                require_state_token=True,
                include_preview=not autosave,
                update_mode=form.get("update_mode"),
                replace_legacy_limit_edits=str(form.get("replace_legacy_limit_edits") or "") == "1",
                policy_overrides=overrides or None,
                collection_overrides=collections,
                product_extension_overrides=product_extensions,
                match_meta=match_meta or None,
            )
            uow.commit()
    except (StaleVersionError, ApplicationValidationError) as exc:
        status = 409 if isinstance(exc, StaleVersionError) else 422
        if autosave:
            return _draft_notice(request, job_uuid, status, exc.detail)
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).build_review_with_submitted_values(
                job_uuid,
                policy_overrides=overrides,
                collection_overrides=collections,
                product_extension_overrides=submitted_gl,
                update_mode=form.get("update_mode"),
                policy_field_errors={item.field: item.message for item in exc.field_errors},
            )
        return _review_page(
            request,
            context,
            job_uuid,
            review=review,
            draft_notice=exc.detail,
            draft_notice_tone="error",
            status_code=status,
            submitted_token=expected_state_token,
        )
    if autosave:
        return _draft_notice(request, job_uuid, 200, "Draft saved.", review)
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
async def process_policies_job_review_draft_discard(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    try:
        expected_draft_version = _parse_expected_draft_version(form.get("expected_draft_version"))
        expected_state_token = str(form.get("expected_state_token") or "").strip()
        with request.app.state.runtime.unit_of_work() as uow:
            review = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).discard_review_draft(
                job_uuid,
                expected_draft_version=expected_draft_version,
                expected_state_token=expected_state_token,
                require_freshness=True,
            )
            uow.commit()
    except (StaleVersionError, ApplicationValidationError) as exc:
        conflict = isinstance(exc, StaleVersionError)
        return _review_page(
            request,
            context,
            job_uuid,
            draft_notice=(
                "This draft changed. The latest saved draft is now shown. Review it before discarding."
                if conflict
                else exc.detail
            ),
            draft_notice_tone="error",
            status_code=409 if conflict else 422,
        )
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


@router.post("/policies/process/jobs/{job_uuid}/review/differences", response_class=HTMLResponse)
async def process_policies_review_differences(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    """Compare the live form, including unsaved rows and explicit empty collections."""
    form = await request.form()
    overrides = _policy_overrides_from_form(form)
    collections = _collection_overrides_from_form(form)
    extensions = validate_review_gl_details(submitted_review_gl_details(form))
    action = _match_meta_from_form(form).get("duplicate_action")
    with request.app.state.runtime.unit_of_work() as uow:
        review = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).build_review_with_submitted_values(
            job_uuid,
            policy_overrides=overrides,
            collection_overrides=collections,
            product_extension_overrides=extensions,
            selected_duplicate_action=str(action or ""),
            update_mode=form.get("update_mode"),
        )
    if review is None:
        raise ResourceNotFoundError("Extraction job was not found.")
    if not review.can_save or form.get("expected_state_token") != review.review_state_token:
        return Response(status_code=409)
    if review.duplicate is None:
        # The submitted edits could not be resolved into a valid candidate.
        return Response(status_code=422)
    return templates.TemplateResponse(
        request=request,
        name="fragments/process_policies_differences.html",
        context={"review": present_process_policies_review(review), "live_preview": True},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/policies/process/jobs/{job_uuid}/save")
async def process_policies_job_save(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    form = await request.form()
    if str(form.get("abandon") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return process_policies_job_discard_failed(
            job_uuid,
            request,
            expected_state_token=str(form.get("expected_state_token") or ""),
            context=context,
        )
    idempotency_key = str(form.get("idempotency_key") or "").strip()
    overrides = None
    collections = None
    submitted_gl = submitted_review_gl_details(form)
    product_extensions = submitted_gl
    duplicate_action = None
    related_policy_id, relationship_type = _relationship_from_form(form)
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
    save_mode = str(form.get("save_mode") or "").strip().lower()
    expected_state_token = str(form.get("expected_state_token") or "").strip() or None
    is_fast_save = save_mode == "fast_save" or return_to == "queue"
    try:
        if not idempotency_key:
            raise ApplicationValidationError(
                "A valid idempotency key is required.",
                field_errors=(FieldError("idempotency_key", "Required."),),
            )
        overrides = _policy_overrides_from_form(form)
        collections = _collection_overrides_from_form(form)
        match_meta = _match_meta_from_form(form)
        confirm_customer_id = match_meta.get("confirm_customer_id")
        deny_customer_match = bool(match_meta.get("deny_customer_match"))
        commercial_owner_name = str(match_meta.get("commercial_owner_name") or "")
        create_customer_name = str(match_meta.get("create_customer_name") or "")
        duplicate_action = str(match_meta.get("duplicate_action") or "") or None
        if save_mode not in {"", "review", "fast_save"}:
            raise ApplicationValidationError(
                "Unsupported save mode.",
                error_code=FAST_SAVE_OVERRIDES_ERROR_CODE,
                field_errors=(FieldError("save_mode", "Unsupported save mode."),),
            )
        expected_draft_version = _parse_expected_draft_version(form.get("expected_draft_version"))
        # Fast-save approves the untouched extraction only.
        if is_fast_save:
            expected_draft_version = 0
        product_extensions = validate_review_gl_details(submitted_gl)
        with request.app.state.runtime.unit_of_work() as uow:
            result = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).save_review(
                JobReviewSaveCommand(
                    job_uuid=job_uuid,
                    idempotency_key=idempotency_key,
                    policy_overrides=overrides or None,
                    collection_overrides=collections,
                    product_extension_overrides=product_extensions,
                    duplicate_action=duplicate_action,
                    update_mode=form.get("update_mode"),
                    confirm_existing_update=confirm_existing_update,
                    reviewed_diff_token=str(form.get("reviewed_diff_token") or "").strip(),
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
                    require_pass=is_fast_save,
                    expected_draft_version=expected_draft_version,
                    expected_state_token=expected_state_token,
                    require_state_token=True,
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
                product_extension_overrides=product_extensions,
                selected_duplicate_action=duplicate_action or "",
                update_mode=form.get("update_mode"),
                policy_field_errors={item.field: item.message for item in exc.field_errors},
            )
        status_code = (
            422
            if isinstance(exc, ApplicationValidationError)
            and exc.error_code in _HTTP_422_ERROR_CODES
            else 503
            if exc.error_code == REVIEW_DRAFT_UNAVAILABLE_ERROR_CODE
            else _application_status(exc)
        )
        return _review_page(
            request,
            context,
            job_uuid,
            review=review,
            draft_notice=exc.detail,
            draft_notice_tone="error",
            status_code=status_code,
            submitted_token=expected_state_token or "",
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
    # Queue saves stay in the workspace. Document review advances to the next pending job.
    is_queue_save = return_to == "queue" or request.headers.get("HX-Request", "").lower() == "true"
    no_change = result.disposition == "noop_acknowledged"
    if next_job_uuid and not is_queue_save:
        location = _next_review_location(next_job_uuid)
        if result.policy_id is not None:
            flag = "prior_noop" if no_change else "prior_saved"
            location += f"?{flag}=1&policy_id={int(result.policy_id)}"
        return RedirectResponse(location, status_code=303)
    location = _process_saved_redirect(result.policy_id)
    if no_change:
        location += "&noop=1"
    return RedirectResponse(location, status_code=303)


@router.post("/policies/process/jobs/{job_uuid}/skip")
def process_policies_job_skip(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Form(...),
    expected_state_token: str = Form(""),
    return_to: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            request.app.state.runtime.extraction_jobs(uow.session, actor=context.actor).skip_review(
                job_uuid, idempotency_key=idempotency_key, expected_state_token=expected_state_token
            )
            uow.commit()
    except StaleVersionError as exc:
        return _review_page(
            request,
            context,
            job_uuid,
            draft_notice=exc.detail,
            draft_notice_tone="error",
            status_code=409,
        )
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
        policy_id, message = service.create_manual_policy(payload)
        if policy_id is not None:
            uow.commit()
    if policy_id is not None:
        queue_changed_sync_after_save(request.app.state.runtime)
        return RedirectResponse(
            f"/policies/process?manual_saved=1&policy_id={policy_id}", status_code=303
        )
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
