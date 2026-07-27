"""Capability-protected Process Policies job resources for React."""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import Response

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.dto.extraction_review import ExtractionReviewRead
from core.application.errors import (
    ApplicationError,
    ApplicationValidationError,
    ConflictError,
    FieldError,
    PayloadTooLargeError,
    ResourceNotFoundError,
    UnsupportedMediaError,
)
from core.application.extraction_jobs import SUPPORTED_POLICY_TYPE_OVERRIDES
from core.application.extraction_review import (
    build_manual_entry_policy_payload,
    form_items_from_collection_drafts,
    parse_manual_entry_form,
    parse_review_collection_overrides,
)
from core.application.job_operations import JobIdempotencyConflictError
from core.application.pdf_upload import validate_pdf_magic_and_type
from web.api.v1.schemas.process_policies import (
    ProcessPoliciesDecisionSummary,
    ProcessPoliciesDiffRow,
    ProcessPoliciesJobData,
    ProcessPoliciesJobResponse,
    ProcessPoliciesManualField,
    ProcessPoliciesManualOptionsData,
    ProcessPoliciesManualOptionsResponse,
    ProcessPoliciesManualSubmitData,
    ProcessPoliciesManualSubmitRequest,
    ProcessPoliciesManualSubmitResponse,
    ProcessPoliciesOptionsData,
    ProcessPoliciesOptionsResponse,
    ProcessPoliciesPolicyTypeOption,
    ProcessPoliciesQueueData,
    ProcessPoliciesQueueResponse,
    ProcessPoliciesQueueRow,
    ProcessPoliciesRetryData,
    ProcessPoliciesRetryResponse,
    ProcessPoliciesReviewCollectionEditor,
    ProcessPoliciesReviewCollectionsRequest,
    ProcessPoliciesReviewCustomerMatch,
    ProcessPoliciesReviewData,
    ProcessPoliciesReviewDiffRow,
    ProcessPoliciesReviewDispositionData,
    ProcessPoliciesReviewDispositionResponse,
    ProcessPoliciesReviewDraftRequest,
    ProcessPoliciesReviewDuplicate,
    ProcessPoliciesReviewEditableField,
    ProcessPoliciesReviewEditableRow,
    ProcessPoliciesReviewField,
    ProcessPoliciesReviewRelatedPolicy,
    ProcessPoliciesReviewResponse,
    ProcessPoliciesReviewSaveRequest,
    ProcessPoliciesReviewTableRow,
    ProcessPoliciesRunDetailData,
    ProcessPoliciesRunDetailResponse,
    ProcessPoliciesRunRow,
    ProcessPoliciesRunsData,
    ProcessPoliciesRunsResponse,
    ProcessPoliciesSaveExtractedData,
    ProcessPoliciesSaveExtractedRequest,
    ProcessPoliciesSaveExtractedResponse,
    ProcessPoliciesUploadData,
    ProcessPoliciesUploadError,
    ProcessPoliciesUploadResponse,
)
from web.presenters.process_policies import (
    present_process_policies_detail,
    present_process_policies_job,
    present_process_policies_list,
    present_process_policies_manual_entry,
    present_process_policies_queue,
    present_process_policies_upload,
)
from web.presenters.process_policies_decision import present_process_policies_decision
from web.security.authorization import require_http_capability

router = APIRouter(prefix="/process-policies", tags=["api-v1-process-policies"])

EXTRACTION_UPLOAD_MAX_FILES = 10
EXTRACTION_QUEUE_LIMIT = 25


def _per_file_idempotency_key(request_key: str, file_sha256: str) -> str:
    combined = f"{request_key}:{file_sha256.lower()}".encode("utf-8")
    return hashlib.sha256(combined).hexdigest()


def _process_policies_react_enabled(request: Request) -> bool:
    return "process-policies" in request.app.state.web_settings.react_enabled_workflows


def _remap_review_href(request: Request, job_uuid: str, href: str | None) -> str | None:
    if href is None:
        return None
    if _process_policies_react_enabled(request):
        return f"/app/policies/process/jobs/{job_uuid}/review"
    return href


