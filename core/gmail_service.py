from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any

from sqlalchemy.orm import Session

from core.database import OAuthState

GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
GMAIL_DRAFTS_URL = "https://mail.google.com/mail/u/0/#drafts"
GMAIL_OAUTH_PURPOSE = "gmail_compose"


@dataclass(frozen=True)
class GmailOAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str


class GmailDraftError(RuntimeError):
    """Raised when Gmail draft creation cannot complete."""


def create_draft_body(
    *,
    sender_email: str,
    to: str,
    subject: str,
    body_text: str,
    attachment_bytes: bytes,
    attachment_filename: str,
) -> dict[str, dict[str, str]]:
    message = EmailMessage()
    message["To"] = to
    message["From"] = sender_email
    message["Subject"] = subject
    message.set_content(body_text)
    message.add_attachment(
        attachment_bytes,
        maintype="application",
        subtype="pdf",
        filename=attachment_filename,
    )
    encoded = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    return {"message": {"raw": encoded}}


def credentials_to_dict(credentials: Any) -> dict[str, Any]:
    return {
        "token": credentials.token,
        "refresh_token": credentials.refresh_token,
        "token_uri": credentials.token_uri,
        "client_id": credentials.client_id,
        "client_secret": credentials.client_secret,
        "scopes": list(credentials.scopes or []),
    }


def credentials_from_dict(data: dict[str, Any]):
    from google.oauth2.credentials import Credentials

    return Credentials(
        token=data.get("token"),
        refresh_token=data.get("refresh_token"),
        token_uri=data.get("token_uri"),
        client_id=data.get("client_id"),
        client_secret=data.get("client_secret"),
        scopes=data.get("scopes"),
    )


def _client_config(config: GmailOAuthConfig) -> dict[str, Any]:
    return {
        "web": {
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [config.redirect_uri],
        }
    }


def build_authorization_url(
    *,
    config: GmailOAuthConfig,
    state: str | None = None,
) -> tuple[str, str]:
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        _client_config(config),
        scopes=[GMAIL_COMPOSE_SCOPE],
        state=state,
    )
    flow.redirect_uri = config.redirect_uri
    authorization_url, generated_state = flow.authorization_url(
        access_type="online",
        include_granted_scopes="true",
        prompt="consent",
    )
    return authorization_url, generated_state


def exchange_code_for_credentials(
    *,
    config: GmailOAuthConfig,
    code: str,
    state: str,
) -> dict[str, Any]:
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        _client_config(config),
        scopes=[GMAIL_COMPOSE_SCOPE],
        state=state,
    )
    flow.redirect_uri = config.redirect_uri
    flow.fetch_token(code=code)
    return credentials_to_dict(flow.credentials)


def create_oauth_state(
    session: Session,
    *,
    state: str,
    email: str,
    purpose: str = GMAIL_OAUTH_PURPOSE,
    redirect_after: str | None = "Create COI",
    ttl_minutes: int = 15,
) -> OAuthState:
    now = datetime.utcnow()
    row = OAuthState(
        state=state,
        email=email.lower().strip(),
        purpose=purpose,
        redirect_after=redirect_after,
        created_at=now,
        expires_at=now + timedelta(minutes=ttl_minutes),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def consume_oauth_state(
    session: Session,
    *,
    state: str,
    email: str,
    purpose: str = GMAIL_OAUTH_PURPOSE,
) -> OAuthState:
    row = (
        session.query(OAuthState)
        .filter(
            OAuthState.state == state,
            OAuthState.email == email.lower().strip(),
            OAuthState.purpose == purpose,
        )
        .one_or_none()
    )
    now = datetime.utcnow()
    if row is None:
        raise GmailDraftError("Gmail authorization state was not recognized.")
    if row.consumed_at is not None:
        raise GmailDraftError("Gmail authorization state was already used.")
    if row.expires_at < now:
        raise GmailDraftError("Gmail authorization state expired. Try connecting Gmail again.")
    row.consumed_at = now
    session.commit()
    session.refresh(row)
    return row


def create_gmail_draft(
    *,
    credentials_info: dict[str, Any],
    sender_email: str,
    to: str,
    subject: str,
    body_text: str,
    attachment_bytes: bytes,
    attachment_filename: str,
) -> dict[str, Any]:
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    credentials = credentials_from_dict(credentials_info)
    draft_body = create_draft_body(
        sender_email=sender_email,
        to=to,
        subject=subject,
        body_text=body_text,
        attachment_bytes=attachment_bytes,
        attachment_filename=attachment_filename,
    )
    try:
        service = build("gmail", "v1", credentials=credentials)
        return service.users().drafts().create(userId="me", body=draft_body).execute()
    except HttpError as exc:
        raise GmailDraftError(f"Gmail draft creation failed: {exc}") from exc
