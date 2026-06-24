import hashlib
import os
import pickle
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer
import io
import zipfile
from core.services import PolicyService, COIService
from core.telemetry import TelemetryService, log_event, new_correlation_id
from core.audit import AuditService, current_audit_actor
from core.database import get_session
from core.coi_draft_operations import (
    COIDraftOperationResult,
    COIDraftOperationService,
    validate_recipients,
)
from core.gmail_service import (
    GMAIL_CONNECT_SCOPES,
    GMAIL_OAUTH_PURPOSE,
    GmailDraftError,
    build_authorization_url,
    create_oauth_state,
    invalidate_gmail_service_cache,
)
from core.gmail_credentials import (
    GmailAuthorizationRequired,
    GmailCredentialError,
    GmailCredentialService,
)
from modules.coi import COIGenerator, append_coi_holder, load_coi_holders
from modules.coi.holders import COIHolderError
from utils.naic_utils import get_naic_for_carrier
from utils.vehicle_utils import get_vehicle_model_for_display
from core.constants import POLICY_SEARCH_PAGE_LIMIT


def _reset_coi_holder_session():
    for k in (
        "h_name",
        "h_addr",
        "h_city",
        "h_state",
        "h_zip",
        "h_email",
        "selected_coi_company",
    ):
        if k in st.session_state:
            del st.session_state[k]


