# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import streamlit as st


def render_user_approval_section(admin_service, *, admin_email: str) -> None:
    st.markdown("##### User access approvals")
    overview = admin_service.user_approval_overview(admin_email)

    if not overview.pending:
        st.caption("No pending users.")
    else:
        for user in overview.pending:
            cols = st.columns([3, 2, 1, 1], vertical_alignment="center")
            cols[0].write(user.email)
            cols[1].caption(user.name or user.domain or "")
            if cols[2].button("Approve", key=f"approve_app_user_{user.id}"):
                result = admin_service.approve_app_user(user.id, admin_email)
                st.success(result.message)
                st.rerun()
            if cols[3].button("Deny", key=f"deny_app_user_{user.id}"):
                result = admin_service.deny_app_user(user.id, admin_email)
                st.warning(result.message)
                st.rerun()

    with st.expander("Recent app users", expanded=False):
        rows = [
            {
                "Email": user.email,
                "Name": user.name or "",
                "Domain": user.domain or "",
                "Role": user.role,
                "Status": user.status,
                "Last seen": user.last_seen_at,
            }
            for user in overview.recent
        ]
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        else:
            st.caption("No app users recorded yet.")
