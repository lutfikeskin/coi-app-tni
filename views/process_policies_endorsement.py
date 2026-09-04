# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""Endorsement review UI for Process Policies."""

from __future__ import annotations

import streamlit as st

from core.audit import current_audit_actor
from core.database import get_session


def render_endorsement_review(app_runtime, current_item: dict, classification: dict, fname: str) -> None:
    st.info("Endorsement detected: metadata-only capture. No policy row will be created.")
    endorsement = current_item["data"].get("endorsement") or {}
    with st.form(key=f"review_endorsement_form_{fname}"):
        endorsement_options = [
            "additional_insured",
            "excluded_driver",
            "coverage_change",
            "vehicle_add",
            "vehicle_delete",
            "cargo_amendment",
            "premium_change",
            "other",
        ]
        default_endorsement_type = endorsement.get("endorsement_type")
        default_endorsement_idx = (
            endorsement_options.index(default_endorsement_type)
            if default_endorsement_type in endorsement_options
            else 0
        )
        e_type = st.selectbox(
            "Endorsement Type",
            options=endorsement_options,
            index=default_endorsement_idx,
        )
        e_parent_number = st.text_input(
            "Parent Policy Number",
            value=endorsement.get("parent_policy_number", ""),
        )
        e_form_number = st.text_input(
            "Endorsement Form Number",
            value=endorsement.get("endorsement_form_number", ""),
        )
        e_effective = st.text_input(
            "Effective Date",
            value=endorsement.get("effective_date", ""),
        )
        e_summary = st.text_area(
            "Changes Summary",
            value=endorsement.get("changes_summary", ""),
            height=120,
        )

        session = get_session(st.session_state.db_engine)
        review_service = app_runtime.policy_review(
            session,
            actor=current_audit_actor(st.session_state),
        )
        parent_search = st.text_input(
            "Search parent policy",
            value=e_parent_number,
            key=f"parent_search_{fname}",
        )
        matched_parent = (
            review_service.get_policy_by_number(e_parent_number)
            if e_parent_number
            else None
        )
        if matched_parent is None and parent_search and parent_search.strip():
            matched_parent = review_service.get_policy_by_number(parent_search.strip())
        if matched_parent:
            st.success(
                f"Matched parent policy: {matched_parent.policy_number} ({matched_parent.insured_name})"
            )
            selected_parent_number = matched_parent.policy_number
        else:
            search_results = review_service.search_policies(
                parent_search or None,
                limit=50,
                offset=0,
            )
            if not search_results:
                st.warning("No parent policy match found. Refine search or enter parent policy number.")
                selected_parent_number = e_parent_number
            else:
                policy_choices = [
                    f"{p.policy_number} | {p.insured_name or 'Unknown'}"
                    for p in search_results
                    if p.policy_number
                ]
                selected_choice = st.selectbox(
                    "Select parent policy",
                    options=policy_choices,
                    index=0,
                    key=f"parent_pick_{fname}",
                )
                selected_parent_number = selected_choice.split(" | ")[0] if selected_choice else e_parent_number

        b_col1, b_col2, b_col3 = st.columns([1, 1, 1])
        saved_endorsement = b_col1.form_submit_button("💾 Save", type="secondary")
        save_next_endorsement = b_col2.form_submit_button("💾⏩ Save & Next", type="primary")
        discard_endorsement = b_col3.form_submit_button("🗑️ Discard")

        if saved_endorsement or save_next_endorsement:
            try:
                payload = {
                    "classification": classification,
                    "policy_data_source": "endorsement_summary",
                    "endorsement": {
                        "parent_policy_number": selected_parent_number,
                        "endorsement_type": e_type,
                        "endorsement_form_number": e_form_number,
                        "effective_date": e_effective,
                        "changes_summary": e_summary,
                        "file_hash": endorsement.get("file_hash"),
                    },
                }
                success, msg = review_service.save_endorsement(payload)
                if success:
                    st.toast("✅ Endorsement saved.")
                    st.session_state["review_queue"].pop(0)
                    st.rerun()
                st.toast(f"⚠️ Could not save endorsement: {msg}", icon="⚠️")
            except Exception as e:
                st.toast(f"❌ Save failed: {e}", icon="❌")
            finally:
                session.close()
        elif discard_endorsement:
            session.close()
            st.session_state["review_queue"].pop(0)
            st.rerun()
        else:
            session.close()
    st.stop()