GL_LIMITS_OPTION_1M = "$1,000,000"
GL_LIMITS_OPTION_2M = "$2,000,000"
GL_LIMITS_OPTIONS = (GL_LIMITS_OPTION_1M, GL_LIMITS_OPTION_2M, "Custom")
GL_PRESET_AGGREGATE = {
    GL_LIMITS_OPTION_1M: "$1,000,000",
    GL_LIMITS_OPTION_2M: "$2,000,000",
}
GL_OCCURRENCE_PRESET = "$1,000,000"
GL_LIMITS_DEFAULT = GL_LIMITS_OPTION_2M
GL_FIRE_DEFAULT = "$100,000"
GL_MED_DEFAULT = "$5,000"
GL_CUSTOM_FIELD_SPECS = (
    ("occ", "gl_occurrence_limit", "Each Occurrence", GL_OCCURRENCE_PRESET),
    ("fire", "gl_fire_damage_limit", "Damage to Rented Premises", GL_FIRE_DEFAULT),
    ("med", "gl_med_exp_limit", "Med Exp", GL_MED_DEFAULT),
    ("personal", "gl_personal_adv_limit", "Personal & Adv Injury", GL_OCCURRENCE_PRESET),
    ("agg", "gl_general_aggregate", "General Aggregate", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
    ("products", "gl_products_aggregate", "Products – Comp/OP Agg", GL_PRESET_AGGREGATE[GL_LIMITS_OPTION_2M]),
)
COI_TYPE_OPTIONS = ("Additional Insured", "Certificate Holder", "Lienholder")
LIENHOLDER_HOLDER_PLACEHOLDER = "[Certificate Holder Name]"
GMAIL_COMPOSE_URL_WARNING = (
    "Gmail opens without the PDF attached — download the COI first, then attach it manually before sending."
)
GMAIL_API_DRAFT_CAPTION = (
    "Create Gmail draft prepares a draft with the PDF attached. "
    "Then click Open Gmail draft to review and send."
)


def _build_coi_email_subject(insured_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "Insured"
    return f"COI for {safe_insured} - Truckers National Insurance 🚚📋"


def _build_coi_email_body(insured_name: str) -> str:
    safe_insured = (insured_name or "").strip() or "the insured"
    return (
        f"Good day,\n\nPlease see the COI for {safe_insured}.\n\nBest Regards,"
    )


def _normalize_email_recipients(recipient_email: str | None = None) -> str:
    """Return validated, deduplicated Gmail recipients or an empty string."""
    result = validate_recipients(recipient_email)
    return result.normalized if not result.invalid_tokens else ""


def _build_gmail_compose_url(
    insured_name: str,
    recipient_email: str | None = None,
) -> str:
    """Build a Gmail compose URL with COI subject/body and optional recipient."""
    params = {
        "view": "cm",
        "fs": "1",
        "to": _normalize_email_recipients(recipient_email),
        "su": _build_coi_email_subject(insured_name),
        "body": _build_coi_email_body(insured_name),
    }
    return "https://mail.google.com/mail/?" + urlencode(params)


def _render_gmail_compose_link(label: str, url: str) -> None:
    """Render Gmail compose action using Streamlit button styling."""
    st.link_button(label, url)


def _gmail_credentials_for_current_user() -> dict | None:
    current_email = st.session_state.get("current_app_user_email")
    if not current_email:
        return None
    if st.session_state.get("gmail_authorized_email") != current_email:
        st.session_state.pop("gmail_credentials", None)
    credentials = st.session_state.get("gmail_credentials")
    if isinstance(credentials, dict) and credentials.get("token"):
        return credentials
    current_user = st.session_state.get("current_app_user") or {}
    oauth_config, encryption_key = _gmail_runtime_config()
    if not current_user.get("id") or oauth_config is None or not encryption_key:
        return None
    session = get_session(st.session_state.db_engine)
    try:
        service = GmailCredentialService(
            session,
            encryption_key=encryption_key,
            oauth_config=oauth_config,
        )
        credentials = service.get_credentials(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        status = service.get_status(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        st.session_state["gmail_credentials"] = credentials
        st.session_state["gmail_authorized_email"] = status.authorized_email
        st.session_state.pop("gmail_connection_error", None)
        return credentials
    except GmailAuthorizationRequired as exc:
        st.session_state["gmail_connection_error"] = str(exc)
        return None
    except GmailCredentialError as exc:
        st.session_state["gmail_connection_error"] = str(exc)
        return None
    finally:
        session.close()


def _secret_value(name: str) -> str:
    try:
        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def _gmail_runtime_config():
    return (
        st.session_state.get("_gmail_oauth_config"),
        _secret_value("GMAIL_TOKEN_ENCRYPTION_KEY")
        or os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY", "").strip(),
    )


def _gmail_connect_url(*, force_consent: bool = True) -> str | None:
    current_user = st.session_state.get("current_app_user") or {}
    oauth_config, _ = _gmail_runtime_config()
    if oauth_config is None or not current_user.get("id"):
        return None
    cache_key = f"gmail_connect_url_{current_user['id']}"
    cached = st.session_state.get(cache_key)
    if cached:
        return str(cached)
    session = get_session(st.session_state.db_engine)
    try:
        url, state, code_verifier = build_authorization_url(
            config=oauth_config,
            state=f"gmail_{os.urandom(16).hex()}",
            scopes=GMAIL_CONNECT_SCOPES,
            force_consent=force_consent,
        )
        create_oauth_state(
            session,
            state=state,
            email=str(current_user.get("email") or ""),
            purpose=GMAIL_OAUTH_PURPOSE,
            redirect_after="Create COI",
            code_verifier=code_verifier,
            ttl_minutes=15,
        )
        st.session_state[cache_key] = url
        return url
    finally:
        session.close()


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


def _disconnect_gmail_account(*, service: GmailCredentialService, session, user_id: int) -> None:
    revoked = service.disconnect(user_id)
    AuditService(session).record(
        "gmail.disconnect",
        category="authentication",
        outcome="success" if revoked else "partial_success",
        actor=current_audit_actor(st.session_state),
        object_type="app_user",
        object_id=user_id,
        metadata={"provider": "google"},
    )
    st.session_state.pop("gmail_credentials", None)
    st.session_state.pop("gmail_authorized_email", None)
    st.session_state.pop(f"gmail_connect_url_{user_id}", None)
    invalidate_gmail_service_cache(st.session_state)
    st.rerun()


def _render_gmail_connect_prompt() -> None:
    """Show connect/reconnect UI on Create COI when Gmail is not ready."""
    current_user = st.session_state.get("current_app_user") or {}
    oauth_config, encryption_key = _gmail_runtime_config()
    if not current_user.get("id") or oauth_config is None:
        return
    if not encryption_key:
        st.warning("Gmail drafts are unavailable until GMAIL_TOKEN_ENCRYPTION_KEY is configured.")
        return
    session = get_session(st.session_state.db_engine)
    try:
        service = GmailCredentialService(
            session,
            encryption_key=encryption_key,
            oauth_config=oauth_config,
        )
        status = service.get_status(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        connection_error = st.session_state.pop("gmail_connection_error", None)
        if status.connected and not connection_error:
            return
        if status.connected and connection_error:
            st.error(connection_error)
            if st.button("Retry Gmail access", key="retry_gmail_access"):
                st.session_state.pop("gmail_credentials", None)
                invalidate_gmail_service_cache(st.session_state)
                st.rerun()
            return
        if status.invalid_reason:
            st.warning("Gmail authorization needs to be renewed.")
        url = _gmail_connect_url(force_consent=True)
        if url:
            st.link_button(
                "Reconnect Gmail" if status.invalid_reason else "Connect Gmail",
                url,
                type="primary",
            )
        if connection_error:
            st.error(connection_error)
    finally:
        session.close()


def render_gmail_sidebar_section() -> None:
    """Sidebar Gmail account controls when compose access is connected."""
    current_user = st.session_state.get("current_app_user") or {}
    oauth_config, encryption_key = _gmail_runtime_config()
    if not current_user.get("id") or oauth_config is None or not encryption_key:
        return
    session = get_session(st.session_state.db_engine)
    try:
        service = GmailCredentialService(
            session,
            encryption_key=encryption_key,
            oauth_config=oauth_config,
        )
        status = service.get_status(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        if not status.connected:
            return
        with st.expander("Gmail account", expanded=False):
            st.caption(status.authorized_email or "Connected")
            if st.button("Disconnect Gmail", key="sidebar_disconnect_gmail"):
                _disconnect_gmail_account(
                    service=service,
                    session=session,
                    user_id=int(current_user["id"]),
                )
    finally:
        session.close()


def _single_coi_input_signature(
    policy_data: dict,
    holder_data: dict,
    desc_font_size: int,
) -> str:
    return hashlib.sha256(
        pickle.dumps((policy_data, holder_data, desc_font_size), protocol=5)
    ).hexdigest()


def _record_single_coi_telemetry_once(
    telemetry: TelemetryService | None,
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
    if telemetry is None:
        return
    dedupe_key = f"coi_single_telemetry_{signature}"
    if st.session_state.get(dedupe_key):
        return
    st.session_state[dedupe_key] = True
    telemetry.record_event(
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


def _get_or_generate_single_coi_pdf(
    policy_data: dict,
    holder_data: dict,
    desc_font_size: int,
    *,
    telemetry: TelemetryService | None = None,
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

    run_id = new_correlation_id("coi")
    started_at = time.perf_counter()
    pdf = COIGenerator().generate_coi(
        policy_data,
        holder_data,
        desc_font_size=desc_font_size,
    )
    duration_ms = int((time.perf_counter() - started_at) * 1000)
    telemetry_metadata = {
        "coi_type": coi_type or policy_data.get("coi_type"),
        "selected_vehicle_count": selected_vehicle_count,
    }
    if pdf:
        st.session_state[cache_key] = {"signature": signature, "pdf": pdf}
        telemetry_metadata["output_bytes"] = len(pdf)
        _record_single_coi_telemetry_once(
            telemetry,
            signature=signature,
            policy_id=policy_id,
            status="success",
            correlation_id=run_id,
            duration_ms=duration_ms,
            metadata=telemetry_metadata,
        )
    else:
        _record_single_coi_telemetry_once(
            telemetry,
            signature=signature,
            policy_id=policy_id,
            status="failure",
            correlation_id=run_id,
            duration_ms=duration_ms,
            message="COI generator returned no PDF.",
            metadata=telemetry_metadata,
        )
    return pdf


def _record_gmail_draft_event(
    telemetry: TelemetryService | None,
    event_name: str,
    **event_data,
) -> None:
    """Record Gmail telemetry without holding the page's DB session in a fragment."""
    if telemetry is not None:
        telemetry.record_event(event_name, **event_data)
    else:
        event_session = get_session(st.session_state.db_engine)
        try:
            TelemetryService(event_session).record_event(event_name, **event_data)
        finally:
            event_session.close()

    state_get = getattr(st.session_state, "get", None)
    audit_engine = (
        state_get("db_engine") if callable(state_get) else getattr(st.session_state, "db_engine", None)
    )
    if audit_engine is None:
        return
    status = event_data.get("status")
    audit_action = {
        "failure": "gmail.draft_failed",
        "ambiguous": "gmail.draft_ambiguous",
    }.get(status, "gmail.draft_created")
    audit_session = get_session(audit_engine)
    try:
        AuditService(audit_session).record(
            audit_action,
            category="gmail",
            outcome=event_data.get("status") or "unknown",
            actor=current_audit_actor(st.session_state),
            correlation_id=event_data.get("correlation_id"),
            object_type=event_data.get("object_type"),
            object_id=event_data.get("object_id"),
            metadata={
                "source": "gmail_api",
                "operation_id": (event_data.get("metadata") or {}).get("operation_id"),
                "attempt_count": (event_data.get("metadata") or {}).get("attempt_count"),
            },
        )
    finally:
        audit_session.close()


def _record_coi_audit(
    action: str,
    outcome: str,
    *,
    policy_id: int,
    correlation_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    audit_session = get_session(st.session_state.db_engine)
    try:
        AuditService(audit_session).record(
            action,
            category="coi",
            outcome=outcome,
            actor=current_audit_actor(st.session_state),
            correlation_id=correlation_id,
            object_type="policy",
            object_id=policy_id,
            metadata=metadata,
        )
    finally:
        audit_session.close()


def _record_coi_download(policy_id: int, source: str) -> None:
    _record_coi_audit(
        "coi.downloaded",
        "success",
        policy_id=policy_id,
        metadata={"source": source},
    )


def _render_generated_coi_actions(
    *,
    telemetry: TelemetryService | None,
    policy_id: int,
    pdf: bytes,
    filename: str,
    insured_name: str,
    holder_name: str,
    recipient_email: str,
    key_suffix: str,
) -> None:
    st.download_button(
        "Download COI",
        data=pdf,
        file_name=filename,
        mime="application/pdf",
        key=f"download_coi_{key_suffix}",
        on_click=_record_coi_download,
        args=(policy_id, "single_pdf"),
    )

    credentials = _gmail_credentials_for_current_user()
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
            operation_service = COIDraftOperationService(operation_session)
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
                    telemetry,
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
    policy_id: int,
    pdf: bytes,
    filename: str,
    insured_name: str,
    holder_name: str,
    recipient_email: str,
    key_suffix: str,
) -> None:
    """Keep Gmail and download interactions from rerunning the full COI page."""
    _render_generated_coi_actions(
        telemetry=None,
        policy_id=policy_id,
        pdf=pdf,
        filename=filename,
        insured_name=insured_name,
        holder_name=holder_name,
        recipient_email=recipient_email,
        key_suffix=key_suffix,
    )


def _format_vehicle_option(v) -> str:
    """Render a vehicle for the Lienholder multiselect: 'Year Make Model - VIN'."""
    parts = [str(v.year or "").strip(), (v.make or "").strip(), (v.model or "").strip()]
    head = " ".join(p for p in parts if p) or "Vehicle"
    return f"{head} - {v.vin or 'no VIN'}"


def _format_vehicle_for_description(v) -> str:
    """Render a vehicle inside the Loss Payee clause: 'Year Make Model (VIN: ...)'."""
    parts = [
        str(v.year or "").strip(),
        (v.make or "").strip(),
        get_vehicle_model_for_display(v),
    ]
    head = " ".join(p for p in parts if p) or "Vehicle"
    return f"{head} (VIN: {v.vin or 'N/A'})"


def _build_default_desc(coi_service, p, coi_type, selected_vehicle_objs, holder_name):
    """Build the default Operations Description for a given COI type.

    Reuses COIService.prepare_coi_data for the policy-derived lines (vehicles, drivers,
    compliance) and only varies the trailing clause based on coi_type.
    """
    _, desc_lines = coi_service.prepare_coi_data(p)

    # Lienholder: vehicles are named inline in the Loss Payee clause, so drop the
    # redundant "Vehicle List: ..." line produced by prepare_coi_data.
    if coi_type == "Lienholder":
        desc_lines = [ln for ln in desc_lines if not ln.startswith("Vehicle List:")]

    desc_lines.append("Radius of Operation: Unlimited")

    if coi_type == "Additional Insured":
        desc_lines.append("Certificate Holder is also listed as an additional insured")
    elif coi_type == "Lienholder":
        veh_str = " ".join(_format_vehicle_for_description(v) for v in (selected_vehicle_objs or []))
        if not veh_str:
            veh_str = "[Selected Vehicles]"

        from core.policy_limits import format_policy_limits, resolve_policy_limits

        limits = format_policy_limits(resolve_policy_limits(p))
        comp = limits.get("comp_deductible") or "—"
        coll = limits.get("coll_deductible") or "—"
        holder_token = (holder_name or "").strip() or LIENHOLDER_HOLDER_PLACEHOLDER
        desc_lines.append(
            f"{holder_token} is also listed as a Loss Payee for {veh_str} "
            f"with Comp Ded: {comp} / Coll Ded: {coll}"
        )
    # "Certificate Holder" → no extra clause appended.

    return "\n".join(desc_lines)


def _safe_coi_pdf_filename(insured_name: str, holder_name: str) -> str:
    """Build a Windows-safe COI PDF filename."""
    safe_insured = (insured_name or "").strip() or "Unknown Insured"
    safe_holder = (holder_name or "").strip() or "Unknown Holder"

    filename = f"COI - {safe_insured} - {safe_holder}.pdf"
    # Replace Windows-invalid filename characters, then collapse extra whitespace.
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    filename = re.sub(r"\s+", " ", filename).strip()
    return filename


def _safe_bulk_zip_filename(insured_name: str) -> str:
    """Build a Windows-safe bulk ZIP filename."""
    safe_insured = (insured_name or "").strip() or "Unknown Insured"
    filename = f"COIs - {safe_insured} - Bulk.zip"
    filename = re.sub(r'[\\/:*?"<>|]+', " ", filename)
    filename = re.sub(r"\s+", " ", filename).strip()
    return filename


def _default_gl_limits_choice(policy) -> str:
    """Pick default Limits preset from resolved coverage limits."""
    from core.policy_limits import format_policy_limits, resolve_policy_limits

    limits = format_policy_limits(resolve_policy_limits(policy))
    parts = [
        limits.get("general_liability_limit") or "",
        limits.get("liability_limit") or "",
    ]
    blob = " ".join(parts).lower()
    compact = re.sub(r"[\s,$]", "", blob)
    if "2000000" in compact or re.search(r"\b2m\b", blob):
        return GL_LIMITS_OPTION_2M
    if "1000000" in compact or re.search(r"\b1m\b", blob):
        return GL_LIMITS_OPTION_1M
    return GL_LIMITS_DEFAULT


def _resolve_gl_limits(choice: str, custom_values: dict | None = None) -> dict:
    """Map Limits preset or Custom widget values to generator payload keys."""
    if choice == "Custom":
        resolved = {"gl_limits_preset": "Custom"}
        for _key, payload_key, _label, _default in GL_CUSTOM_FIELD_SPECS:
            resolved[payload_key] = (custom_values or {}).get(payload_key, "")
        return resolved
    agg = GL_PRESET_AGGREGATE[choice]
    return {
        "gl_limits_preset": choice,
        "gl_occurrence_limit": GL_OCCURRENCE_PRESET,
        "gl_fire_damage_limit": GL_FIRE_DEFAULT,
        "gl_med_exp_limit": GL_MED_DEFAULT,
        "gl_personal_adv_limit": GL_OCCURRENCE_PRESET,
        "gl_general_aggregate": agg,
        "gl_products_aggregate": agg,
    }


def _gl_custom_default(base_p_data: dict, payload_key: str, fallback: str) -> str:
    return _money_display(base_p_data.get(payload_key), default=fallback) or fallback


def _clean_coi_text(value) -> str:
    text = str(value or "").replace("\u200b", "").strip()
    if text.lower() in {"", "null", "none", "n/a", "nan", "-"}:
        return ""
    return text


def _has_meaningful_limit(value) -> bool:
    text = _clean_coi_text(value)
    return bool(text and re.search(r"\d", text))


def _money_display(value, default: str = "") -> str:
    from core.display_format import format_limit_for_pdf

    text = _clean_coi_text(value) or default
    if not text:
        return ""
    formatted = format_limit_for_pdf(text)
    return formatted or text


def _coverage_default(flag_value, *evidence_values) -> bool:
    if flag_value is not None:
        return bool(flag_value)
    return any(_has_meaningful_limit(v) for v in evidence_values)


def _validate_coi_generation(p_data: dict, h_data: dict, coi_type: str, selected_vehicle_objs) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    required = {
        "Holder Name": h_data.get("name"),
        "Insured Name": p_data.get("insured_name"),
        "Insurer Legal Name": p_data.get("carrier_name"),
        "Policy Number": p_data.get("policy_number"),
        "Effective Date": p_data.get("effective_date"),
        "Expiration Date": p_data.get("expiration_date"),
    }
    for label, value in required.items():
        if not _clean_coi_text(value):
            errors.append(f"{label} is required.")

    if p_data.get("has_general_liability"):
        if p_data.get("gl_limits_preset") == "Custom":
            for _key, payload_key, label, _default in GL_CUSTOM_FIELD_SPECS:
                if not _has_meaningful_limit(p_data.get(payload_key)):
                    errors.append(f"General Liability Custom: {label} is required.")
        elif not _has_meaningful_limit(p_data.get("gl_general_aggregate")):
            errors.append("General Liability is selected but limits are missing.")
    if p_data.get("has_auto_liability") and not _has_meaningful_limit(p_data.get("liability_limit")):
        errors.append("Automobile Liability is selected but auto combined-single limit is missing.")
    if p_data.get("has_cargo") and not _has_meaningful_limit(p_data.get("cargo_limit")):
        errors.append("Motor Truck Cargo is selected but cargo limit is missing.")
    if coi_type == "Lienholder":
        if not selected_vehicle_objs:
            errors.append("Lienholder COIs require at least one selected vehicle.")
        if not _has_meaningful_limit(p_data.get("comp_deductible")):
            warnings.append("Comp deductible is missing; the PDF will show a blank/placeholder value.")
        if not _has_meaningful_limit(p_data.get("coll_deductible")):
            warnings.append("Collision deductible is missing; the PDF will show a blank/placeholder value.")

    for label, value in {
        "NAIC number": p_data.get("naic_number"),
        "Insured address": p_data.get("insured_address"),
    }.items():
        if not _clean_coi_text(value):
            warnings.append(f"{label} is blank.")

    if not (p_data.get("has_general_liability") or p_data.get("has_auto_liability") or p_data.get("has_cargo")):
        warnings.append("No coverage sections are selected.")

    return errors, warnings


def _render_validation_summary(errors: list[str], warnings: list[str]) -> None:
    if errors:
        st.error("Cannot generate COI until required issues are fixed:\n" + "\n".join(f"- {e}" for e in errors))
    if warnings:
        st.warning("Review before generating:\n" + "\n".join(f"- {w}" for w in warnings))


@dataclass
class HolderFormState:
    coi_type: str
    selected_vehicle_objs: list[Any]
    h_name: str = ""
    h_addr: str = ""
    h_city: str = ""
    h_state: str = ""
    h_zip: str = ""
    h_email: str = ""
    h_desc: str = ""
    h_desc_font_size: int = 8
    selected_companies: list[str] | None = None


@dataclass
class InsuredFormState:
    i_name: str
    i_addr: str
    i_city: str
    i_state: str
    i_zip: str
    i_naic: str
    i_insurer_name: str


@dataclass
class CoverageFormState:
    ui_has_gl: bool
    gl_limits_choice: str
    gl_custom_values: dict[str, str]
    ui_has_auto: bool
    auto_limit: str
    ui_has_cargo: bool
    cargo_limit: str
    cargo_deductible: str
    comp_deductible: str
    coll_deductible: str


def _apply_holder_to_session(holder: dict) -> None:
    st.session_state["h_name"] = holder.get("name", "")
    st.session_state["h_addr"] = holder.get("address", "")
    st.session_state["h_city"] = holder.get("city", "")
    st.session_state["h_state"] = holder.get("state", "")
    st.session_state["h_zip"] = holder.get("zip", "")
    raw_email = holder.get("email", "")
    parsed_email = validate_recipients(raw_email)
    st.session_state["h_email"] = (
        parsed_email.normalized
        if not parsed_email.invalid_tokens
        else re.sub(r"[\r\n;/]+", ",", str(raw_email or ""))
    )


def _ensure_coi_companies_loaded() -> None:
    if "coi_companies" in st.session_state:
        return
    try:
        st.session_state.coi_companies = load_coi_holders()
    except COIHolderError as exc:
        st.session_state.coi_companies = {}
        st.error(f"Could not load COI holder library: {exc}")
    except Exception as exc:
        st.session_state.coi_companies = {}
        st.error(f"Could not load COI holder library: {exc}")


def _sync_policy_change(p) -> None:
    prev_id = st.session_state.get("coi_last_policy_id")
    if prev_id is not None and prev_id != p.id:
        _reset_coi_holder_session()
        for suffix in (
            "coi_desc_area_",
            "coi_desc_bulk_",
            "coi_type_",
            "coi_lien_vehicles_",
            "coi_desc_state_",
            "coi_desc_state_bulk_",
            "coi_gl_limits_",
            "coi_auto_limit_",
            "coi_cargo_limit_",
            "coi_cargo_ded_",
            "coi_comp_ded_",
            "coi_coll_ded_",
        ):
            old_key = f"{suffix}{prev_id}"
            if old_key in st.session_state:
                del st.session_state[old_key]
        for field_key, _, _, _ in GL_CUSTOM_FIELD_SPECS:
            old_custom = f"coi_gl_custom_{field_key}_{prev_id}"
            if old_custom in st.session_state:
                del st.session_state[old_custom]
        for field_name in _insured_widget_keys(prev_id).values():
            st.session_state.pop(field_name, None)
    st.session_state["coi_last_policy_id"] = p.id


def _insured_widget_keys(policy_id: int) -> dict[str, str]:
    return {
        "name": f"coi_insured_name_{policy_id}",
        "addr": f"coi_insured_addr_{policy_id}",
        "city": f"coi_insured_city_{policy_id}",
        "state": f"coi_insured_state_{policy_id}",
        "zip": f"coi_insured_zip_{policy_id}",
        "naic": f"coi_insured_naic_{policy_id}",
        "insurer": f"coi_insured_insurer_{policy_id}",
    }


def _insured_default_values(p, base_p_data: dict, keys: dict[str, str]) -> dict[str, str]:
    return {
        keys["name"]: p.insured_name or "",
        keys["addr"]: p.insured_address or "",
        keys["city"]: p.insured_city or "",
        keys["state"]: p.insured_state_code or "",
        keys["zip"]: p.insured_zip or "",
        keys["naic"]: p.naic_number or get_naic_for_carrier(p.carrier_name) or "",
        keys["insurer"]: base_p_data.get("carrier_name") or "",
    }


def _ensure_insured_widgets(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in _insured_default_values(p, base_p_data, keys).items():
        if widget_key not in st.session_state:
            st.session_state[widget_key] = default_value


def _apply_insured_defaults(p, base_p_data: dict, keys: dict[str, str]) -> None:
    for widget_key, default_value in _insured_default_values(p, base_p_data, keys).items():
        st.session_state[widget_key] = default_value


def _policy_reset_button(*, key: str, help_text: str = "Reset from policy") -> bool:
    return st.button(
        "",
        key=key,
        help=help_text,
        type="tertiary",
        icon=":material/restore:",
        use_container_width=False,
    )


def _render_section_heading(
    title: str,
    *,
    reset_key: str | None = None,
    use_subheader: bool = True,
) -> bool:
    if not reset_key:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
        return False

    title_col, reset_col = st.columns([1, 0.04], gap="small", vertical_alignment="center")
    with title_col:
        if use_subheader:
            st.subheader(title)
        else:
            st.markdown(f"**{title}**")
    with reset_col:
        return _policy_reset_button(key=reset_key)
    return False


def _read_insured_form_state(keys: dict[str, str]) -> InsuredFormState:
    return InsuredFormState(
        i_name=st.session_state.get(keys["name"], ""),
        i_addr=st.session_state.get(keys["addr"], ""),
        i_city=st.session_state.get(keys["city"], ""),
        i_state=st.session_state.get(keys["state"], ""),
        i_zip=st.session_state.get(keys["zip"], ""),
        i_naic=st.session_state.get(keys["naic"], ""),
        i_insurer_name=st.session_state.get(keys["insurer"], ""),
    )


def _render_insured_fields(keys: dict[str, str]) -> None:
    ic1, ic2 = st.columns(2)
    with ic1:
        st.text_input("Insured Name", key=keys["name"])
        st.text_input("Insured Address", key=keys["addr"])
        st.text_input("Insured City", key=keys["city"])
    with ic2:
        st.text_input("Insured State", key=keys["state"])
        st.text_input("Insured Zip", key=keys["zip"])
        st.text_input("Insurer NAIC #", key=keys["naic"])
        st.text_input(
            "Insurer Legal Name",
            key=keys["insurer"],
            help="Uses underwriter/legal entity when available; carrier brand remains searchable in the database.",
        )


def _render_add_holder_form() -> None:
    with st.form("add_coi_holder", clear_on_submit=True):
        new_name = st.text_input("Holder Name *")
        new_addr = st.text_input("Address")
        nc1, nc2 = st.columns(2)
        with nc1:
            new_city = st.text_input("City")
            new_state = st.text_input("State")
        with nc2:
            new_zip = st.text_input("Zip")
            new_email = st.text_input("Email (optional)")
        save_holder = st.form_submit_button("Save to holder library", type="primary")
    if save_holder:
        try:
            parsed_email = validate_recipients(new_email)
            if parsed_email.invalid_tokens:
                raise ValueError(
                    "Invalid recipient address: " + ", ".join(parsed_email.invalid_tokens)
                )
            saved = append_coi_holder(
                name=new_name,
                address=new_addr,
                city=new_city,
                state=new_state,
                zip_code=new_zip,
                email=parsed_email.normalized,
            )
            st.session_state.coi_companies = load_coi_holders()
            st.session_state["selected_coi_company"] = saved["name"]
            _apply_holder_to_session(saved)
            st.success(f"Saved '{saved['name']}' to holder library.")
            st.rerun()
        except (COIHolderError, ValueError) as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"Could not save holder: {exc}")


def _render_add_holder_popover(*, button_key: str) -> None:
    with st.popover("Add new holder", use_container_width=True, key=button_key):
        _render_add_holder_form()


def _render_desc_font_control(font_key: str) -> int:
    if font_key not in st.session_state or int(st.session_state[font_key]) < 6:
        st.session_state[font_key] = 8
    return st.select_slider(
        "Description font size (pt)",
        options=[6, 7, 8, 9, 10],
        key=font_key,
    )


def _render_operations_description(
    *,
    p,
    coi_service: COIService,
    coi_type: str,
    selected_vehicle_objs: list[Any],
    desc_key: str,
    desc_state_key: str,
    holder_name: str,
    label: str,
    reset_key: str,
) -> str:
    current_desc_state = (
        coi_type,
        tuple(v.id for v in selected_vehicle_objs),
        holder_name or "",
    )
    if (
        desc_key not in st.session_state
        or st.session_state.get(desc_state_key) != current_desc_state
    ):
        st.session_state[desc_key] = _build_default_desc(
            coi_service,
            p,
            coi_type,
            selected_vehicle_objs,
            holder_name,
        )
        st.session_state[desc_state_key] = current_desc_state

    if _render_section_heading(label, reset_key=reset_key, use_subheader=False):
        st.session_state[desc_key] = _build_default_desc(
            coi_service,
            p,
            coi_type,
            selected_vehicle_objs,
            holder_name,
        )
        st.session_state[desc_state_key] = current_desc_state
        st.rerun()

    return st.text_area(
        label,
        height=150,
        key=desc_key,
        label_visibility="collapsed",
    )


def _render_policy_toolbar(
    options: dict[str, Any],
    preferred_key: str | None = None,
) -> tuple[Any, bool] | None:
    keys = list(options.keys())
    selector_key, selected_index = _policy_selector_config(options, preferred_key)
    col_sel, col_mode = st.columns([4, 1], vertical_alignment="bottom")
    with col_sel:
        selected_key = st.selectbox(
            "Select Policy",
            options=keys,
            index=selected_index,
            key=selector_key,
            help="Select from the database-backed search results above.",
        )
    with col_mode:
        mode = st.segmented_control(
            "Mode",
            options=["Single", "Bulk"],
            default="Single",
            key="coi_generation_mode",
            help="Single mode shows a live PDF preview. Bulk generates a ZIP for many holders.",
        )
    if not selected_key:
        return None
    return options[selected_key], mode == "Bulk"


def _policy_selector_config(
    options: dict[str, Any],
    preferred_key: str | None = None,
) -> tuple[str, int]:
    """Give each result set fresh widget state and choose a valid default."""
    keys = list(options.keys())
    if not keys:
        raise ValueError("Policy selector requires at least one option.")

    selected_key = preferred_key if preferred_key in options else keys[0]
    identity = ",".join(str(getattr(policy, "id", "")) for policy in options.values())
    identity = f"{identity}|preferred={selected_key}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return f"coi_policy_pick_{digest}", keys.index(selected_key)


def _search_coi_policies(
    service: PolicyService,
    term: str | None,
    requested_policy_id: int | None = None,
) -> tuple[list[Any], int, str | None]:
    """Return bounded DB search results and preserve an optional deep-linked policy."""
    policies = service.search_policies(term, limit=POLICY_SEARCH_PAGE_LIMIT)
    total = service.count_policies(term)
    selected_pick = None

    if requested_policy_id is not None:
        extra = service.get_policy_by_id(requested_policy_id)
        if extra:
            if not any(policy.id == extra.id for policy in policies):
                policies = [extra] + [
                    policy for policy in policies if policy.id != extra.id
                ][: POLICY_SEARCH_PAGE_LIMIT - 1]
            selected_pick = f"{extra.policy_number} - {extra.insured_name}"

    return policies, total, selected_pick


def _render_holder_section(
    *,
    p,
    coi_service: COIService,
    bulk_mode: bool,
) -> HolderFormState:
    st.subheader("Certificate Holder Details")
    coi_type_key = f"coi_type_{p.id}"
    coi_type = st.radio(
        "COI Type",
        options=COI_TYPE_OPTIONS,
        horizontal=True,
        key=coi_type_key,
        help=(
            "Additional Insured: standard COI. "
            "Certificate Holder: drops the 'also listed as additional insured' clause and clears the ADDL INSD column. "
            "Lienholder: pick covered vehicles and replace Cargo with Comp/Coll deductibles."
        ),
    )

    selected_vehicle_objs: list[Any] = []
    if coi_type == "Lienholder":
        policy_vehicles = list(p.vehicles or [])
        if not policy_vehicles:
            st.warning("This policy has no vehicles to list as Loss Payee items.")
        veh_options = {_format_vehicle_option(v): v for v in policy_vehicles}
        selected_labels = st.multiselect(
            "Vehicles covered by Loss Payee clause",
            options=list(veh_options.keys()),
            key=f"coi_lien_vehicles_{p.id}",
        )
        selected_vehicle_objs = [veh_options[lbl] for lbl in selected_labels if lbl in veh_options]

    _ensure_coi_companies_loaded()
    company_options = sorted(list(st.session_state.coi_companies.keys()))

    if not bulk_mode:
        company_options_single = ["None"] + company_options

        def on_company_select():
            selected = st.session_state.get("selected_coi_company")
            if selected and selected != "None":
                comp_data = st.session_state.coi_companies.get(selected, {})
                _apply_holder_to_session(comp_data)

        holder_top_l, holder_top_r = st.columns([65, 45], vertical_alignment="bottom")
        with holder_top_l:
            st.selectbox(
                "Quick fill from holder library",
                options=company_options_single,
                key="selected_coi_company",
                on_change=on_company_select,
            )
        with holder_top_r:
            _render_add_holder_popover(button_key="add_coi_holder_single")

        for key, default in (
            ("h_name", ""),
            ("h_addr", ""),
            ("h_city", ""),
            ("h_state", ""),
            ("h_zip", ""),
            ("h_email", ""),
        ):
            if key not in st.session_state:
                st.session_state[key] = default

        c1, c2 = st.columns(2)
        with c1:
            h_name = st.text_input("Holder Name", key="h_name")
            h_addr = st.text_input("Address", key="h_addr")
            h_city = st.text_input("City", key="h_city")
        with c2:
            h_state = st.text_input("State", key="h_state")
            h_zip = st.text_input("Zip", key="h_zip")
            h_email = st.text_input("Email (for Gmail draft)", key="h_email")

        return HolderFormState(
            coi_type=coi_type,
            selected_vehicle_objs=selected_vehicle_objs,
            h_name=h_name,
            h_addr=h_addr,
            h_city=h_city,
            h_state=h_state,
            h_zip=h_zip,
            h_email=h_email,
        )

    bulk_top_l, bulk_top_r = st.columns([65, 45], vertical_alignment="bottom")
    with bulk_top_l:
        selected_companies = st.multiselect("Select Companies", options=company_options)
    with bulk_top_r:
        _render_add_holder_popover(button_key="add_coi_holder_bulk")

    if coi_type == "Lienholder":
        st.caption(
            f"Bulk Lienholder COIs replace `{LIENHOLDER_HOLDER_PLACEHOLDER}` "
            "with each company's name when generating."
        )

    if selected_companies:
        st.info(f"Selected {len(selected_companies)} companies for bulk generation.")

    return HolderFormState(
        coi_type=coi_type,
        selected_vehicle_objs=selected_vehicle_objs,
        selected_companies=selected_companies,
    )


def _render_insured_section(p, base_p_data: dict) -> InsuredFormState:
    keys = _insured_widget_keys(p.id)
    _ensure_insured_widgets(p, base_p_data, keys)

    if _render_section_heading("Insured Details", reset_key=f"reset_insured_{p.id}"):
        _apply_insured_defaults(p, base_p_data, keys)
        st.rerun()

    _render_insured_fields(keys)
    return _read_insured_form_state(keys)


def _render_operations_section(
    *,
    p,
    coi_service: COIService,
    coi_type: str,
    selected_vehicle_objs: list[Any],
    bulk_mode: bool,
    holder_name: str = "",
) -> tuple[str, int]:
    if bulk_mode:
        desc_key = f"coi_desc_bulk_{p.id}"
        desc_state_key = f"coi_desc_state_bulk_{p.id}"
        label = "Operations Description (applied to all)"
        reset_key = f"reset_desc_bulk_{p.id}"
        font_key = "bulk_desc_font"
        effective_holder_name = ""
    else:
        desc_key = f"coi_desc_area_{p.id}"
        desc_state_key = f"coi_desc_state_{p.id}"
        label = "Operations Description"
        reset_key = f"reset_desc_{p.id}"
        font_key = "single_desc_font"
        effective_holder_name = holder_name

    h_desc = _render_operations_description(
        p=p,
        coi_service=coi_service,
        coi_type=coi_type,
        selected_vehicle_objs=selected_vehicle_objs,
        desc_key=desc_key,
        desc_state_key=desc_state_key,
        holder_name=effective_holder_name,
        label=label,
        reset_key=reset_key,
    )
    h_desc_font_size = _render_desc_font_control(font_key)
    return h_desc, h_desc_font_size


def _attach_operations_to_holder(
    holder: HolderFormState,
    *,
    p,
    coi_service: COIService,
    bulk_mode: bool,
) -> HolderFormState:
    holder_name = "" if bulk_mode else st.session_state.get("h_name", "")
    holder.h_desc, holder.h_desc_font_size = _render_operations_section(
        p=p,
        coi_service=coi_service,
        coi_type=holder.coi_type,
        selected_vehicle_objs=holder.selected_vehicle_objs,
        bulk_mode=bulk_mode,
        holder_name=holder_name,
    )
    return holder


def _render_coverages_section(
    *,
    p,
    base_p_data: dict,
    coi_type: str,
) -> CoverageFormState:
    st.subheader("Coverages to Include")
    gc1, gc2, gc3 = st.columns(3)
    gl_limits_choice = GL_LIMITS_DEFAULT
    gl_custom_values: dict[str, str] = {}
    auto_limit = ""
    cargo_limit = ""
    cargo_deductible = _money_display(base_p_data.get("cargo_deductible"), default="1000")
    comp_deductible = _money_display(base_p_data.get("comp_deductible"))
    coll_deductible = _money_display(base_p_data.get("coll_deductible"))

    with gc1:
        ui_has_gl = st.checkbox(
            "General Liability",
            value=_coverage_default(p.has_general_liability, base_p_data.get("general_liability_limit")),
        )
        if ui_has_gl:
            gl_limits_key = f"coi_gl_limits_{p.id}"
            if gl_limits_key not in st.session_state:
                default_choice = _default_gl_limits_choice(p)
                st.session_state[gl_limits_key] = (
                    default_choice if default_choice in GL_LIMITS_OPTIONS else "Custom"
                )
            gl_limits_choice = st.selectbox(
                "Limits",
                options=GL_LIMITS_OPTIONS,
                key=gl_limits_key,
            )
            if gl_limits_choice == "Custom":
                cc1, cc2 = st.columns(2)
                for idx, (field_key, payload_key, label, fallback) in enumerate(GL_CUSTOM_FIELD_SPECS):
                    col = cc1 if idx % 2 == 0 else cc2
                    custom_key = f"coi_gl_custom_{field_key}_{p.id}"
                    with col:
                        if custom_key not in st.session_state:
                            st.session_state[custom_key] = _gl_custom_default(
                                base_p_data, payload_key, fallback
                            )
                        gl_custom_values[payload_key] = st.text_input(
                            label,
                            key=custom_key,
                        )
    with gc2:
        ui_has_auto = st.checkbox(
            "Automobile Liability",
            value=_coverage_default(p.has_auto_liability, base_p_data.get("liability_limit")),
        )
        if ui_has_auto:
            auto_limit = st.text_input(
                "Auto combined-single limit",
                value=base_p_data.get("liability_limit") or "",
                key=f"coi_auto_limit_{p.id}",
            )
    with gc3:
        cargo_disabled = coi_type == "Lienholder"
        ui_has_cargo = st.checkbox(
            "Motor Truck Cargo",
            value=_has_meaningful_limit(base_p_data.get("cargo_limit")) and not cargo_disabled,
            disabled=cargo_disabled,
            help=(
                "Disabled for Lienholder COIs — the Other Policy box is reused for Comp/Coll deductibles."
                if cargo_disabled
                else None
            ),
        )
        if ui_has_cargo and not cargo_disabled:
            cargo_limit = st.text_input(
                "Cargo limit",
                value=_money_display(base_p_data.get("cargo_limit")),
                key=f"coi_cargo_limit_{p.id}",
            )
            cargo_deductible = st.text_input(
                "Cargo deductible",
                value=cargo_deductible,
                key=f"coi_cargo_ded_{p.id}",
            )
        if coi_type == "Lienholder":
            comp_deductible = st.text_input(
                "Comp deductible",
                value=comp_deductible,
                key=f"coi_comp_ded_{p.id}",
            )
            coll_deductible = st.text_input(
                "Collision deductible",
                value=coll_deductible,
                key=f"coi_coll_ded_{p.id}",
            )

    return CoverageFormState(
        ui_has_gl=ui_has_gl,
        gl_limits_choice=gl_limits_choice,
        gl_custom_values=gl_custom_values,
        ui_has_auto=ui_has_auto,
        auto_limit=auto_limit,
        ui_has_cargo=ui_has_cargo,
        cargo_limit=cargo_limit,
        cargo_deductible=cargo_deductible,
        comp_deductible=comp_deductible,
        coll_deductible=coll_deductible,
    )


def _build_p_data(
    *,
    p,
    coi_service: COIService,
    insured: InsuredFormState,
    coverage: CoverageFormState,
    coi_type: str,
) -> dict:
    gl_limits = (
        _resolve_gl_limits(coverage.gl_limits_choice, coverage.gl_custom_values)
        if coverage.ui_has_gl
        else {}
    )
    overrides = {
        "carrier_name": insured.i_insurer_name,
        "naic_number": insured.i_naic,
        "liability_limit": coverage.auto_limit if coverage.ui_has_auto else "",
        **gl_limits,
        "cargo_limit": coverage.cargo_limit if (coverage.ui_has_cargo and coi_type != "Lienholder") else "",
        "cargo_deductible": coverage.cargo_deductible,
        "comp_deductible": coverage.comp_deductible,
        "coll_deductible": coverage.coll_deductible,
        "has_general_liability": coverage.ui_has_gl,
        "has_auto_liability": coverage.ui_has_auto,
        "has_cargo": coverage.ui_has_cargo and coi_type != "Lienholder",
        "coi_type": coi_type,
        "insured_name": insured.i_name,
        "insured_address": insured.i_addr,
        "insured_city": insured.i_city,
        "insured_state_code": insured.i_state,
        "insured_zip": insured.i_zip,
    }
    return coi_service.build_generation_payload(p, overrides)


def _build_single_holder_data(holder: HolderFormState) -> dict:
    final_desc = (holder.h_desc or "").replace(
        LIENHOLDER_HOLDER_PLACEHOLDER, holder.h_name or ""
    )
    return {
        "name": holder.h_name,
        "address": holder.h_addr,
        "city": holder.h_city,
        "state": holder.h_state,
        "zip": holder.h_zip,
        "description": final_desc,
    }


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


def _generate_coi_preview_pdf(
    *,
    p_data: dict,
    h_data: dict,
    desc_font_size: int,
    insured_name: str,
    holder_name: str,
    telemetry: TelemetryService | None = None,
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
            telemetry=telemetry,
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
            telemetry,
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
        st.success("COI ready")
        st.caption(filename)
        pdf_viewer(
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
            _render_generated_coi_actions_fragment(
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
    telemetry: TelemetryService,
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
    run_id = new_correlation_id("gmail")
    metadata = {
        "batch_id": batch_uuid,
        "prepared_count": counts["prepared"],
        "queued_count": counts["queued"] + counts["processing"],
        "succeeded_count": counts["succeeded"],
        "failed_count": counts["failed"],
        "ambiguous_count": counts["ambiguous"],
    }
    telemetry.record_event(
        "gmail_coi_bulk_drafts_created",
        category="gmail",
        status=status,
        correlation_id=run_id,
        object_type="policy",
        object_id=policy_id,
        duration_ms=duration_ms,
        count_value=completed,
        metadata=metadata,
    )
    _record_coi_audit(
        "coi.gmail_drafts_bulk_created",
        status,
        policy_id=policy_id,
        correlation_id=run_id,
        metadata={key: value for key, value in metadata.items() if key != "batch_id"},
    )
    log_event(
        "gmail_coi_bulk_drafts_created",
        correlation_id=run_id,
        status=status,
        duration_ms=duration_ms,
        level="error" if status == "failure" else "info",
        metadata={"policy_id": policy_id, **metadata},
    )


def _render_bulk_batch_review(
    *,
    p,
    telemetry: TelemetryService,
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
            results = COIDraftOperationService(session).list_operation_results(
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
            "Download All (ZIP)",
            data=batch_state["zip_bytes"],
            file_name=batch_state["zip_filename"],
            mime="application/zip",
            on_click=_record_coi_download,
            args=(p.id, "bulk_zip"),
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
                service = COIDraftOperationService(operation_session)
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
            except GmailDraftError as exc:
                invalidate_gmail_service_cache(st.session_state)
                st.error(f"Gmail draft creation was interrupted: {exc}. Use Resume after reconnecting.")
                results = COIDraftOperationService(operation_session).list_operation_results(
                    policy_id=p.id,
                    actor_user_id=actor_user_id,
                    batch_uuid=batch_uuid,
                    limit=max(1, len(operation_uuids)),
                )
            finally:
                operation_session.close()

            batch_state["draft_confirmed"] = True
            batch_state["rows"] = _merge_bulk_operation_results(batch_state["rows"], results)
            st.session_state[state_key] = batch_state
            _record_bulk_draft_outcome(
                telemetry=telemetry,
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
            COIDraftOperationService(operation_session).discard_prepared_batch(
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
    p,
    telemetry: TelemetryService,
    holder: HolderFormState,
    insured: InsuredFormState,
    p_data: dict,
    coi_type: str,
) -> None:
    selected_companies = holder.selected_companies or []
    credentials = _gmail_credentials_for_current_user()
    actor_user_id = (st.session_state.get("current_app_user") or {}).get("id")
    state_key = _bulk_batch_state_key(p.id)

    if credentials:
        resume_session = get_session(st.session_state.db_engine)
        try:
            resume_service = COIDraftOperationService(resume_session)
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
                except GmailDraftError as exc:
                    invalidate_gmail_service_cache(st.session_state)
                    st.error(str(exc))
        finally:
            resume_session.close()

    active_batch = st.session_state.get(state_key)
    if active_batch:
        _render_bulk_batch_review(
            p=p,
            telemetry=telemetry,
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

        gen = COIGenerator()
        run_id = new_correlation_id("coi")
        started_at = time.perf_counter()
        zip_buffer = io.BytesIO()
        generated_count = 0
        failed_count = 0
        operation_uuids: list[str] = []
        review_rows: list[dict] = []
        failed_rows = []
        batch_uuid = str(uuid.uuid4())
        operation_session = get_session(st.session_state.db_engine) if credentials else None
        operation_service = COIDraftOperationService(operation_session) if operation_session else None

        try:
            with zipfile.ZipFile(zip_buffer, "w") as zf:
                for comp_name in selected_companies:
                    comp_data = st.session_state.coi_companies.get(comp_name, {})
                    h_data = _build_bulk_holder_data(comp_data, holder)
                    errors, warnings = _validate_coi_generation(
                        p_data, h_data, coi_type, holder.selected_vehicle_objs
                    )
                    if errors:
                        failed_count += 1
                        failed_rows.append({"holder": comp_name, "error": "; ".join(errors)})
                        review_rows.append(
                            _bulk_review_row(
                                holder_name=comp_name,
                                recipient=comp_data.get("email", ""),
                                pdf_status="Failed",
                                draft_status="Skipped",
                                issue="; ".join(errors),
                            )
                        )
                        continue
                    if warnings:
                        failed_rows.append({"holder": comp_name, "warning": "; ".join(warnings)})
                    try:
                        pdf = gen.generate_coi(
                            p_data, h_data, desc_font_size=holder.h_desc_font_size
                        )
                        if not pdf:
                            raise ValueError("Generator returned no PDF.")
                        generated_count += 1
                        filename = _safe_coi_pdf_filename(
                            insured.i_name, comp_data.get("name", "")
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
                                        subject=_build_coi_email_subject(insured.i_name),
                                        body_text=_build_coi_email_body(insured.i_name),
                                        attachment_bytes=pdf,
                                        attachment_filename=filename,
                                        holder_name=h_data.get("name", ""),
                                        policy_id=p.id,
                                        actor_user_id=actor_user_id,
                                        batch_uuid=batch_uuid,
                                    )
                                    operation_uuids.append(operation.operation_uuid)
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
        telemetry.record_event(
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
        _record_coi_audit(
            "coi.generated_bulk",
            status,
            policy_id=p.id,
            correlation_id=run_id,
            metadata={
                "coi_type": coi_type,
                "requested_count": len(selected_companies),
                "generated_count": generated_count,
                "failed_count": failed_count,
                "vehicle_count": len(holder.selected_vehicle_objs),
            },
        )
        log_event(
            "coi_generated_bulk",
            correlation_id=run_id,
            status=status,
            duration_ms=duration_ms,
            level="error" if status == "failure" else "info",
            metadata={
                "policy_id": p.id,
                "coi_type": coi_type,
                "requested_count": len(selected_companies),
                "generated_count": generated_count,
                "failed_count": failed_count,
                "output_bytes": len(zip_bytes) if generated_count else 0,
                "selected_vehicle_count": len(holder.selected_vehicle_objs),
            },
        )
        _render_bulk_batch_review(
            p=p,
            telemetry=telemetry,
            actor_user_id=actor_user_id,
            credentials=credentials,
            state_key=state_key,
            batch_state=batch_state,
        )


def page_create_coi():
    st.title("Create COI")
    st.markdown("Generate a Certificate of Insurance using data from an existing policy.")

    session = get_session(st.session_state.db_engine)
    service = PolicyService(session)
    telemetry = TelemetryService(session)
    coi_service = COIService()

    cleanup_key = "coi_draft_retention_cleanup_date"
    cleanup_today = time.strftime("%Y-%m-%d")
    if st.session_state.get(cleanup_key) != cleanup_today:
        COIDraftOperationService(session).purge_expired()
        st.session_state[cleanup_key] = cleanup_today

    try:
        search_query = st.text_input(
            "Search by Policy # or Insured Name",
            "",
            key="coi_policy_search",
            placeholder="Type a policy number or insured name…",
            help=(
                "Searches the full policy database. Leave empty to show the "
                f"{POLICY_SEARCH_PAGE_LIMIT} most recently modified policies."
            ),
        )
        term = search_query.strip() or None

        raw_coi_id = st.session_state.pop("coi_policy_id", None)
        try:
            requested_policy_id = int(raw_coi_id) if raw_coi_id is not None else None
        except (TypeError, ValueError):
            requested_policy_id = None

        policies, total, requested_pick = _search_coi_policies(
            service,
            term,
            requested_policy_id,
        )
        if not policies:
            if term:
                st.info("No policies match this search. Try a policy number or insured name.")
            else:
                st.warning("No policies in the database yet.")
            return

        if total > len(policies):
            label = "matching" if term else "recently modified"
            st.caption(
                f"Showing {len(policies)} of {total} {label} policies. "
                "Refine your search to narrow the results."
            )
        elif term:
            st.caption(
                f"{len(policies)} matching polic{'y' if len(policies) == 1 else 'ies'}."
            )
        else:
            st.caption(f"Showing {len(policies)} recently modified policies.")

        options = {f"{pol.policy_number} - {pol.insured_name}": pol for pol in policies}
        toolbar = _render_policy_toolbar(options, requested_pick)
        if toolbar is None:
            return
        p, bulk_mode = toolbar
        _sync_policy_change(p)
        base_p_data = coi_service.build_generation_payload(p)

        _render_gmail_connect_prompt()
        if st.session_state.pop("gmail_oauth_success", False):
            st.success("Google account connected. You can email COIs now.")
        oauth_error = st.session_state.pop("gmail_oauth_error", None)
        if oauth_error:
            st.error(oauth_error)

        if bulk_mode:
            form_col, preview_col = st.columns(2, gap="large")
            with form_col:
                holder = _render_holder_section(p=p, coi_service=coi_service, bulk_mode=True)
                st.divider()
                insured = _render_insured_section(p, base_p_data)
                holder = _attach_operations_to_holder(
                    holder,
                    p=p,
                    coi_service=coi_service,
                    bulk_mode=True,
                )
                st.divider()
                coverage = _render_coverages_section(
                    p=p,
                    base_p_data=base_p_data,
                    coi_type=holder.coi_type,
                )
                p_data = _build_p_data(
                    p=p,
                    coi_service=coi_service,
                    insured=insured,
                    coverage=coverage,
                    coi_type=holder.coi_type,
                )
                _render_bulk_generation(
                    p=p,
                    telemetry=telemetry,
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
                preview_errors, preview_warnings = _validate_coi_generation(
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
                        telemetry=telemetry,
                        policy_id=p.id,
                        coi_type=holder.coi_type,
                        selected_vehicle_count=len(holder.selected_vehicle_objs),
                    )

            with preview_col:
                _render_single_preview_panel(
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
            return

        form_col, preview_col = st.columns(2, gap="large")
        with form_col:
            holder = _render_holder_section(p=p, coi_service=coi_service, bulk_mode=False)
            st.divider()
            insured = _render_insured_section(p, base_p_data)
            holder = _attach_operations_to_holder(
                holder,
                p=p,
                coi_service=coi_service,
                bulk_mode=False,
            )
            st.divider()
            coverage = _render_coverages_section(
                p=p,
                base_p_data=base_p_data,
                coi_type=holder.coi_type,
            )

        p_data = _build_p_data(
            p=p,
            coi_service=coi_service,
            insured=insured,
            coverage=coverage,
            coi_type=holder.coi_type,
        )
        h_data = _build_single_holder_data(holder)
        errors, warnings = _validate_coi_generation(
            p_data, h_data, holder.coi_type, holder.selected_vehicle_objs
        )

        pdf: bytes | None = None
        filename: str | None = None
        generation_error: str | None = None
        if not errors:
            pdf, filename, generation_error = _generate_coi_preview_pdf(
                p_data=p_data,
                h_data=h_data,
                desc_font_size=holder.h_desc_font_size,
                insured_name=insured.i_name,
                holder_name=holder.h_name,
                telemetry=telemetry,
                policy_id=p.id,
                coi_type=holder.coi_type,
                selected_vehicle_count=len(holder.selected_vehicle_objs),
            )

        with preview_col:
            _render_single_preview_panel(
                policy_id=p.id,
                insured_name=insured.i_name,
                recipient_email=holder.h_email,
                holder_name=holder.h_name,
                errors=errors,
                warnings=warnings,
                pdf=pdf,
                filename=filename,
                generation_error=generation_error,
            )
    finally:
        session.close()