def _api_document_href(job_uuid: str, *, has_source_document: bool) -> str | None:
    if not has_source_document:
        return None
    return f"/api/v1/process-policies/jobs/{job_uuid}/document"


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
        validate_pdf_magic_and_type(
            head=b"".join(parts)[:8], content_type=upload.content_type
        )
    return b"".join(parts), digest.hexdigest()


def _decision_summary(request: Request, decision) -> ProcessPoliciesDecisionSummary | None:
    if decision is None:
        return None
    return ProcessPoliciesDecisionSummary(
        decision_available=decision.decision_available,
        can_save_extracted=decision.can_save_extracted,
        save_idempotency_key=decision.save_idempotency_key,
        has_existing_policy=decision.has_existing_policy,
        requires_update_confirmation=decision.requires_update_confirmation,
        is_noop_match=decision.is_noop_match,
        completion_message=decision.completion_message,
        completion_warning=decision.completion_warning,
        unavailable_reason=decision.unavailable_reason,
        review_href=_remap_review_href(request, decision.job_uuid, decision.review_href),
        diff_rows=[
            ProcessPoliciesDiffRow(
                field=row.field,
                label=row.label,
                database_value=row.database_value,
                extracted_value=row.extracted_value,
                change_kind=row.change_kind,
            )
            for row in decision.diff_rows
        ],
    )


def _queue_row(
    request: Request, row, *, error_code: str | None = None
) -> ProcessPoliciesQueueRow:
    return ProcessPoliciesQueueRow(
        job_uuid=row.job_uuid,
        filename=row.filename,
        status=row.status,
        status_label=row.status_label,
        attempt_count=row.attempt_count,
        created_at=row.created_at,
        error_message=row.error_message,
        error_code=error_code,
        review_href=_remap_review_href(request, row.job_uuid, row.review_href),
        job_href=f"/app/policies/process/jobs/{row.job_uuid}",
        can_cancel=row.can_cancel,
        can_retry=row.can_retry,
        decision=_decision_summary(request, row.decision),
    )


def _load_queue(request: Request, context: RequestContext):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        details = service.list_recent_jobs(limit=EXTRACTION_QUEUE_LIMIT)
        reviews = {}
        error_codes = {
            str(detail.snapshot.job_id): detail.snapshot.error_code for detail in details
        }
        for detail in details:
            disposition = str(
                detail.snapshot.result_summary.get("review_disposition") or ""
            )
            if (
                detail.has_review_payload
                and detail.snapshot.status.value == "succeeded"
                and not disposition
            ):
                job_uuid = str(detail.snapshot.job_id)
                try:
                    reviews[job_uuid] = service.get_review_for_job(job_uuid)
                except ApplicationError:
                    continue
    queue = present_process_policies_queue(details, reviews=reviews)
    return queue, error_codes


def _job_payload(request: Request, context: RequestContext, job_uuid: str, *, action_error: str = ""):
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        detail = service.detail(job_uuid)
        if detail is None:
            raise ResourceNotFoundError("Extraction job was not found.")
        review = None
        if detail.has_review_payload and detail.snapshot.status.value == "succeeded":
            try:
                review = service.get_review_for_job(job_uuid)
            except ApplicationError:
                review = None
    view = present_process_policies_job(detail, review=review, action_error=action_error)
    decision = _decision_summary(
        request, present_process_policies_decision(detail, review=review)
    )
    return ProcessPoliciesJobData(
        job_uuid=view.job_uuid,
        status=view.status,
        status_label=view.status_label,
        attempt_count=view.attempt_count,
        finished_at=view.finished_at,
        filename=view.filename,
        error_message=view.error_message,
        error_code=detail.snapshot.error_code,
        action_error=view.action_error,
        run_href=(
            f"/app/policies/process/runs/{detail.extraction_run_id}"
            if detail.extraction_run_id is not None
            else None
        ),
        review_href=_remap_review_href(request, view.job_uuid, view.review_href),
        back_href="/app/policies/process",
        poll=view.poll,
        note=view.note,
        can_retry=view.can_retry,
        retry_unavailable_reason=view.retry_unavailable_reason,
        decision=decision,
    )


