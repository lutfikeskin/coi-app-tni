"""Bulk COI generation UI for the Create COI page."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import io
import time
import uuid
import zipfile
from collections.abc import Callable

import streamlit as st

from core.application.coi_delivery import COIDeliveryService, COIDraftOperationResult, validate_recipients
from core.application.coi_workflow import (
    COIGeneratedInterest,
    COIWorkflowService,
    build_coi_email_body,
    build_coi_email_subject,
    safe_bulk_zip_filename as workflow_safe_bulk_zip_filename,
    safe_coi_pdf_filename,
    validate_coi_generation,
)
from core.database import get_session
from views.coi.coi_draft_flow import record_coi_download, record_coi_interests
from views.coi.form_state import HolderFormState, InsuredFormState, LIENHOLDER_HOLDER_PLACEHOLDER
from views.coi.gmail_draft_ui import gmail_credentials_for_current_user as _gmail_credentials_for_current_user
from views.coi.page_context import CreateCOPageContext
from views.coi.preview_ui import _generate_coi_preview_pdf, _render_single_preview_panel


def _safe_bulk_zip_filename(insured_name: str) -> str:
    """Build a Windows-safe bulk ZIP filename."""

    return workflow_safe_bulk_zip_filename(insured_name)


def _build_bulk_holder_data(comp_data: dict, holder: HolderFormState) -> dict:
    holder_name = comp_data.get("name", "")
    per_holder_desc = (holder.h_desc or "").replace(
        LIENHOLDER_HOLDER_PLACEHOLDER, holder_name
    )
    return {
        "name": holder_name,
        "address": comp_data.get("address", ""),
        "city": comp_data.get("city", ""),
        "state": comp_data.get("state", ""),
        "zip": comp_data.get("zip", ""),
        "description": per_holder_desc,
    }


def _bulk_batch_state_key(policy_id: int) -> str:
    return f"coi_bulk_batch_{policy_id}"


def _bulk_review_row(
    *,
    holder_name: str,
    recipient: str,
    pdf_status: str,
    draft_status: str,
    issue: str = "",
    operation_uuid: str = "",
) -> dict:
    return {
        "holder": holder_name,
        "recipient": recipient,
        "pdf_status": pdf_status,
        "draft_status": draft_status,
        "issue": issue,
        "operation_uuid": operation_uuid,
        "attempt_count": 0,
        "provider_url": "",
    }


def _merge_bulk_operation_results(
    rows: list[dict], results: list[COIDraftOperationResult]
) -> list[dict]:
    result_by_uuid = {result.operation_uuid: result for result in results}
    merged: list[dict] = []
    for original in rows:
        row = dict(original)
        result = result_by_uuid.get(row.get("operation_uuid", ""))
        if result:
            row.update(
                recipient=result.recipient_display,
                draft_status=result.status.title(),
                issue=result.error_message,
                attempt_count=result.attempt_count,
                provider_url=result.provider_url,
            )
        merged.append(row)
    return merged


def _bulk_review_display_rows(rows: list[dict]) -> list[dict]:
    return [
        {
            "Holder": row.get("holder", ""),
            "Recipient": row.get("recipient", ""),
            "PDF": row.get("pdf_status", ""),
            "Gmail draft": row.get("draft_status", ""),
            "Attempts": row.get("attempt_count", 0),
            "Open draft": row.get("provider_url", ""),
            "Issue": row.get("issue", ""),
        }
        for row in rows
    ]


def _record_bulk_draft_outcome(
    *,
    delivery: COIDeliveryService,
    policy_id: int,
    batch_uuid: str,
    results: list[COIDraftOperationResult],
    duration_ms: int,
) -> None:
    counts = {
        status: sum(result.status == status for result in results)
        for status in ("prepared", "queued", "processing", "succeeded", "failed", "ambiguous")
    }
    completed = counts["succeeded"]
    problems = counts["failed"] + counts["ambiguous"]
    status = "success" if completed and not problems else ("partial_success" if completed else "failure")
    run_id = COIDeliveryService.new_correlation_id("gmail")
    metadata = {
        "batch_id": batch_uuid,
        "prepared_count": counts["prepared"],
        "queued_count": counts["queued"] + counts["processing"],
        "succeeded_count": counts["succeeded"],
        "failed_count": counts["failed"],
        "ambiguous_count": counts["ambiguous"],
    }
    delivery.record_bulk_draft_outcome(
        policy_id=policy_id,
        batch_uuid=batch_uuid,
        results=results,
        duration_ms=duration_ms,
        correlation_id=run_id,
        status=status,
        metadata=metadata,
    )


def _render_bulk_batch_review(
    *,
    ctx: CreateCOPageContext,
    p,
    actor_user_id: int | None,
    credentials: dict | None,
    state_key: str,
    batch_state: dict,
) -> None:
    batch_uuid = batch_state["batch_uuid"]
    operation_uuids = batch_state.get("operation_uuids", [])

    if operation_uuids:
        session = get_session(st.session_state.db_engine)
        try:
            results = ctx.services.draft_operations(session).list_operation_results(
                policy_id=p.id,
                actor_user_id=actor_user_id,
                batch_uuid=batch_uuid,
                limit=max(1, len(operation_uuids)),
            )
            batch_state["rows"] = _merge_bulk_operation_results(batch_state["rows"], results)
        finally:
            session.close()
        st.session_state[state_key] = batch_state

    st.subheader("Review bulk COIs")
    st.caption(
        "The generated documents and saved recipients are frozen for this batch. "
        "Rows with missing or invalid recipients are skipped for Gmail drafts."
    )
    st.dataframe(
        _bulk_review_display_rows(batch_state["rows"]),
        hide_index=True,
        width="stretch",
        column_config={
            "Open draft": st.column_config.LinkColumn("Open draft", display_text="Open")
        },
    )
    if batch_state.get("zip_bytes"):
        st.download_button(
            "Download All (ZIP) and Save to the Policy",
            data=batch_state["zip_bytes"],
            file_name=batch_state["zip_filename"],
            mime="application/zip",
            on_click=record_coi_download,
            args=(
                ctx,
                p.id,
                "bulk_zip",
                tuple(batch_state.get("generated_interests", [])),
            ),
        )

    prepared_count = sum(row.get("draft_status") == "Prepared" for row in batch_state["rows"])
    if not batch_state.get("draft_confirmed") and prepared_count:
        if not credentials:
            st.warning("Sign in with Google again before creating this batch's Gmail drafts.")
        elif st.button(
            f"Confirm and create {prepared_count} Gmail draft(s)",
            type="primary",
            key=f"confirm_bulk_drafts_{p.id}_{batch_uuid}",
        ):
            started_at = time.perf_counter()
            operation_session = get_session(st.session_state.db_engine)
            results: list[COIDraftOperationResult] = []
            try:
                service = ctx.services.draft_operations(operation_session)
                service.queue_prepared_batch(
                    batch_uuid=batch_uuid,
                    policy_id=p.id,
                    actor_user_id=actor_user_id,
                )
                operations = service.list_operations(
                    policy_id=p.id,
                    actor_user_id=actor_user_id,
                    batch_uuid=batch_uuid,
                    limit=max(1, len(operation_uuids)),
                )
                queued_uuids = [operation.operation_uuid for operation in operations if operation.status == "queued"]
                with st.spinner(f"Creating {len(queued_uuids)} Gmail drafts..."):
                    results = service.process_batch(
                        list(reversed(queued_uuids)),
                        credentials_info=credentials,
                        account_email=st.session_state.get("gmail_authorized_email", ""),
                    )
                results = service.list_operation_results(
                    policy_id=p.id,
                    actor_user_id=actor_user_id,
                    batch_uuid=batch_uuid,
                    limit=max(1, len(operation_uuids)),
                )
            except COIDeliveryService.GmailDraftError as exc:
                ctx.services.invalidate_gmail_cache(st.session_state)
                st.error(f"Gmail draft creation was interrupted: {exc}. Use Resume after reconnecting.")
                results = ctx.services.draft_operations(operation_session).list_operation_results(
                    policy_id=p.id,
                    actor_user_id=actor_user_id,
                    batch_uuid=batch_uuid,
                    limit=max(1, len(operation_uuids)),
                )
            finally:
                operation_session.close()

            succeeded_names = {
                str(getattr(row, "holder_name", "") or "").strip().casefold()
                for row in results
                if getattr(row, "status", None) == "succeeded"
                and str(getattr(row, "holder_name", "") or "").strip()
            }
            succeeded_interests = tuple(
                interest
                for interest in batch_state.get("draft_interests", [])
                if str(interest.holder_name).strip().casefold() in succeeded_names
            )
            if succeeded_interests:
                record_coi_interests(
                    ctx, succeeded_interests, delivery_channel="bulk_gmail_draft"
                )

            batch_state["draft_confirmed"] = True
            batch_state["rows"] = _merge_bulk_operation_results(batch_state["rows"], results)
            st.session_state[state_key] = batch_state
            _record_bulk_draft_outcome(
                delivery=ctx.delivery,
                policy_id=p.id,
                batch_uuid=batch_uuid,
                results=results,
                duration_ms=int((time.perf_counter() - started_at) * 1000),
            )
            st.rerun()
    elif not batch_state.get("draft_confirmed") and not operation_uuids:
        generated_without_google = any(
            row.get("draft_status") == "Not prepared" for row in batch_state["rows"]
        )
        if generated_without_google:
            st.info("This batch was generated without Google connected. Discard and regenerate it to prepare Gmail drafts.")
        elif credentials:
            st.info("No valid saved recipients were available, so no Gmail drafts were prepared.")
        else:
            st.info("PDFs are ready. Connect Google and regenerate the batch to prepare Gmail drafts.")

    if batch_state.get("draft_confirmed"):
        st.caption("Draft processing is complete. Any interrupted queued drafts can be resumed above.")
        if st.button("Clear completed batch", key=f"clear_bulk_batch_{p.id}_{batch_uuid}"):
            st.session_state.pop(state_key, None)
            st.rerun()
    elif st.button("Discard and regenerate", key=f"discard_bulk_batch_{p.id}_{batch_uuid}"):
        operation_session = get_session(st.session_state.db_engine)
        try:
            ctx.services.draft_operations(operation_session).discard_prepared_batch(
                batch_uuid=batch_uuid,
                policy_id=p.id,
                actor_user_id=actor_user_id,
            )
        finally:
            operation_session.close()
        st.session_state.pop(state_key, None)
        st.rerun()


def _render_bulk_generation(
    *,
    ctx: CreateCOPageContext,
    p,
    coi_workflow: COIWorkflowService,
    holder: HolderFormState,
    insured: InsuredFormState,
    p_data: dict,
    coi_type: str,
) -> None:
    selected_companies = holder.selected_companies or []
    credentials = _gmail_credentials_for_current_user(ctx.services)
    actor_user_id = (st.session_state.get("current_app_user") or {}).get("id")
    state_key = _bulk_batch_state_key(p.id)

    if credentials:
        resume_session = get_session(st.session_state.db_engine)
        try:
            resume_service = ctx.services.draft_operations(resume_session)
            resume_service.recover_stale_processing()
            pending = [
                op
                for op in resume_service.list_operations(
                    policy_id=p.id, actor_user_id=actor_user_id, limit=100
                )
                if op.status == "queued" and op.batch_uuid
            ]
            if pending and st.button(
                f"Resume {len(pending)} pending Gmail draft(s)",
                key=f"resume_bulk_drafts_{p.id}",
            ):
                try:
                    with st.spinner("Resuming Gmail drafts..."):
                        resume_service.process_batch(
                            [op.operation_uuid for op in reversed(pending)],
                            credentials_info=credentials,
                            account_email=st.session_state.get("gmail_authorized_email", ""),
                        )
                    st.rerun()
                except COIDeliveryService.GmailDraftError as exc:
                    ctx.services.invalidate_gmail_cache(st.session_state)
                    st.error(str(exc))
        finally:
            resume_session.close()

    active_batch = st.session_state.get(state_key)
    if active_batch:
        _render_bulk_batch_review(
            ctx=ctx,
            p=p,
            actor_user_id=actor_user_id,
            credentials=credentials,
            state_key=state_key,
            batch_state=active_batch,
        )
        return

    st.divider()
    generate_clicked = st.button("Generate Bulk COIs", type="primary")
    if generate_clicked:
        if not selected_companies:
            st.error("Please select at least one company.")
            return

        run_id = COIDeliveryService.new_correlation_id("coi")
        started_at = time.perf_counter()
        zip_buffer = io.BytesIO()
        generated_count = 0
        failed_count = 0
        operation_uuids: list[str] = []
        generated_interests: list[COIGeneratedInterest] = []
        draft_interests: list[COIGeneratedInterest] = []
        review_rows: list[dict] = []
        failed_rows = []
        batch_uuid = str(uuid.uuid4())
        operation_session = get_session(st.session_state.db_engine) if credentials else None
        operation_service = ctx.services.draft_operations(operation_session) if operation_session else None

        try:
            with zipfile.ZipFile(zip_buffer, "w") as zf:
                for comp_name in selected_companies:
                    comp_data = st.session_state.coi_companies.get(comp_name, {})
                    h_data = _build_bulk_holder_data(comp_data, holder)
                    prepared_pdf = coi_workflow.prepare_bulk_pdf(
                        policy_data=p_data,
                        holder_data=h_data,
                        insured_name=insured.i_name,
                        holder_name=comp_data.get("name", ""),
                        recipient_email=comp_data.get("email", ""),
                        coi_type=coi_type,
                        selected_vehicles=holder.selected_vehicle_objs,
                        desc_font_size=holder.h_desc_font_size,
                    )
                    if prepared_pdf.errors:
                        failed_count += 1
                        failed_rows.append(
                            {"holder": comp_name, "error": "; ".join(prepared_pdf.errors)}
                        )
                        review_rows.append(
                            _bulk_review_row(
                                holder_name=comp_name,
                                recipient=comp_data.get("email", ""),
                                pdf_status="Failed",
                                draft_status="Skipped",
                                issue="; ".join(prepared_pdf.errors),
                            )
                        )
                        continue
                    if prepared_pdf.warnings:
                        failed_rows.append(
                            {"holder": comp_name, "warning": "; ".join(prepared_pdf.warnings)}
                        )
                    try:
                        pdf = prepared_pdf.pdf
                        if not pdf:
                            raise ValueError("Generator returned no PDF.")
                        generated_count += 1
                        generated_interest = COIGeneratedInterest(
                            policy_id=p.id,
                            holder_name=h_data.get("name", ""),
                            address=h_data.get("address", ""),
                            city=h_data.get("city", ""),
                            state=h_data.get("state", ""),
                            zip_code=h_data.get("zip", ""),
                            interest_type=coi_type,
                        )
                        generated_interests.append(generated_interest)
                        filename = prepared_pdf.filename or safe_coi_pdf_filename(
                            insured.i_name,
                            comp_data.get("name", ""),
                        )
                        zf.writestr(filename, pdf)
                        review_row = _bulk_review_row(
                            holder_name=h_data.get("name", ""),
                            recipient=comp_data.get("email", ""),
                            pdf_status="Generated",
                            draft_status="Not prepared" if not credentials else "Skipped",
                        )
                        if operation_service:
                            recipient_result = validate_recipients(comp_data.get("email", ""))
                            if recipient_result.invalid_tokens or recipient_result.is_blank:
                                reason = (
                                    "Invalid recipient: " + ", ".join(recipient_result.invalid_tokens)
                                    if recipient_result.invalid_tokens
                                    else "No saved recipient; use single mode for an explicit blank draft."
                                )
                                failed_rows.append({"holder": comp_name, "warning": reason})
                                review_row["issue"] = reason
                            else:
                                try:
                                    operation = operation_service.prepare(
                                        sender_email=st.session_state.get(
                                            "current_app_user_email", ""
                                        ),
                                        recipient_text=comp_data.get("email", ""),
                                        subject=build_coi_email_subject(insured.i_name),
                                        body_text=build_coi_email_body(insured.i_name),
                                        attachment_bytes=pdf,
                                        attachment_filename=filename,
                                        holder_name=h_data.get("name", ""),
                                        policy_id=p.id,
                                        actor_user_id=actor_user_id,
                                        batch_uuid=batch_uuid,
                                    )
                                    operation_uuids.append(operation.operation_uuid)
                                    draft_interests.append(generated_interest)
                                    review_row.update(
                                        recipient=recipient_result.normalized,
                                        draft_status="Prepared",
                                        operation_uuid=operation.operation_uuid,
                                    )
                                except Exception as exc:
                                    reason = f"Draft preparation failed: {exc}"
                                    failed_rows.append({"holder": comp_name, "warning": reason})
                                    review_row["issue"] = reason
                        elif not credentials:
                            review_row["issue"] = "Google is not connected; PDF generated without a draft."
                        review_rows.append(review_row)
                    except Exception as exc:
                        failed_count += 1
                        failed_rows.append({"holder": comp_name, "error": str(exc)})
                        review_rows.append(
                            _bulk_review_row(
                                holder_name=comp_name,
                                recipient=comp_data.get("email", ""),
                                pdf_status="Failed",
                                draft_status="Skipped",
                                issue=str(exc),
                            )
                        )
        finally:
            if operation_session:
                operation_session.close()

        duration_ms = int((time.perf_counter() - started_at) * 1000)
        zip_bytes = zip_buffer.getvalue()
        status = "success" if failed_count == 0 else ("partial_success" if generated_count else "failure")
        batch_state = {
            "batch_uuid": batch_uuid,
            "policy_id": p.id,
            "zip_bytes": zip_bytes if generated_count else b"",
            "zip_filename": _safe_bulk_zip_filename(insured.i_name),
            "rows": review_rows,
            "operation_uuids": operation_uuids,
            "generated_interests": generated_interests,
            "draft_interests": draft_interests,
            "draft_confirmed": False,
        }
        st.session_state[state_key] = batch_state
        if generated_count:
            st.success(f"Generated {generated_count} COIs" + (f"; {failed_count} failed." if failed_count else "."))
        else:
            st.error("No COIs were generated; ZIP download suppressed.")
        if failed_rows:
            st.warning("Bulk generation issues:")
            st.dataframe(failed_rows, hide_index=True, width="stretch")
        ctx.delivery.record_telemetry(
            "coi_generated_bulk",
            category="coi",
            status=status,
            correlation_id=run_id,
            object_type="policy",
            object_id=p.id,
            duration_ms=duration_ms,
            count_value=generated_count,
            metadata={
                "coi_type": coi_type,
                "requested_count": len(selected_companies),
                "generated_count": generated_count,
                "failed_count": failed_count,
                "output_bytes": len(zip_bytes) if generated_count else 0,
                "selected_vehicle_count": len(holder.selected_vehicle_objs),
                "batch_id": batch_uuid,
                "draft_count": len(operation_uuids),
            },
        )
        ctx.delivery.record_bulk_generation_outcome(
            policy_id=p.id,
            correlation_id=run_id,
            status=status,
            duration_ms=duration_ms,
            metadata={
                "coi_type": coi_type,
                "requested_count": len(selected_companies),
                "generated_count": generated_count,
                "failed_count": failed_count,
                "output_bytes": len(zip_bytes) if generated_count else 0,
                "selected_vehicle_count": len(holder.selected_vehicle_objs),
            },
        )
        _render_bulk_batch_review(
            ctx=ctx,
            p=p,
            actor_user_id=actor_user_id,
            credentials=credentials,
            state_key=state_key,
            batch_state=batch_state,
        )


def render_bulk_compose_column(
    *,
    ctx: CreateCOPageContext,
    p,
    coi_workflow: COIWorkflowService,
    build_form_and_payload: Callable[[], tuple[HolderFormState, InsuredFormState, dict]],
) -> None:
    """Render the bulk-mode form column and live preview column."""
    form_col, preview_col = st.columns(2, gap="large")
    with form_col:
        holder, insured, p_data = build_form_and_payload()
        _render_bulk_generation(
            ctx=ctx,
            p=p,
            coi_workflow=coi_workflow,
            holder=holder,
            insured=insured,
            p_data=p_data,
            coi_type=holder.coi_type,
        )

    selected_companies = holder.selected_companies or []
    preview_errors: list[str] = []
    preview_warnings: list[str] = []
    preview_pdf: bytes | None = None
    preview_filename: str | None = None
    preview_generation_error: str | None = None
    preview_holder_name = ""
    preview_note: str | None = None

    if selected_companies:
        first_company = selected_companies[0]
        comp_data = st.session_state.coi_companies.get(first_company, {})
        preview_holder_name = comp_data.get("name", first_company)
        preview_note = (
            f"Showing the first selected holder ({preview_holder_name}). "
            f"{len(selected_companies)} total selected."
        )
        h_data = _build_bulk_holder_data(comp_data, holder)
        preview_errors, preview_warnings = validate_coi_generation(
            p_data,
            h_data,
            holder.coi_type,
            holder.selected_vehicle_objs,
        )
        if not preview_errors:
            preview_pdf, preview_filename, preview_generation_error = _generate_coi_preview_pdf(
                p_data=p_data,
                h_data=h_data,
                desc_font_size=holder.h_desc_font_size,
                insured_name=insured.i_name,
                holder_name=preview_holder_name,
                coi_workflow=coi_workflow,
                delivery=ctx.delivery,
                policy_id=p.id,
                coi_type=holder.coi_type,
                selected_vehicle_count=len(holder.selected_vehicle_objs),
            )

    with preview_col:
        _render_single_preview_panel(
            ctx=ctx,
            policy_id=p.id,
            insured_name=insured.i_name,
            recipient_email="",
            holder_name=preview_holder_name,
            errors=preview_errors,
            warnings=preview_warnings,
            pdf=preview_pdf,
            filename=preview_filename,
            generation_error=preview_generation_error,
            show_deliver_actions=False,
            preview_note=preview_note,
        )
