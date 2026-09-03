"""Shared safe Gmail connection status view model."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from core.application.context import RequestContext
from core.platform.runtime import AppRuntime
from web.settings import WebSettings


@dataclass(frozen=True)
class GmailStatusView:
    configured: bool
    state: str
    label: str
    authorized_email: str | None = None
    connect_allowed: bool = False
    disconnect_allowed: bool = False


def load_gmail_status(
    runtime: AppRuntime,
    settings: WebSettings,
    context: RequestContext,
    *,
    session: Session | None = None,
) -> GmailStatusView:
    config = settings.gmail_oauth_config
    if config is None:
        return GmailStatusView(False, "unconfigured", "Gmail not configured")
    if context.user_id is None:
        return GmailStatusView(True, "disconnected", "Gmail disconnected")

    def load(active_session: Session) -> GmailStatusView:
        user = runtime.auth_workflow(active_session).current_user(context.user_id)
        if user is None:
            return GmailStatusView(True, "unavailable", "Gmail status unavailable")
        subject = str(user.google_subject or "")
        if not subject:
            return GmailStatusView(
                True,
                "identity_unavailable",
                "Gmail requires Google application sign-in",
            )
        status = runtime.gmail_credentials(
            active_session,
            encryption_key=settings.gmail_token_encryption_key,
            oauth_config=config,
        ).get_status(
            context.user_id,
            expected_email=str(user.email),
            expected_subject=subject,
        )
        if status.connected:
            return GmailStatusView(
                True,
                "connected",
                f"Connected as {status.authorized_email}",
                authorized_email=status.authorized_email,
                connect_allowed=True,
                disconnect_allowed=True,
            )
        if status.invalid_reason:
            return GmailStatusView(
                True,
                "invalid",
                "Gmail authorization needs attention",
                authorized_email=status.authorized_email or None,
                connect_allowed=True,
            )
        return GmailStatusView(
            True,
            "disconnected",
            "Gmail disconnected",
            connect_allowed=True,
        )

    try:
        if session is not None:
            return load(session)
        with runtime.unit_of_work() as uow:
            return load(uow.session)
    except Exception:
        return GmailStatusView(True, "unavailable", "Gmail status unavailable")
