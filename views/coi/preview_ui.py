"""COI preview, PDF generation, and delivery UI for the Create COI page."""

from __future__ import annotations

import hashlib
import time

import streamlit as st

from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import (
    COIGenerationOptions,
    COIWorkflowService,
    build_coi_email_body as workflow_build_coi_email_body,
    build_coi_email_subject as workflow_build_coi_email_subject,
    safe_coi_pdf_filename as workflow_safe_coi_pdf_filename,
    single_coi_input_signature as workflow_single_coi_input_signature,
)
from core.coi_draft_operations import validate_recipients
from core.database import get_session
from core.gmail_service import invalidate_gmail_service_cache
from core.telemetry import new_correlation_id
from views.coi.gmail_draft_ui import gmail_credentials_for_current_user as _gmail_credentials_for_current_user
from views.coi.page_context import CreateCOPageContext

GMAIL_API_DRAFT_CAPTION = (
    "Create Gmail draft prepares a draft with the PDF attached. "
    "Then click Open Gmail draft to review and send."
)


def _build_coi_email_subject(insured_name: str) -> str:
    return workflow_build_coi_email_subject(insured_name)


def _build_coi_email_body(insured_name: str) -> str:
    return workflow_build_coi_email_body(insured_name)


def _single_coi_draft_matches(
    op,
    *,
    holder_name: str,
    ignored_uuid: str | None,
    current_hash: str,
) -> bool:
    """Match a persisted single-COI draft operation to the current preview."""
    return (
        op.batch_uuid is None
        and op.operation_uuid != ignored_uuid
        and (op.holder_name or "") == (holder_name or "")
        and op.attachment_sha256 == current_hash
    )


def _single_coi_input_signature(
    policy_data: dict,
    holder_data: dict,
    desc_font_size: int,
) -> str:
    return workflow_single_coi_input_signature(policy_data, holder_data, desc_font_size)


def _safe_coi_pdf_filename(insured_name: str, holder_name: str) -> str:
    """Build a Windows-safe COI PDF filename."""
    return workflow_safe_coi_pdf_filename(insured_name, holder_name)


def _record_single_coi_telemetry_once(
    delivery: COIDeliveryService | None,
    *,
    signature: str,
    policy_id: int | None,
    status: str,
    correlation_id: str,
    duration_ms: int | None = None,
    message: str | None = None,
    metadata: dict | None = None,
    count_value: int | None = None,
) -> None:
    """Record single COI generation once per input signature (Streamlit rerun safe)."""
    if delivery is None:
        return
    dedupe_key = f"coi_single_telemetry_{signature}"
    if st.session_state.get(dedupe_key):
        return
    st.session_state[dedupe_key] = True
    delivery.record_telemetry(
        "coi_generated_single",
        category="coi",
        status=status,
        correlation_id=correlation_id,
        object_type="policy" if policy_id is not None else None,
        object_id=policy_id,
        duration_ms=duration_ms,
        count_value=1 if status == "success" and count_value is None else count_value,
        message=message,
        metadata=metadata,
    )


