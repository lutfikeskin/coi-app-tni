"""Duplicate-policy preview UI for Process Policies review."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from views.process_policies_review import _carrier_display


def _stringify_diff_value(value):
    if isinstance(value, (list, tuple)):
        return json.dumps(value, default=str)
    if value is None:
        return ""
    return str(value)


def _render_duplicate_preview(duplicate_info: dict, diff_preview: dict | None):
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
    with st.expander(f"Preview changes before updating ({len(changes)} change groups)", expanded=False):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "field": c.get("field"),
                        "existing": _stringify_diff_value(c.get("old_value")),
                        "incoming": _stringify_diff_value(c.get("new_value")),
                    }
                    for c in changes
                ]
            ),
            hide_index=True,
            width='stretch',
        )
