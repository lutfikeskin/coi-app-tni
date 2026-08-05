"""Statement of No Loss document creation page."""

from __future__ import annotations

from datetime import date

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer

from core.audit import current_audit_actor
from core.database import get_session
from core.platform.runtime import AppRuntime
from modules.no_loss.generator import NoLossGenerator, safe_no_loss_pdf_filename
from views.coi.insured_ui import insured_widget_keys, render_insured_section
from views.coi.page_context import CreateCOPageContext, build_create_coi_context
from views.coi.policy_picker import render_coi_policy_picker

NLS_SEARCH_KEY = "nls_policy_search"
NLS_INSURED_PREFIX = "nls_insured"
_NLS_ACTIVE_POLICY_KEY = "nls_active_policy_id"


def _cancel_date_key(policy_id: int) -> str:
    return f"nls_cancel_date_{policy_id}"


def _removal_key(policy_id: int) -> str:
    return f"nls_removal_{policy_id}"


def _sync_no_loss_policy_change(policy_id: int) -> None:
    prev_id = st.session_state.get(_NLS_ACTIVE_POLICY_KEY)
    if prev_id == policy_id:
        return
    if prev_id is not None:
        for field_name in insured_widget_keys(int(prev_id), prefix=NLS_INSURED_PREFIX).values():
            st.session_state.pop(field_name, None)
        st.session_state.pop(_cancel_date_key(int(prev_id)), None)
        st.session_state.pop(_removal_key(int(prev_id)), None)
    st.session_state[_NLS_ACTIVE_POLICY_KEY] = policy_id


def _record_no_loss_download(ctx: CreateCOPageContext, policy_id: int) -> None:
    with ctx.runtime.session_scope() as audit_session:
        ctx.fresh_delivery(audit_session).record_coi_audit(
            "no_loss.downloaded",
            "success",
            policy_id=policy_id,
            category="document",
            metadata={"source": "no_loss_pdf"},
        )


def page_create_no_loss_statement(app_runtime: AppRuntime) -> None:
    st.title("No Loss Statement")
    st.markdown("Generate a Statement of No Loss using data from an existing policy.")

    session = get_session(st.session_state.db_engine)
    actor = current_audit_actor(st.session_state)
    ctx = build_create_coi_context(app_runtime, session, actor=actor)

    picked = render_coi_policy_picker(
        ctx.policy_queries,
        st.session_state,
        search_key=NLS_SEARCH_KEY,
        empty_selection_message=(
            "Search and select a policy above to create a Statement of No Loss."
        ),
    )
    if picked is None:
        return

    policy = picked.policy
    _sync_no_loss_policy_change(policy.id)
    base_payload = ctx.coi_workflow.build_generation_payload(policy)
    date_key = _cancel_date_key(policy.id)
    removal_key = _removal_key(policy.id)

    form_col, preview_col = st.columns(2, gap="large")
    with form_col:
        insured = render_insured_section(
            policy,
            base_payload,
            prefix=NLS_INSURED_PREFIX,
            reset_key=f"reset_nls_insured_{policy.id}",
        )
        st.divider()
        st.text_input(
            "Policy number",
            value=str(base_payload.get("policy_number") or ""),
            disabled=True,
            key=f"nls_policy_number_{policy.id}",
        )
        removal = st.checkbox("Removal of Coverage/Vehicle", key=removal_key)
        if removal:
            if date_key not in st.session_state:
                st.session_state[date_key] = date.today()
            st.date_input("Cancellation date", key=date_key)

    cancellation_date = None
    if st.session_state.get(removal_key):
        cancellation_date = st.session_state.get(date_key) or date.today()
    payload = {
        "insured_name": insured.i_name,
        "insured_address": insured.i_addr,
        "insured_city": insured.i_city,
        "insured_state_code": insured.i_state,
        "insured_zip": insured.i_zip,
        "carrier_name": insured.i_insurer_name,
        "policy_number": base_payload.get("policy_number") or "",
        "naic_number": insured.i_naic,
        "cancellation_date": cancellation_date,
    }
    filename = safe_no_loss_pdf_filename(
        str(payload["insured_name"]),
        str(payload["policy_number"]),
    )

    try:
        pdf_bytes = NoLossGenerator().generate(payload)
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
            st.success("Statement of No Loss ready")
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
                on_click=_record_no_loss_download,
                args=(ctx, policy.id),
                key=f"nls_download_{policy.id}",
            )
        st.markdown("</div>", unsafe_allow_html=True)