def _manual_options(
    *,
    values: dict[str, str] | None = None,
    field_errors: dict[str, str] | None = None,
    error: str = "",
) -> ProcessPoliciesManualOptionsData:
    view = present_process_policies_manual_entry(
        values=values, field_errors=field_errors, error=error
    )
    return ProcessPoliciesManualOptionsData(
        fields=[
            ProcessPoliciesManualField(
                name=field.name,
                label=field.label,
                input_type=field.input_type,
                value=field.value,
                error=field.error,
            )
            for field in view.fields
        ],
        policy_type=view.policy_type,
        policy_type_options=list(view.policy_type_options),
        classification_confidence=view.classification_confidence,
        confidence_options=list(view.confidence_options),
        error=view.error,
        back_href="/app/policies/process",
    )


def _match_meta_from_payload(
    *,
    duplicate_action: str | None,
    confirm_customer_id: int | None,
    customer_match_action: str | None,
    deny_customer_match: bool,
    commercial_owner_name: str,
) -> dict[str, object]:
    meta: dict[str, object] = {}
    action = (duplicate_action or "").strip()
    if action in {"update_existing", "create_new"}:
        meta["duplicate_action"] = action
    if confirm_customer_id is not None and confirm_customer_id > 0:
        meta["confirm_customer_id"] = int(confirm_customer_id)
    customer_action = (customer_match_action or "").strip().lower()
    if customer_action == "deny" or deny_customer_match:
        meta["deny_customer_match"] = True
        meta["confirm_customer_id"] = None
    elif customer_action == "confirm" and confirm_customer_id is not None:
        meta["deny_customer_match"] = False
    owner = (commercial_owner_name or "").strip()
    if owner:
        meta["commercial_owner_name"] = owner
    return meta


def _collections_from_payload(
    collections: ProcessPoliciesReviewCollectionsRequest | None,
):
    if collections is None:
        return None
    flags = {
        "vehicles": collections.vehicles is not None,
        "drivers": collections.drivers is not None,
        "coverages": collections.coverages is not None,
        "interests": collections.interests is not None,
    }
    if not any(flags.values()):
        return None
    items = form_items_from_collection_drafts(
        vehicle_drafts=list(collections.vehicles or []),
        driver_drafts=list(collections.drivers or []),
        coverage_drafts=list(collections.coverages or []),
        interest_drafts=list(collections.interests or []),
    )
    return parse_review_collection_overrides(items, flags=flags)


def _serialize_collection_editor(editor) -> ProcessPoliciesReviewCollectionEditor | None:
    if editor is None:
        return None
    return ProcessPoliciesReviewCollectionEditor(
        kind=editor.kind,
        rows=[
            ProcessPoliciesReviewEditableRow(
                index=row.index,
                values=dict(row.values),
                errors=dict(row.errors),
            )
            for row in editor.rows
        ],
        collection_error=editor.collection_error,
        blocked_reason=editor.blocked_reason,
        enabled=editor.enabled,
    )


