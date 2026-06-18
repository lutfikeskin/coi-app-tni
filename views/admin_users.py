from __future__ import annotations

import streamlit as st

from core.app_auth import (
    STATUS_DENIED,
    STATUS_PENDING,
    approve_user,
    deny_user,
    list_recent_app_users,
    list_users_by_status,
)
from core.audit import AuditActor, AuditService
from core.database import AppUser


def render_user_approval_section(session, *, admin_email: str) -> None:
    st.markdown("##### User access approvals")
    admin_user = session.query(AppUser).filter(AppUser.email == admin_email.strip().lower()).one_or_none()
    admin_actor = AuditActor(
        admin_user.id if admin_user else None,
        admin_email,
        "admin",
    )

    pending = list_users_by_status(session, STATUS_PENDING)
    if not pending:
        st.caption("No pending users.")
    else:
        for user in pending:
            cols = st.columns([3, 2, 1, 1], vertical_alignment="center")
            cols[0].write(user.email)
            cols[1].caption(user.name or user.domain or "")
            if cols[2].button("Approve", key=f"approve_app_user_{user.id}"):
                previous_status = user.status
                approve_user(session, user_id=user.id, approved_by=admin_email)
                AuditService(session).record(
                    "admin.user_approved",
                    category="users",
                    outcome="success",
                    actor=admin_actor,
                    object_type="app_user",
                    object_id=user.id,
                    metadata={"previous_status": previous_status, "status": "approved"},
                )
                st.success(f"Approved {user.email}.")
                st.rerun()
            if cols[3].button("Deny", key=f"deny_app_user_{user.id}"):
                previous_status = user.status
                deny_user(session, user_id=user.id, denied_by=admin_email)
                AuditService(session).record(
                    "admin.user_denied",
                    category="users",
                    outcome="success",
                    actor=admin_actor,
                    object_type="app_user",
                    object_id=user.id,
                    metadata={"previous_status": previous_status, "status": "denied"},
                )
                st.warning(f"Denied {user.email}.")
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
            for user in list_recent_app_users(session)
            if user.status != STATUS_DENIED or user.email == admin_email
        ]
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        else:
            st.caption("No app users recorded yet.")
