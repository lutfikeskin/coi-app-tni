# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

"""Duplicate-policy preview UI for Process Policies review."""

from __future__ import annotations

from typing import Any

import streamlit as st

from views.policy_update_diff_display import (
    bullet_list_markdown,
    prepare_update_diff_display,
)
from views.process_policies_review import _carrier_display


def _render_scalar_changes(scalar_changes) -> None:
    if not scalar_changes:
        return
    st.markdown("**Policy fields**")
    left, right = st.columns(2)
    with left:
        st.markdown("**Current**")
        for change in scalar_changes:
            st.markdown(f"**{change.label}:** {change.old_display}")
    with right:
        st.markdown("**After update**")
        for change in scalar_changes:
            st.markdown(f"**{change.label}:** {change.new_display}")


def _render_collection_change(collection_change) -> None:
    st.markdown(f"**{collection_change.label}**")
    st.caption(collection_change.summary)
    if collection_change.modified_pairs:
        st.markdown("**Modified**")
        left, right = st.columns(2)
        with left:
            st.markdown("**Current**")
            st.markdown(
                bullet_list_markdown([before for before, _after in collection_change.modified_pairs])
            )
        with right:
            st.markdown("**After update**")
            st.markdown(
                bullet_list_markdown([after for _before, after in collection_change.modified_pairs])
            )

    if collection_change.current_lines or collection_change.incoming_lines:
        if collection_change.modified_pairs:
            st.markdown("**Added / removed**")
        left, right = st.columns(2)
        with left:
            st.markdown("**Current**")
            st.markdown(bullet_list_markdown(collection_change.current_lines))
        with right:
            st.markdown("**After update**")
            st.markdown(bullet_list_markdown(collection_change.incoming_lines))


def _render_update_diff_preview(
    changes: list[dict[str, Any]],
    *,
    incoming_payload: dict[str, Any] | None = None,
    current_payload: dict[str, Any] | None = None,
) -> None:
    display = prepare_update_diff_display(
        changes,
        incoming_payload=incoming_payload,
        current_payload=current_payload,
    )
    if display.total_change_groups == 0:
        st.info("No user-visible changes detected against the existing policy.")
        return

    title = (
        f"Preview changes before updating ({display.total_change_groups} change groups)"
    )
    with st.expander(title, expanded=True):
        _render_scalar_changes(display.scalar_changes)
        if display.scalar_changes and display.collection_changes:
            st.divider()
        for index, collection_change in enumerate(display.collection_changes):
            if index > 0:
                st.divider()
            _render_collection_change(collection_change)


def _render_duplicate_preview(
    duplicate_info: dict,
    diff_preview: dict | None,
    *,
    incoming_payload: dict[str, Any] | None = None,
    current_payload: dict[str, Any] | None = None,
):
    status = duplicate_info.get("status")
    existing = duplicate_info.get("existing_policy") or {}
    reason = duplicate_info.get("reason") or ""

    if status == "no_match":
        st.success("No existing policy has this policy number. Saving will create a new policy.")
        return
    if status == "missing_policy_number":
        st.warning("Policy number is missing. Add a policy number before saving when possible.")
        return
    if status == "possible_related_policy":
        st.info("No policy-number duplicate found, but an existing policy may be related.")
    if status == "exact_number_carrier_conflict":
        st.warning(
            "Policy number already exists, but key identity fields differ. Review carefully before updating."
        )
    elif status == "exact_policy_match":
        if diff_preview and not diff_preview.get("is_changed"):
            st.success("No changes detected — the extracted document matches the current policy.")
        else:
            st.warning("Policy number already exists. Saving will update the current policy.")

    if existing:
        carrier = _carrier_display(existing.get("carrier_name"), existing.get("underwriter_name"))
        st.caption(
            f"Existing: `{existing.get('policy_number')}` | "
            f"{existing.get('insured_name') or 'Unknown insured'} | "
            f"{carrier or 'Unknown carrier'} | "
            f"{existing.get('effective_date') or '?'} to {existing.get('expiration_date') or '?'}"
        )
    if reason:
        st.caption(reason)

    if status == "possible_related_policy" or not diff_preview:
        return
    changes = diff_preview.get("changes") or []
    if not changes:
        st.info("No field-level changes detected against the existing policy.")
        return
    _render_update_diff_preview(
        changes,
        incoming_payload=incoming_payload,
        current_payload=current_payload or diff_preview.get("current_payload"),
    )
