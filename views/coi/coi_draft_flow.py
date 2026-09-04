"""Shared COI download audit and Gmail draft orchestration."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import time

import streamlit as st

from core.application.coi_delivery import COIDeliveryService, COIDraftOperationResult
from core.application.coi_workflow import COIGeneratedInterest
from views.coi.page_context import CreateCOPageContext


def record_coi_interests(
    ctx: CreateCOPageContext,
    interests: list[COIGeneratedInterest] | tuple[COIGeneratedInterest, ...],
    *,
    delivery_channel: str = "single_pdf",
) -> None:
    """Persist generated holders only after an explicit delivery action."""

    if not interests:
        return
    with ctx.runtime.session_scope() as interest_session:
        workflow = ctx.fresh_coi_workflow(interest_session)
        for interest in interests:
            result = workflow.record_generated_interest(interest)
            workflow.record_certificate_issuance(
                interest,
                interest_id=result.interest_id,
                delivery_channel=delivery_channel,
            )


def record_coi_download(
    ctx: CreateCOPageContext,
    policy_id: int,
    source: str,
    interests: tuple[COIGeneratedInterest, ...] = (),
) -> None:
    """Save generated holders and record a COI download audit event."""
    record_coi_interests(ctx, interests, delivery_channel=source)
    with ctx.runtime.session_scope() as audit_session:
        ctx.fresh_delivery(audit_session).record_coi_audit(
            "coi.downloaded",
            "success",
            policy_id=policy_id,
            metadata={"source": source},
        )


def record_gmail_draft_event(
    ctx: CreateCOPageContext,
    delivery: COIDeliveryService | None,
    event_name: str,
    **event_data,
) -> None:
    """Record Gmail telemetry without holding the page's DB session in a fragment."""
    if delivery is not None:
        delivery.record_gmail_draft_event(event_name, **event_data)
        return
    with ctx.runtime.session_scope() as event_session:
        ctx.fresh_delivery(event_session).record_gmail_draft_event(event_name, **event_data)


def process_coi_gmail_draft(
    *,
    ctx: CreateCOPageContext,
    operation_service,
    delivery: COIDeliveryService | None,
    credentials: dict,
    operation,
    policy_id: int,
) -> COIDraftOperationResult:
    """Process a queued COI Gmail draft operation and record telemetry."""
    run_id = COIDeliveryService.new_correlation_id("gmail")
    started_at = time.perf_counter()
    result = operation_service.process(
        operation.operation_uuid,
        credentials_info=credentials,
        account_email=st.session_state.get("gmail_authorized_email", ""),
    )
    duration_ms = int((time.perf_counter() - started_at) * 1000)
    event_status = "success" if result.status == "succeeded" else result.status
    if event_status == "failed":
        event_status = "failure"
    record_gmail_draft_event(
        ctx,
        delivery,
        "gmail_coi_draft_created",
        category="gmail",
        status=event_status,
        correlation_id=run_id,
        object_type="policy",
        object_id=policy_id,
        duration_ms=duration_ms,
        message=result.error_message,
        metadata={
            "operation_id": result.operation_uuid,
            "attempt_count": result.attempt_count,
            "attachment_bytes": result.attachment_bytes,
        },
    )
    if result.status in {"ambiguous", "failed"}:
        ctx.services.invalidate_gmail_cache(st.session_state)
    return result


def create_coi_gmail_draft(
    *,
    ctx: CreateCOPageContext,
    operation_service,
    delivery: COIDeliveryService | None,
    credentials: dict,
    sender_email: str,
    recipient_text: str,
    subject: str,
    body_text: str,
    attachment_bytes: bytes,
    attachment_filename: str,
    holder_name: str,
    policy_id: int,
    actor_user_id: int | None,
    generated_interest: COIGeneratedInterest,
    allow_blank_recipient: bool = False,
) -> COIDraftOperationResult:
    """Enqueue and process a single COI Gmail draft; persist the holder only on success."""
    op = operation_service.enqueue(
        sender_email=sender_email,
        recipient_text=recipient_text,
        subject=subject,
        body_text=body_text,
        attachment_bytes=attachment_bytes,
        attachment_filename=attachment_filename,
        holder_name=holder_name,
        policy_id=policy_id,
        actor_user_id=actor_user_id,
        allow_blank_recipient=allow_blank_recipient,
    )
    result = process_coi_gmail_draft(
        ctx=ctx,
        operation_service=operation_service,
        delivery=delivery,
        credentials=credentials,
        operation=op,
        policy_id=policy_id,
    )
    if result.status == "succeeded":
        record_coi_interests(ctx, (generated_interest,), delivery_channel="gmail_draft")
    return result
