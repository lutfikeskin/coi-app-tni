"""Review queue UI for Process Policies."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer

from core.application.policy_service_support import compute_completeness_score


def _review_button_labels(has_existing_policy: bool) -> tuple[str, str]:
    if has_existing_policy:
        return "Update Current Policy", "Update & Next"
    return "Create New Policy", "Create & Next"


def _carrier_display(carrier_name: str | None, underwriter_name: str | None) -> str:
    carrier = (carrier_name or "").strip()
    underwriter = (underwriter_name or "").strip()
    if underwriter and carrier and underwriter.lower() != carrier.lower():
        return f"{carrier} ({underwriter})"
    return carrier or underwriter or ""


def get_source_help(field_name, field_evidence):
    """Return only conservative, deterministic page evidence for review."""

    if not field_evidence:
        return None
    if isinstance(field_evidence, dict):
        locations = field_evidence.get(field_name) or []
    else:
        locations = field_evidence
    for loc in locations:
        if loc.get("field") == field_name:
            page = loc.get("page_number")
            return f"Found on Page {page}"
        if isinstance(field_evidence, dict) and loc.get("page_number"):
            return f"Found on Page {loc.get('page_number')}"
    return None


def _render_workbench_header(current_item: dict, queue_len: int) -> None:
    fname = current_item.get("filename") or "document"
    data = current_item.get("data") or {}
    classification = data.get("classification") or {}
    document_type = (
        data.get("document_type")
        or classification.get("document_type")
        or "unknown"
    )
    policy = data.get("policy") or {}
    completeness = compute_completeness_score(policy, document_type)
    coi_badge = "COI Ready" if completeness.get("coi_ready") else "COI Needs Review"
    policy_type = classification.get("policy_type") or "—"

    st.markdown('<div class="review-workbench-header">', unsafe_allow_html=True)
    title_col, meta_col = st.columns([2, 3])
    with title_col:
        st.markdown(f"### Review · {queue_len} remaining")
        st.caption(f"`{fname}`")
    with meta_col:
        st.markdown(
            f'<div class="review-meta">'
            f"<b>{document_type}</b> · {policy_type}<br/>"
            f"Completeness <b>{completeness.get('score', '—')}</b> · {coi_badge} · "
            f"Missing required: {len(completeness.get('missing_required') or [])}"
            f"</div>",
            unsafe_allow_html=True,
        )
    st.markdown("</div>", unsafe_allow_html=True)


def render_review_queue(app_runtime) -> None:
    if st.session_state["review_queue"]:
        st.divider()
        queue = st.session_state["review_queue"]
        current_item = queue[0]
        fname = current_item["filename"]

        _render_workbench_header(current_item, len(queue))

        c_pdf, c_form = st.columns([1, 1], gap="medium")

        with c_pdf:
            st.markdown('<div class="review-pdf-anchor"></div>', unsafe_allow_html=True)
            st.markdown("**Source PDF**")
            render_text = st.toggle(
                "Selectable text",
                value=True,
                key=f"pdf_render_text_{fname}",
                help=(
                    "PDF viewer display only: lets you select/copy text in the preview when supported. "
                    "Does not run extraction again or change saved policy data."
                ),
            )
            pdf_viewer(
                input=current_item["pdf_bytes"],
                width="100%",
                height=850,
                zoom_level=None,
                render_text=render_text,
                resolution_boost=1,
                viewer_align="center",
                show_page_separator=True,
            )

        with c_form:
            # Deferred import avoids circular dependency with process_policies_review_form.
            from views.process_policies_review_form import render_review_form_column

            render_review_form_column(app_runtime, current_item, fname)
    else:
        if "review_queue" in st.session_state and isinstance(st.session_state["review_queue"], list):
            st.info("No policies pending review.")
