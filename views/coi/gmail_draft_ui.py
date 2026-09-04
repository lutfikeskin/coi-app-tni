"""Create COI Gmail/draft UI helpers and service bundle."""

# Streamlit UI (pre-HTMX-migration) — new UI work goes in web/presenters +
# web/templates; do not extend this module.

from __future__ import annotations

import os
from dataclasses import dataclass

import streamlit as st

from core.audit import AuditActor, current_audit_actor
from core.application.auth_workflow import AuthWorkflowService, GmailOAuthConfig
from core.database import get_session
from core.gmail_credentials import GmailAuthorizationRequired, GmailCredentialError
from core.platform.runtime import AppRuntime


@dataclass(frozen=True)
class CreateCOIServices:
    app_runtime: AppRuntime
    oauth_config: GmailOAuthConfig | None
    encryption_key: str
    actor: AuditActor | None

    def gmail_credentials(self, session):
        return self.app_runtime.gmail_credentials(
            session,
            oauth_config=self.oauth_config,
            encryption_key=self.encryption_key,
        )

    def draft_operations(self, session):
        return self.app_runtime.coi_draft_operations(session)

    def build_gmail_connect_url(
        self,
        session,
        *,
        app_user_email: str,
        force_consent: bool,
    ) -> str:
        return self.app_runtime.auth_workflow(session).build_gmail_connect_url(
            gmail_config=self.oauth_config,
            app_user_email=app_user_email,
            force_consent=force_consent,
            redirect_after="Create COI",
        )

    def disconnect_gmail(self, session, *, app_user_id: int) -> bool:
        return self.app_runtime.auth_workflow(session).disconnect_gmail(
            app_user_id=app_user_id,
            encryption_key=self.encryption_key,
            oauth_config=self.oauth_config,
            actor=self.actor,
        )

    def backup(self, session):
        return self.app_runtime.backup(session, actor=self.actor)

    def invalidate_gmail_cache(self, session_state) -> None:
        AuthWorkflowService.invalidate_gmail_cache(session_state)


def create_coi_services(
    app_runtime: AppRuntime,
    session_state,
    *,
    oauth_config: GmailOAuthConfig | None,
    encryption_key: str,
) -> CreateCOIServices:
    return CreateCOIServices(
        app_runtime=app_runtime,
        oauth_config=oauth_config,
        encryption_key=encryption_key,
        actor=current_audit_actor(session_state),
    )


def _secret_value(name: str) -> str:
    try:
        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def gmail_runtime_config():
    return (
        st.session_state.get("_gmail_oauth_config"),
        _secret_value("GMAIL_TOKEN_ENCRYPTION_KEY")
        or os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY", "").strip(),
    )


def create_coi_services_from_streamlit(app_runtime: AppRuntime) -> CreateCOIServices:
    oauth_config, encryption_key = gmail_runtime_config()
    return create_coi_services(
        app_runtime,
        st.session_state,
        oauth_config=oauth_config,
        encryption_key=encryption_key,
    )


def gmail_credentials_for_current_user(backend: CreateCOIServices) -> dict | None:
    current_email = st.session_state.get("current_app_user_email")
    if not current_email:
        return None
    if st.session_state.get("gmail_authorized_email") != current_email:
        st.session_state.pop("gmail_credentials", None)
    credentials = st.session_state.get("gmail_credentials")
    if isinstance(credentials, dict) and credentials.get("token"):
        return credentials
    current_user = st.session_state.get("current_app_user") or {}
    if not current_user.get("id") or backend.oauth_config is None or not backend.encryption_key:
        return None
    session = get_session(st.session_state.db_engine)
    try:
        credentials_service = backend.gmail_credentials(session)
        credentials = credentials_service.get_credentials(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        status = credentials_service.get_status(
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


def gmail_connect_url(
    backend: CreateCOIServices,
    *,
    force_consent: bool = True,
) -> str | None:
    current_user = st.session_state.get("current_app_user") or {}
    if backend.oauth_config is None or not current_user.get("id"):
        return None
    cache_key = f"gmail_connect_url_{current_user['id']}"
    cached = st.session_state.get(cache_key)
    if cached:
        return str(cached)
    session = get_session(st.session_state.db_engine)
    try:
        url = backend.build_gmail_connect_url(
            session,
            app_user_email=str(current_user.get("email") or ""),
            force_consent=force_consent,
        )
        st.session_state[cache_key] = url
        return url
    finally:
        session.close()


def disconnect_gmail_account(
    *,
    backend: CreateCOIServices,
    session,
    user_id: int,
) -> None:
    backend.disconnect_gmail(session, app_user_id=user_id)
    st.session_state.pop("gmail_credentials", None)
    st.session_state.pop("gmail_authorized_email", None)
    st.session_state.pop(f"gmail_connect_url_{user_id}", None)
    backend.invalidate_gmail_cache(st.session_state)
    st.rerun()


def render_gmail_connect_prompt(backend: CreateCOIServices) -> None:
    """Show connect/reconnect UI on Create COI when Gmail is not ready."""

    current_user = st.session_state.get("current_app_user") or {}
    if not current_user.get("id") or backend.oauth_config is None:
        return
    if not backend.encryption_key:
        st.warning("Gmail drafts are unavailable until GMAIL_TOKEN_ENCRYPTION_KEY is configured.")
        return
    session = get_session(st.session_state.db_engine)
    try:
        credentials_service = backend.gmail_credentials(session)
        status = credentials_service.get_status(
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
                backend.invalidate_gmail_cache(st.session_state)
                st.rerun()
            return
        if status.invalid_reason:
            st.warning("Gmail authorization needs to be renewed.")
        url = gmail_connect_url(backend, force_consent=True)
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


def render_gmail_sidebar_section(app_runtime) -> None:
    """Sidebar Gmail account controls when compose access is connected."""
    current_user = st.session_state.get("current_app_user") or {}
    backend = create_coi_services_from_streamlit(app_runtime)
    if not current_user.get("id") or backend.oauth_config is None or not backend.encryption_key:
        return
    session = get_session(st.session_state.db_engine)
    try:
        credentials_service = backend.gmail_credentials(session)
        status = credentials_service.get_status(
            int(current_user["id"]),
            expected_email=str(current_user.get("email") or ""),
            expected_subject=str(current_user.get("google_subject") or ""),
        )
        if not status.connected:
            return
        with st.expander("Gmail account", expanded=False):
            st.caption(status.authorized_email or "Connected")
            if st.button("Disconnect Gmail", key="sidebar_disconnect_gmail"):
                disconnect_gmail_account(
                    backend=backend,
                    session=session,
                    user_id=int(current_user["id"]),
                )
    finally:
        session.close()