def _serialize_review(
    review: ExtractionReviewRead,
    *,
    draft_notice: str = "",
    draft_notice_tone: str = "",
) -> ProcessPoliciesReviewData:
    duplicate = None
    if review.duplicate is not None:
        duplicate = ProcessPoliciesReviewDuplicate(
            status=review.duplicate.status,
            action=review.duplicate.action,
            existing_policy_id=review.duplicate.existing_policy_id,
            message=review.duplicate.message,
            change_count=review.duplicate.change_count,
            has_existing_policy=review.duplicate.has_existing_policy,
            outcome_label=review.duplicate.outcome_label,
            create_new_allowed=review.duplicate.create_new_allowed,
            is_noop=review.duplicate.is_noop,
            existing_policy_number=review.duplicate.existing_policy_number,
        )
    customer_match = None
    if review.customer_match is not None:
        customer_match = ProcessPoliciesReviewCustomerMatch(
            confidence=review.customer_match.confidence,
            customer_id=review.customer_match.customer_id,
            customer_name=review.customer_match.customer_name,
            reason=review.customer_match.reason,
            needs_confirm=review.customer_match.needs_confirm,
            confirmed_customer_id=review.customer_match.confirmed_customer_id,
            denied=review.customer_match.denied,
            commercial_owner_name=review.customer_match.commercial_owner_name,
        )
    return ProcessPoliciesReviewData(
        job_uuid=review.job_uuid,
        available=review.available,
        unavailable_reason=review.unavailable_reason,
        display_filename=review.display_filename,
        extraction_run_id=review.extraction_run_id,
        document_type=review.document_type,
        policy_type=review.policy_type,
        extractable=review.extractable,
        classification_summary=review.classification_summary,
        policy_fields=[
            ProcessPoliciesReviewField(
                label=field.label, value=field.value, confidence=field.confidence
            )
            for field in review.policy_fields
        ],
        editable_policy_fields=[
            ProcessPoliciesReviewEditableField(
                name=field.name,
                label=field.label,
                input_type=field.input_type,
                value=field.value,
                error=field.error,
                confidence=field.confidence,
                evidence_page=field.evidence_page,
                evidence_snippet=field.evidence_snippet,
                edited=field.edited,
                extracted_value=field.extracted_value,
            )
            for field in review.editable_policy_fields
        ],
        coverages=[
            ProcessPoliciesReviewTableRow(cells=dict(row.cells)) for row in review.coverages
        ],
        vehicles=[
            ProcessPoliciesReviewTableRow(cells=dict(row.cells)) for row in review.vehicles
        ],
        drivers=[
            ProcessPoliciesReviewTableRow(cells=dict(row.cells)) for row in review.drivers
        ],
        interests=[
            ProcessPoliciesReviewTableRow(cells=dict(row.cells)) for row in review.interests
        ],
        evidence_fields=[
            ProcessPoliciesReviewField(
                label=field.label, value=field.value, confidence=field.confidence
            )
            for field in review.evidence_fields
        ],
        repair_notes=list(review.repair_notes),
        duplicate=duplicate,
        coverage_truncated=review.coverage_truncated,
        vehicle_truncated=review.vehicle_truncated,
        driver_truncated=review.driver_truncated,
        interest_truncated=review.interest_truncated,
        review_disposition=review.review_disposition,
        review_policy_id=review.review_policy_id,
        can_save=review.can_save,
        can_skip=review.can_skip,
        save_idempotency_key=review.save_idempotency_key,
        skip_idempotency_key=review.skip_idempotency_key,
        vehicle_editor=_serialize_collection_editor(review.vehicle_editor),
        driver_editor=_serialize_collection_editor(review.driver_editor),
        coverage_editor=_serialize_collection_editor(review.coverage_editor),
        interest_editor=_serialize_collection_editor(review.interest_editor),
        draft_version=review.draft_version,
        has_draft=review.has_draft,
        has_source_document=review.has_source_document,
        document_href=_api_document_href(
            review.job_uuid, has_source_document=review.has_source_document
        ),
        is_endorsement=review.is_endorsement,
        endorsement_fields=[
            ProcessPoliciesReviewField(
                label=field.label, value=field.value, confidence=field.confidence
            )
            for field in review.endorsement_fields
        ],
        unknown_fields=[
            ProcessPoliciesReviewField(
                label=field.label, value=field.value, confidence=field.confidence
            )
            for field in review.unknown_fields
        ],
        low_confidence_count=review.low_confidence_count,
        medium_confidence_count=review.medium_confidence_count,
        confidence_filter=review.confidence_filter,
        customer_match=customer_match,
        diff_rows=[
            ProcessPoliciesReviewDiffRow(
                field=row.field,
                label=row.label,
                database_value=row.database_value,
                extracted_value=row.extracted_value,
                edited_value=row.edited_value,
                change_kind=row.change_kind,
            )
            for row in review.diff_rows
        ],
        related_policies=[
            ProcessPoliciesReviewRelatedPolicy(
                policy_id=item.policy_id,
                policy_number=item.policy_number,
                insured_name=item.insured_name,
                carrier_name=item.carrier_name,
                relationship_type=item.relationship_type,
                relationship_label=item.relationship_label,
                score_percent=item.score_percent,
            )
            for item in review.related_policies
        ],
        selected_duplicate_action=review.selected_duplicate_action,
        queue_href="/app/policies/process",
        job_href=f"/app/policies/process/jobs/{review.job_uuid}",
        draft_notice=draft_notice,
        draft_notice_tone=draft_notice_tone,
    )


