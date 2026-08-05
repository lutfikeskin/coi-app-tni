"""Cancellation document creation page."""

from __future__ import annotations

from datetime import date

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer

from core.audit import current_audit_actor
from core.database import get_session
from core.platform.runtime import AppRuntime
from modules.cancellation.generator import (
    CancellationGenerator,
    agency_code_for_carrier,
    default_account_type_label,
    format_form_date,
    safe_cancellation_pdf_filename,
)
from views.coi.insured_ui import insured_widget_keys, render_insured_section, render_section_heading
from views.coi.page_context import CreateCOPageContext, build_create_coi_context
from views.coi.policy_picker import render_coi_policy_picker

CANCEL_SEARCH_KEY = "cancel_policy_search"
CANCEL_INSURED_PREFIX = "cancel_insured"
_CANCEL_ACTIVE_POLICY_KEY = "cancel_active_policy_id"


def _cancel_date_key(policy_id: int) -> str:
    return f"cancel_date_{policy_id}"


def _policy_type_key(policy_id: int) -> str:
    return f"cancel_policy_type_{policy_id}"


def _sync_cancellation_policy_change(policy_id: int) -> None:
    prev_id = st.session_state.get(_CANCEL_ACTIVE_POLICY_KEY)
    if prev_id == policy_id:
        return
    if prev_id is not None:
        for field_name in insured_widget_keys(int(prev_id), prefix=CANCEL_INSURED_PREFIX).values():
            st.session_state.pop(field_name, None)
        st.session_state.pop(_cancel_date_key(int(prev_id)), None)
        st.session_state.pop(_policy_type_key(int(prev_id)), None)
    st.session_state[_CANCEL_ACTIVE_POLICY_KEY] = policy_id
    st.session_state[_cancel_date_key(policy_id)] = date.today()


def _record_cancellation_download(ctx: CreateCOPageContext, policy_id: int) -> None:
    with ctx.runtime.session_scope() as audit_session:
        ctx.fresh_delivery(audit_session).record_coi_audit(
            "cancellation.downloaded",
            "success",
            policy_id=policy_id,
            category="document",
            metadata={"source": "cancellation_pdf"},
        )


def page_create_cancellation(app_runtime: AppRuntime) -> None:
    st.title("Cancellation")
    st.markdown("Generate a cancellation request using data from an existing policy.")

    session = get_session(st.session_state.db_engine)
    actor = current_audit_actor(st.session_state)
    ctx = build_create_coi_context(app_runtime, session, actor=actor)

    picked = render_coi_policy_picker(
        ctx.policy_queries,
        st.session_state,
        search_key=CANCEL_SEARCH_KEY,
        empty_selection_message="Search and select a policy above to create a cancellation request.",
    )
    if picked is None:
        return

    policy = picked.policy
    _sync_cancellation_policy_change(policy.id)
    base_payload = ctx.coi_workflow.build_generation_payload(policy)
    date_key = _cancel_date_key(policy.id)
    if date_key not in st.session_state:
        st.session_state[date_key] = date.today()
    policy_type_key = _policy_type_key(policy.id)
    if policy_type_key not in st.session_state:
        st.session_state[policy_type_key] = default_account_type_label(
            getattr(policy, "account_type", None)
        )

    effective_display = format_form_date(base_payload.get("effective_date"))
    expiration_display = format_form_date(base_payload.get("expiration_date"))

    form_col, preview_col = st.columns(2, gap="large")
    with form_col:
        insured = render_insured_section(
            policy,
            base_payload,
            prefix=CANCEL_INSURED_PREFIX,
            reset_key=f"reset_cancel_insured_{policy.id}",
        )
        st.divider()
        render_section_heading("Cancellation Details")
        st.text_input(
            "Policy number",
            value=str(base_payload.get("policy_number") or ""),
            disabled=True,
            key=f"cancel_policy_number_{policy.id}",
        )
        st.text_input("Policy type", key=policy_type_key)
        term_col, exp_col = st.columns(2)
        with term_col:
            st.text_input(
                "Policy term effective",
                value=effective_display,
                disabled=True,
                key=f"cancel_term_effective_{policy.id}",
            )
        with exp_col:
            st.text_input(
                "Policy term expiration",
                value=expiration_display,
                disabled=True,
                key=f"cancel_term_expiration_{policy.id}",
            )
        st.date_input("Cancellation date", key=date_key)
        agency_code = agency_code_for_carrier(
            insured.i_insurer_name,
            base_payload.get("display_carrier_name"),
            base_payload.get("underwriter_name"),
        )
        agency_key = f"cancel_agency_code_{policy.id}"
        st.session_state[agency_key] = agency_code
        st.text_input("Agency code", disabled=True, key=agency_key)

    cancellation_date = st.session_state.get(date_key) or date.today()
    payload = {
        "insured_name": insured.i_name,
        "insured_address": insured.i_addr,
        "insured_city": insured.i_city,
        "insured_state_code": insured.i_state,
        "insured_zip": insured.i_zip,
        "carrier_name": insured.i_insurer_name,
        "display_carrier_name": base_payload.get("display_carrier_name") or "",
        "underwriter_name": base_payload.get("underwriter_name") or "",
        "policy_number": base_payload.get("policy_number") or "",
        "naic_number": insured.i_naic,
        "policy_type": st.session_state.get(policy_type_key) or "",
        "effective_date": base_payload.get("effective_date"),
        "expiration_date": base_payload.get("expiration_date"),
        "cancellation_date": cancellation_date,
    }
    filename = safe_cancellation_pdf_filename(
        str(payload["insured_name"]),
        str(payload["policy_number"]),
    )

    try:
        pdf_bytes = CancellationGenerator().generate(payload)
        generation_error = None
    except Exception as exc:
        pdf_bytes = None
        generation_error = str(exc)

    with preview_col:
        st.markdown('<div class="coi-preview-sticky">', unsafe_allow_html=True)
        st.subheader("Preview")
        if generation_error:
            st.error(generation_error)
        elif pdf_bytes:
            st.success("Cancellation request ready")
            st.caption(filename)
            pdf_viewer(
                input=pdf_bytes,
                width="100%",
                height=780,
                zoom_level=None,
                render_text=True,
                resolution_boost=1,
                viewer_align="center",
                show_page_separator=True,
            )
            st.download_button(
                "Download PDF",
                data=pdf_bytes,
                file_name=filename,
                mime="application/pdf",
                on_click=_record_cancellation_download,
                args=(ctx, policy.id),
                key=f"cancel_download_{policy.id}",
            )
        st.markdown("</div>", unsafe_allow_html=True)
