# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from core.audit import current_audit_actor


def _record_export(app_runtime) -> None:
    with app_runtime.session_scope() as session:
        app_runtime.audit(session).record_export(
            actor=current_audit_actor(st.session_state),
            source="audit_page",
        )


def page_audit_log(app_runtime) -> None:
    if not st.session_state.get("current_app_user_is_admin"):
        st.error("Admin access is required for the audit log.")
        return

    st.title("User Audit Log")
    st.caption("Append-only record of critical authenticated actions. Sensitive business values are excluded.")
    with app_runtime.session_scope() as session:
        service = app_runtime.audit(session)
        options = service.filter_options()

        date_col, user_col, action_col = st.columns(3)
        date_range = date_col.date_input(
            "Date range",
            value=(date.today() - timedelta(days=30), date.today()),
            key="audit_date_range",
        )
        user_value = user_col.selectbox("User", ["All"] + options.users, key="audit_user_filter")
        action_value = action_col.selectbox("Action", ["All"] + options.actions, key="audit_action_filter")

        cat_col, outcome_col, object_col = st.columns(3)
        category_value = cat_col.selectbox("Category", ["All"] + options.categories, key="audit_category_filter")
        outcome_value = outcome_col.selectbox("Outcome", ["All"] + options.outcomes, key="audit_outcome_filter")
        object_value = object_col.selectbox("Object", ["All"] + options.object_types, key="audit_object_filter")

        if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
            start_date, end_date = date_range
        else:
            start_date = end_date = date_range
        filters = {
            "start_date": start_date,
            "end_date": end_date,
            "actor_email": None if user_value == "All" else user_value,
            "action": None if action_value == "All" else action_value,
            "category": None if category_value == "All" else category_value,
            "outcome": None if outcome_value == "All" else outcome_value,
            "object_type": None if object_value == "All" else object_value,
        }

        page_size = 100
        page = int(st.session_state.get("audit_page", 1))
        rows, total = service.query(page=page, per_page=page_size, **filters)
        total_pages = max(1, math.ceil(total / page_size))
        if page > total_pages:
            page = total_pages
            st.session_state["audit_page"] = page
            rows, total = service.query(page=page, per_page=page_size, **filters)

        st.write(f"{total:,} matching events")
        data = [
            {
                "Time (UTC)": row.timestamp,
                "User": row.actor_email or "system",
                "Action": row.action,
                "Category": row.category,
                "Outcome": row.outcome,
                "Object": f"{row.object_type or ''}:{row.object_id or ''}".strip(":"),
                "Correlation": row.correlation_id or "",
                "Metadata": row.metadata_json or {},
            }
            for row in rows
        ]
        st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")

        prev_col, page_col, next_col, export_col = st.columns([1, 2, 1, 2])
        if prev_col.button("Previous", disabled=page <= 1, key="audit_prev"):
            st.session_state["audit_page"] = page - 1
            st.rerun()
        page_col.caption(f"Page {page} of {total_pages}")
        if next_col.button("Next", disabled=page >= total_pages, key="audit_next"):
            st.session_state["audit_page"] = page + 1
            st.rerun()
        export_col.download_button(
            "Export sanitized CSV",
            data=service.export_sanitized(**filters),
            file_name="user_audit_log.csv",
            mime="text/csv",
            on_click=_record_export,
            args=(app_runtime,),
            key="audit_export_csv",
        )