def _record_gmail_draft_event(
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


def _record_coi_download(ctx: CreateCOPageContext, policy_id: int, source: str) -> None:
    with ctx.runtime.session_scope() as audit_session:
        ctx.fresh_delivery(audit_session).record_coi_audit(
            "coi.downloaded",
            "success",
            policy_id=policy_id,
            metadata={"source": source},
        )


def _get_or_generate_single_coi_pdf(
    policy_data: dict,
    holder_data: dict,
    desc_font_size: int,
    *,
    coi_workflow: COIWorkflowService,
    delivery: COIDeliveryService | None = None,
    policy_id: int | None = None,
    coi_type: str | None = None,
    selected_vehicle_count: int = 0,
) -> bytes | None:
    """Reuse the current session's PDF until its generation inputs change."""
    signature = _single_coi_input_signature(policy_data, holder_data, desc_font_size)
    cache_key = "single_coi_pdf_cache"
    cached = st.session_state.get(cache_key)
    if isinstance(cached, dict) and cached.get("signature") == signature:
        return cached["pdf"]

    result = coi_workflow.generate_pdf_from_payload(
        policy_data,
        holder_data,
        COIGenerationOptions(
            desc_font_size=desc_font_size,
            coi_type=coi_type or policy_data.get("coi_type"),
            selected_vehicle_count=selected_vehicle_count,
        ),
        policy_id=policy_id,
    )
    pdf = result.pdf
    telemetry_metadata = {
        "coi_type": coi_type or policy_data.get("coi_type"),
        "selected_vehicle_count": selected_vehicle_count,
    }
    if pdf:
        st.session_state[cache_key] = {"signature": signature, "pdf": pdf}
        telemetry_metadata["output_bytes"] = len(pdf)
        _record_single_coi_telemetry_once(
            delivery,
            signature=signature,
            policy_id=policy_id,
            status="success",
            correlation_id=result.correlation_id,
            duration_ms=result.duration_ms,
            metadata=telemetry_metadata,
        )
    else:
        _record_single_coi_telemetry_once(
            delivery,
            signature=signature,
            policy_id=policy_id,
            status="failure",
            correlation_id=result.correlation_id,
            duration_ms=result.duration_ms,
            message="COI generator returned no PDF.",
            metadata=telemetry_metadata,
        )
    return pdf


def _render_generated_coi_actions(
    *,
    ctx: CreateCOPageContext,
    policy_id: int,
    pdf: bytes,
    filename: str,
    insured_name: str,
    holder_name: str,
    recipient_email: str,
    key_suffix: str,
    use_fragment_delivery: bool = False,
) -> None:
    st.download_button(
        "Download COI",
        data=pdf,
        file_name=filename,
        mime="application/pdf",
        key=f"download_coi_{key_suffix}",
        on_click=_record_coi_download,
        args=(ctx, policy_id, "single_pdf"),
    )

    delivery = None if use_fragment_delivery else ctx.delivery
    credentials = _gmail_credentials_for_current_user(ctx.services)
    sender_email = st.session_state.get("current_app_user_email", "")
    current_user = st.session_state.get("current_app_user") or {}
    actor_user_id = current_user.get("id")
    recipient_result = validate_recipients(recipient_email)
    if credentials:
        st.caption(GMAIL_API_DRAFT_CAPTION)
        if recipient_result.invalid_tokens:
            st.error("Fix invalid recipient email: " + ", ".join(recipient_result.invalid_tokens))

        operation_session = get_session(st.session_state.db_engine)
        try:
            operation_service = ctx.services.draft_operations(operation_session)
            operation_service.recover_stale_processing()
            operation_key = f"coi_operation_uuid_{key_suffix}"
            selected_uuid = st.session_state.get(operation_key)
            ignored_uuid = st.session_state.get(f"gmail_ignore_operation_uuid_{key_suffix}")
            if not selected_uuid:
                current_hash = hashlib.sha256(pdf).hexdigest()
                matching = [
                    op
                    for op in operation_service.list_operations(
                        policy_id=policy_id, actor_user_id=actor_user_id, limit=50
                    )
                    if _single_coi_draft_matches(
                        op,
                        holder_name=holder_name,
                        ignored_uuid=ignored_uuid,
                        current_hash=current_hash,
                    )
                ]
                selected_uuid = matching[0].operation_uuid if matching else None
            operation = operation_service.get(selected_uuid) if selected_uuid else None

            def process_and_record(op):
                run_id = new_correlation_id("gmail")
                started_at = time.perf_counter()
                result = operation_service.process(
                    op.operation_uuid,
                    credentials_info=credentials,
                    account_email=st.session_state.get("gmail_authorized_email", ""),
                )
                duration_ms = int((time.perf_counter() - started_at) * 1000)
                event_status = "success" if result.status == "succeeded" else result.status
                if event_status == "failed":
                    event_status = "failure"
                _record_gmail_draft_event(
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
                    invalidate_gmail_service_cache(st.session_state)
                return result

            create_allowed = not recipient_result.invalid_tokens and bool(recipient_result.addresses)
            if operation and operation.status == "succeeded":
                st.success("Gmail draft created with the COI attached.")
                st.link_button("Open Gmail draft", operation.provider_url, type="primary")
                if st.button("Create another draft", key=f"create_another_{key_suffix}"):
                    st.session_state.pop(operation_key, None)
                    st.session_state[f"gmail_ignore_operation_uuid_{key_suffix}"] = operation.operation_uuid
                    st.rerun()
            elif operation and operation.status == "ambiguous":
                st.warning(operation.error_message or "Gmail draft status is ambiguous.")
                if st.button("Reconcile with Gmail", key=f"reconcile_{key_suffix}"):
                    operation_service.reconcile(
                        operation.operation_uuid,
                        credentials_info=credentials,
                        account_email=st.session_state.get("gmail_authorized_email", ""),
                    )
                    st.rerun()
                if operation.error_code == "draft_not_found" and st.button(
                    "Create a replacement draft",
                    key=f"replace_{key_suffix}",
                ):
                    st.session_state.pop(operation_key, None)
                    st.session_state[f"gmail_ignore_operation_uuid_{key_suffix}"] = operation.operation_uuid
                    st.rerun()
            elif operation and operation.status == "failed":
                st.error(operation.error_message or "Gmail draft creation failed.")
                if st.button("Retry failed draft", key=f"retry_{key_suffix}"):
                    operation_service.retry_failed(operation.operation_uuid)
                    process_and_record(operation)
                    st.rerun()
            elif operation and operation.status in {"queued", "processing"}:
                st.info(f"Draft operation is {operation.status}.")
                if operation.status == "queued" and st.button(
                    "Resume draft creation", key=f"resume_single_{key_suffix}"
                ):
                    process_and_record(operation)
                    st.rerun()
            elif create_allowed and st.button(
                "Create Gmail draft", key=f"create_gmail_draft_{key_suffix}", type="primary"
            ):
                op = operation_service.enqueue(
                    sender_email=sender_email,
                    recipient_text=recipient_email,
                    subject=_build_coi_email_subject(insured_name),
                    body_text=_build_coi_email_body(insured_name),
                    attachment_bytes=pdf,
                    attachment_filename=filename,
                    holder_name=holder_name,
                    policy_id=policy_id,
                    actor_user_id=actor_user_id,
                )
                st.session_state[operation_key] = op.operation_uuid
                st.session_state.pop(f"gmail_ignore_operation_uuid_{key_suffix}", None)
                process_and_record(op)
                st.rerun()
            elif recipient_result.is_blank:
                st.warning("No recipient is saved. Add the address in Gmail before sending.")
                confirm_blank = st.checkbox(
                    "I will add and verify the recipient in Gmail",
                    key=f"confirm_blank_recipient_{key_suffix}",
                )
                if st.button(
                    "Create draft without recipient",
                    key=f"create_blank_gmail_draft_{key_suffix}",
                    disabled=not confirm_blank,
                ):
                    op = operation_service.enqueue(
                        sender_email=sender_email,
                        recipient_text="",
                        subject=_build_coi_email_subject(insured_name),
                        body_text=_build_coi_email_body(insured_name),
                        attachment_bytes=pdf,
                        attachment_filename=filename,
                        holder_name=holder_name,
                        policy_id=policy_id,
                        actor_user_id=actor_user_id,
                        allow_blank_recipient=True,
                    )
                    st.session_state[operation_key] = op.operation_uuid
                    st.session_state.pop(f"gmail_ignore_operation_uuid_{key_suffix}", None)
                    process_and_record(op)
                    st.rerun()

            history = operation_service.list_operations(
                policy_id=policy_id, actor_user_id=actor_user_id, limit=10
            )
            if history:
                with st.expander("Gmail draft history"):
                    st.dataframe(
                        [
                            {
                                "Created": op.created_at,
                                "Holder": op.holder_name or "",
                                "Status": op.status,
                                "Attempts": op.attempt_count,
                                "Draft": op.provider_url or "",
                            }
                            for op in history
                        ],
                        hide_index=True,
                        width="stretch",
                    )
        finally:
            operation_session.close()
    else:
        st.button("Create Gmail draft", key=f"email_coi_missing_auth_{key_suffix}", disabled=True)


@st.fragment
def _render_generated_coi_actions_fragment(
    *,
    ctx: CreateCOPageContext,
    policy_id: int,
    pdf: bytes,
    filename: str,
    insured_name: str,
    holder_name: str,
    recipient_email: str,
    key_suffix: str,
) -> None:
    """Keep Gmail and download interactions from rerunning the full COI page."""
    import views.create_coi as coi_page

    coi_page._render_generated_coi_actions(
        ctx=ctx,
        policy_id=policy_id,
        pdf=pdf,
        filename=filename,
        insured_name=insured_name,
        holder_name=holder_name,
        recipient_email=recipient_email,
        key_suffix=key_suffix,
        use_fragment_delivery=True,
    )


def _render_validation_summary(errors: list[str], warnings: list[str]) -> None:
    if errors:
        st.error("Cannot generate COI until required issues are fixed:\n" + "\n".join(f"- {e}" for e in errors))
    if warnings:
        st.warning("Review before generating:\n" + "\n".join(f"- {w}" for w in warnings))


def _generate_coi_preview_pdf(
    *,
    p_data: dict,
    h_data: dict,
    desc_font_size: int,
    insured_name: str,
    holder_name: str,
    coi_workflow: COIWorkflowService,
    delivery: COIDeliveryService | None = None,
    policy_id: int | None = None,
    coi_type: str | None = None,
    selected_vehicle_count: int = 0,
) -> tuple[bytes | None, str | None, str | None]:
    pdf: bytes | None = None
    filename: str | None = None
    generation_error: str | None = None
    signature = _single_coi_input_signature(p_data, h_data, desc_font_size)
    run_id = new_correlation_id("coi")
    started_at = time.perf_counter()
    try:
        pdf = _get_or_generate_single_coi_pdf(
            p_data,
            h_data,
            desc_font_size,
            coi_workflow=coi_workflow,
            delivery=delivery,
            policy_id=policy_id,
            coi_type=coi_type,
            selected_vehicle_count=selected_vehicle_count,
        )
        if pdf:
            filename = _safe_coi_pdf_filename(insured_name, holder_name)
        else:
            generation_error = "COI generator returned no PDF."
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        generation_error = f"Generation failed: {exc}"
        _record_single_coi_telemetry_once(
            delivery,
            signature=signature,
            policy_id=policy_id,
            status="failure",
            correlation_id=run_id,
            duration_ms=duration_ms,
            message=str(exc),
            metadata={
                "coi_type": coi_type or p_data.get("coi_type"),
                "selected_vehicle_count": selected_vehicle_count,
            },
        )
    return pdf, filename, generation_error


def _render_single_preview_panel(
    *,
    ctx: CreateCOPageContext,
    policy_id: int,
    insured_name: str,
    recipient_email: str,
    holder_name: str,
    errors: list[str],
    warnings: list[str],
    pdf: bytes | None,
    filename: str | None,
    generation_error: str | None,
    show_deliver_actions: bool = True,
    preview_note: str | None = None,
) -> None:
    st.markdown('<div class="coi-preview-sticky">', unsafe_allow_html=True)
    st.subheader("Preview & deliver" if show_deliver_actions else "Preview")
    if preview_note:
        st.caption(preview_note)
    _render_validation_summary(errors, warnings)

    if errors:
        st.info("Fix holder and coverage issues to preview the COI.")
    elif generation_error:
        st.error(generation_error)
    elif pdf and filename:
        import views.create_coi as coi_page

        st.success("COI ready")
        st.caption(filename)
        coi_page.pdf_viewer(
            input=pdf,
            width="100%",
            height=780,
            zoom_level=None,
            render_text=True,
            resolution_boost=1,
            viewer_align="center",
            show_page_separator=True,
        )
        if show_deliver_actions:
            coi_page._render_generated_coi_actions_fragment(
                ctx=ctx,
                policy_id=policy_id,
                pdf=pdf,
                filename=filename,
                insured_name=insured_name,
                holder_name=holder_name,
                recipient_email=recipient_email,
                key_suffix=f"single_current_{policy_id}",
            )
    elif not show_deliver_actions:
        st.info("Select at least one company to preview the first holder's COI.")
    st.markdown("</div>", unsafe_allow_html=True)