def _require_review(
    request: Request, context: RequestContext, job_uuid: str, *, confidence: str = ""
) -> ExtractionReviewRead:
    with request.app.state.runtime.unit_of_work() as uow:
        review = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).get_review_for_job(job_uuid, confidence_filter=confidence.strip().lower())
    if review is None:
        raise ResourceNotFoundError("Extraction review was not found.")
    return review


@router.get("/options", response_model=ProcessPoliciesOptionsResponse)
def get_process_policies_options(
    request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesOptionsResponse:
    settings = request.app.state.web_settings
    upload = present_process_policies_upload(
        enabled=settings.extraction_jobs_enabled,
        max_bytes=settings.extraction_upload_max_bytes,
        max_files=EXTRACTION_UPLOAD_MAX_FILES,
    )
    gemini_configured = bool(settings.gemini_api_key)
    return ProcessPoliciesOptionsResponse(
        data=ProcessPoliciesOptionsData(
            extraction_enabled=upload.enabled,
            max_files=upload.max_files,
            max_bytes=upload.max_bytes,
            max_bytes_label=upload.max_bytes_label,
            note=upload.note,
            policy_type_options=[
                ProcessPoliciesPolicyTypeOption(
                    value=option.value,
                    label=option.label,
                    selected=option.selected,
                )
                for option in upload.policy_type_options
            ],
            gemini_state="configured" if gemini_configured else "unconfigured",
            gemini_label="Configured" if gemini_configured else "Not configured",
        )
    )


@router.get("/queue", response_model=ProcessPoliciesQueueResponse)
def get_process_policies_queue(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesQueueResponse:
    queue, error_codes = _load_queue(request, context)
    return ProcessPoliciesQueueResponse(
        data=ProcessPoliciesQueueData(
            empty=queue.empty,
            poll=queue.poll,
            inflight=[
                _queue_row(request, row, error_code=error_codes.get(row.job_uuid))
                for row in queue.inflight_rows
            ],
            decisions=[
                _queue_row(request, row, error_code=error_codes.get(row.job_uuid))
                for row in queue.decision_rows
            ],
            recent=[
                _queue_row(request, row, error_code=error_codes.get(row.job_uuid))
                for row in queue.recent_rows
            ],
        )
    )


@router.post("/uploads", response_model=ProcessPoliciesUploadResponse)
async def upload_process_policies_documents(
    request: Request,
    file: list[UploadFile] = File(...),
    requested_policy_type: str = Form(""),
    force_refresh: str = Form(""),
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesUploadResponse:
    settings = request.app.state.web_settings
    if not settings.extraction_jobs_enabled:
        raise ResourceNotFoundError("Durable extraction upload is not enabled.")
    key = idempotency_key.strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )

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
    errors: list[ProcessPoliciesUploadError] = []
    for upload in uploads:
        label = upload.filename or "document.pdf"
        try:
            content, sha256 = await _read_upload_limited(
                upload, max_bytes=settings.extraction_upload_max_bytes
            )
        except ApplicationError as exc:
            errors.append(ProcessPoliciesUploadError(filename=label, message=exc.detail))
            continue

        per_file_key = _per_file_idempotency_key(key, sha256)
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
            errors.append(ProcessPoliciesUploadError(filename=label, message=message))
            continue

        job_uuid = str(created.snapshot.job_id)
        request.app.state.runtime.dispatch_job(job_uuid)
        succeeded_job_uuids.append(job_uuid)

    return ProcessPoliciesUploadResponse(
        data=ProcessPoliciesUploadData(
            job_uuids=succeeded_job_uuids,
            errors=errors,
            uploaded_count=len(succeeded_job_uuids),
            error_count=len(errors),
        )
    )


@router.get("/jobs/{job_uuid}", response_model=ProcessPoliciesJobResponse)
def get_process_policies_job(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesJobResponse:
    return ProcessPoliciesJobResponse(data=_job_payload(request, context, job_uuid))


@router.post("/jobs/{job_uuid}/cancel", response_model=ProcessPoliciesQueueResponse)
def cancel_process_policies_job(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesQueueResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).cancel_job(job_uuid)
        uow.commit()
    return get_process_policies_queue(request, context)


@router.post("/jobs/{job_uuid}/retry", response_model=ProcessPoliciesRetryResponse)
def retry_process_policies_job(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesRetryResponse:
    key = idempotency_key.strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            created = request.app.state.runtime.extraction_jobs(
                uow.session, actor=context.actor
            ).retry_failed_job(job_uuid, idempotency_key=key)
            uow.commit()
    except JobIdempotencyConflictError as exc:
        raise ConflictError(str(exc), error_code="idempotency.conflict") from exc
    except (ApplicationError, ValueError) as exc:
        message = exc.detail if isinstance(exc, ApplicationError) else str(exc)
        raise ApplicationValidationError(
            message,
            field_errors=(FieldError("job_uuid", message),),
        ) from exc

    new_job_uuid = str(created.snapshot.job_id)
    if created.created:
        request.app.state.runtime.dispatch_job(new_job_uuid)
    return ProcessPoliciesRetryResponse(
        data=ProcessPoliciesRetryData(job_uuid=new_job_uuid, created=created.created)
    )


@router.post(
    "/jobs/{job_uuid}/save-extracted",
    response_model=ProcessPoliciesSaveExtractedResponse,
)
def save_extracted_process_policies_job(
    job_uuid: str,
    payload: ProcessPoliciesSaveExtractedRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesSaveExtractedResponse:
    key = idempotency_key.strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )
    duplicate_action = (payload.duplicate_action or "").strip() or None
    if duplicate_action is not None and duplicate_action not in {
        "update_existing",
        "create_new",
    }:
        raise ApplicationValidationError(
            "The duplicate action is invalid.",
            field_errors=(FieldError("duplicate_action", "Unsupported duplicate action."),),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        result = service.save_review_for_job(
            job_uuid,
            idempotency_key=key,
            duplicate_action=duplicate_action,
            confirm_existing_update=payload.confirm_existing_update,
        )
        next_job_uuid = service.oldest_pending_review_job_uuid(exclude_job_uuid=job_uuid)
        uow.commit()
    return ProcessPoliciesSaveExtractedResponse(
        data=ProcessPoliciesSaveExtractedData(
            disposition=result.disposition,
            job_uuid=job_uuid,
            next_job_uuid=next_job_uuid,
            policy_id=result.policy_id,
        )
    )


@router.get("/jobs/{job_uuid}/review", response_model=ProcessPoliciesReviewResponse)
def get_process_policies_review(
    job_uuid: str,
    request: Request,
    confidence: str = Query(default=""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesReviewResponse:
    review = _require_review(request, context, job_uuid, confidence=confidence)
    return ProcessPoliciesReviewResponse(data=_serialize_review(review))


@router.get("/jobs/{job_uuid}/document")
def get_process_policies_document(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
):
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


@router.post("/jobs/{job_uuid}/review/draft", response_model=ProcessPoliciesReviewResponse)
def upsert_process_policies_review_draft(
    job_uuid: str,
    payload: ProcessPoliciesReviewDraftRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesReviewResponse:
    collections = _collections_from_payload(payload.collections)
    match_meta = _match_meta_from_payload(
        duplicate_action=payload.duplicate_action,
        confirm_customer_id=payload.confirm_customer_id,
        customer_match_action=payload.customer_match_action,
        deny_customer_match=payload.deny_customer_match,
        commercial_owner_name=payload.commercial_owner_name,
    )
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        review = service.upsert_review_draft(
            job_uuid,
            expected_draft_version=payload.expected_draft_version,
            policy_overrides=payload.policy_overrides or None,
            collection_overrides=collections,
            match_meta=match_meta or None,
        )
        uow.commit()
    return ProcessPoliciesReviewResponse(
        data=_serialize_review(review, draft_notice="Draft saved.", draft_notice_tone="success")
    )


@router.post(
    "/jobs/{job_uuid}/review/draft/discard",
    response_model=ProcessPoliciesReviewResponse,
)
def discard_process_policies_review_draft(
    job_uuid: str,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesReviewResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        review = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        ).discard_review_draft(job_uuid)
        uow.commit()
    return ProcessPoliciesReviewResponse(
        data=_serialize_review(
            review,
            draft_notice="Draft discarded. Editors restored from the extraction snapshot.",
            draft_notice_tone="success",
        )
    )


@router.post(
    "/jobs/{job_uuid}/save",
    response_model=ProcessPoliciesReviewDispositionResponse,
)
def save_process_policies_review(
    job_uuid: str,
    payload: ProcessPoliciesReviewSaveRequest,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesReviewDispositionResponse:
    key = idempotency_key.strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )
    collections = _collections_from_payload(payload.collections)
    match_meta = _match_meta_from_payload(
        duplicate_action=payload.duplicate_action,
        confirm_customer_id=payload.confirm_customer_id,
        customer_match_action=payload.customer_match_action,
        deny_customer_match=payload.deny_customer_match,
        commercial_owner_name=payload.commercial_owner_name,
    )
    related_policy_id = payload.related_policy_id
    relationship_type = (payload.relationship_type or "").strip() or None
    if related_policy_id is not None and related_policy_id < 1:
        related_policy_id = None
    if related_policy_id is None:
        relationship_type = None
    elif not relationship_type:
        related_policy_id = None
    confirm_customer_id = match_meta.get("confirm_customer_id")
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        result = service.save_review_for_job(
            job_uuid,
            idempotency_key=key,
            policy_overrides=payload.policy_overrides or None,
            collection_overrides=collections,
            duplicate_action=str(match_meta.get("duplicate_action") or "") or None,
            confirm_existing_update=payload.confirm_existing_update,
            confirm_customer_id=int(confirm_customer_id) if confirm_customer_id is not None else None,
            deny_customer_match=bool(match_meta.get("deny_customer_match")),
            commercial_owner_name=str(match_meta.get("commercial_owner_name") or ""),
            related_policy_id=related_policy_id,
            relationship_type=relationship_type,
        )
        next_job_uuid = service.oldest_pending_review_job_uuid(exclude_job_uuid=job_uuid)
        uow.commit()
    return ProcessPoliciesReviewDispositionResponse(
        data=ProcessPoliciesReviewDispositionData(
            disposition=result.disposition,
            job_uuid=job_uuid,
            next_job_uuid=next_job_uuid,
            policy_id=result.policy_id,
            message=result.message,
        )
    )


@router.post(
    "/jobs/{job_uuid}/skip",
    response_model=ProcessPoliciesReviewDispositionResponse,
)
def skip_process_policies_review(
    job_uuid: str,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesReviewDispositionResponse:
    key = idempotency_key.strip()
    if not key:
        raise ApplicationValidationError(
            "A valid idempotency key is required.",
            field_errors=(FieldError("Idempotency-Key", "Required."),),
        )
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.extraction_jobs(
            uow.session, actor=context.actor
        )
        result = service.skip_review_for_job(job_uuid, idempotency_key=key)
        next_job_uuid = service.oldest_pending_review_job_uuid(exclude_job_uuid=job_uuid)
        uow.commit()
    return ProcessPoliciesReviewDispositionResponse(
        data=ProcessPoliciesReviewDispositionData(
            disposition=result.disposition,
            job_uuid=job_uuid,
            next_job_uuid=next_job_uuid,
            policy_id=result.policy_id,
            message=result.message,
        )
    )


@router.get("/manual", response_model=ProcessPoliciesManualOptionsResponse)
def get_process_policies_manual(
    _request: Request,
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesManualOptionsResponse:
    return ProcessPoliciesManualOptionsResponse(data=_manual_options())


@router.post("/manual", response_model=ProcessPoliciesManualSubmitResponse)
def submit_process_policies_manual(
    payload: ProcessPoliciesManualSubmitRequest,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesManualSubmitResponse:
    submitted = {str(key): str(value or "") for key, value in payload.values.items()}
    try:
        values = parse_manual_entry_form(submitted)
    except ApplicationValidationError as exc:
        field_errors = {item.field: item.message for item in exc.field_errors}
        return ProcessPoliciesManualSubmitResponse(
            data=ProcessPoliciesManualSubmitData(
                saved=False,
                message=exc.detail,
                form=_manual_options(
                    values=submitted, field_errors=field_errors, error=exc.detail
                ),
            )
        )

    policy_payload = build_manual_entry_policy_payload(values)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.policy_review(uow.session, actor=context.actor)
        policy_payload["account_type"] = service.account_type_for_policy_type(
            values["policy_type"]
        )
        success, message = service.save_manual_policy(policy_payload)
        if success:
            uow.commit()
    if success:
        return ProcessPoliciesManualSubmitResponse(
            data=ProcessPoliciesManualSubmitData(saved=True, message=message or "")
        )
    return ProcessPoliciesManualSubmitResponse(
        data=ProcessPoliciesManualSubmitData(
            saved=False,
            message=message,
            form=_manual_options(values=submitted, error=message),
        )
    )


@router.get("/runs", response_model=ProcessPoliciesRunsResponse)
def list_process_policies_runs(
    request: Request,
    page: int = Query(default=1, ge=1),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesRunsResponse:
    settings = request.app.state.web_settings
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            result = request.app.state.runtime.extraction_runs(uow.session).list_runs(
                page=page,
                page_size=25,
            )
    except ValueError as exc:
        raise ApplicationValidationError(
            "The extraction run list options are invalid.",
            field_errors=(FieldError("page", str(exc)),),
        ) from exc
    upload = present_process_policies_upload(
        enabled=settings.extraction_jobs_enabled,
        max_bytes=settings.extraction_upload_max_bytes,
        max_files=EXTRACTION_UPLOAD_MAX_FILES,
    )
    view = present_process_policies_list(result, upload=upload)
    return ProcessPoliciesRunsResponse(
        data=ProcessPoliciesRunsData(
            page=result.page,
            page_size=result.page_size,
            total_items=result.total_items,
            total_pages=max(1, result.total_pages),
            has_previous=result.has_previous,
            has_next=result.has_next,
            empty=view.empty,
            items=[
                ProcessPoliciesRunRow(
                    id=row.id,
                    status=row.status,
                    correlation_id=row.correlation_id,
                    document_sha256_short=row.document_sha256_short,
                    started_at=row.started_at,
                    completed_at=row.completed_at,
                    duration_label=row.duration_label,
                    document_type=row.document_type,
                    policy_type=row.policy_type,
                    model=row.model,
                    policy_id_label=row.policy_id_label,
                    detail_href=f"/app/policies/process/runs/{row.id}",
                )
                for row in view.rows
            ],
            migration_note=view.migration_note,
        )
    )


@router.get("/runs/{run_id}", response_model=ProcessPoliciesRunDetailResponse)
def get_process_policies_run(
    run_id: int,
    request: Request,
    page: int = Query(default=1, ge=1),
    _context: RequestContext = Depends(require_http_capability(Capability.POLICY_WRITE)),
) -> ProcessPoliciesRunDetailResponse:
    with request.app.state.runtime.unit_of_work() as uow:
        detail = request.app.state.runtime.extraction_runs(uow.session).get_run(run_id)
    if detail is None:
        raise ResourceNotFoundError("Extraction run not found.")
    view = present_process_policies_detail(
        detail, back_href=f"/app/policies/process?page={max(1, page)}"
    )
    return ProcessPoliciesRunDetailResponse(
        data=ProcessPoliciesRunDetailData(
            id=view.id,
            status=view.status,
            correlation_id=view.correlation_id,
            document_sha256=view.document_sha256,
            document_sha256_short=view.document_sha256_short,
            started_at=view.started_at,
            completed_at=view.completed_at,
            duration_label=view.duration_label,
            requested_policy_type=view.requested_policy_type,
            resolved_policy_type=view.resolved_policy_type,
            document_type=view.document_type,
            extraction_goal=view.extraction_goal,
            routing_source=view.routing_source,
            source=view.source,
            contract_version=view.contract_version,
            routing_model=view.routing_model,
            extraction_model=view.extraction_model,
            config_fingerprint=view.config_fingerprint,
            input_tokens=view.input_tokens,
            cached_input_tokens=view.cached_input_tokens,
            output_tokens=view.output_tokens,
            total_tokens=view.total_tokens,
            cost_label=view.cost_label,
            retry_count=view.retry_count,
            error_class=view.error_class,
            policy_id_label=view.policy_id_label,
            document_id_label=view.document_id_label,
            step_count=view.step_count,
            quality_flag_count=view.quality_flag_count,
            back_href=view.back_href,
            policy_href=view.policy_href,
        )
    )
