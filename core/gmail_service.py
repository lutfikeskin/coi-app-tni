from __future__ import annotations

import base64
import errno
import socket
import ssl
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from email import policy as email_policy
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote

from sqlalchemy.orm import Session

from core.database import OAuthState

GOOGLE_IDENTITY_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
)
GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
GOOGLE_LOGIN_SCOPES = GOOGLE_IDENTITY_SCOPES
GMAIL_CONNECT_SCOPES = (*GOOGLE_IDENTITY_SCOPES, GMAIL_COMPOSE_SCOPE)
GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS = 60
GMAIL_OAUTH_PURPOSE = "gmail_compose"
GOOGLE_LOGIN_PURPOSE = "google_login"

GMAIL_DRAFT_MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
GMAIL_HTTP_TIMEOUT_SEC = 60
GMAIL_RETRYABLE_HTTP_STATUS = {429, 500, 502, 503, 504}
GMAIL_SESSION_EXPIRED_MESSAGE = "Google session expired. Log out and sign in with Google again."
GMAIL_DRAFT_FAILED_MESSAGE = (
    "Gmail draft creation failed. "
    "Check your connection and try again, or log out and sign in with Google."
)
GMAIL_DRAFT_EMAIL_POLICY = email_policy.SMTP.clone(max_line_length=998)


@dataclass(frozen=True)
class GmailOAuthConfig:
    client_id: str
    client_secret: str
    redirect_uri: str


class GmailDraftError(RuntimeError):
    """Raised when Gmail draft creation cannot complete."""


class GmailDraftAmbiguousError(GmailDraftError):
    """Raised when Gmail may have accepted a create request without replying."""


def build_gmail_draft_compose_url(message_id: str, account_email: str) -> str:
    """Return a Gmail web URL that opens a specific draft in the compose editor."""
    safe_id = (message_id or "").strip()
    if not safe_id:
        raise GmailDraftError("Gmail draft message id is missing.")
    safe_email = (account_email or "").strip().lower()
    if not safe_email:
        raise GmailDraftError("Gmail account email is missing.")
    encoded_email = quote(safe_email, safe="@")
    encoded_id = quote(safe_id, safe="")
    return f"https://mail.google.com/mail/?authuser={encoded_email}#inbox?compose={encoded_id}"


def invalidate_gmail_service_cache(session_state: MutableMapping[str, Any]) -> None:
    """Drop any cached Gmail API client after transport or auth failures."""
    session_state.pop("gmail_api_service_cache", None)


def clear_gmail_draft_session_state(session_state: MutableMapping[str, Any]) -> None:
    """Remove transient Gmail draft navigation state."""
    session_state.pop("pending_gmail_draft_url", None)
    invalidate_gmail_service_cache(session_state)
    for key in list(session_state.keys()):
        if str(key).startswith(
            (
                "gmail_draft_url_",
                "gmail_draft_delivery_",
                "gmail_draft_request_handled_",
                "gmail_draft_error_",
            )
        ):
            session_state.pop(key, None)


def extract_draft_message_id(draft: dict[str, Any]) -> str:
    """Read message.id from a drafts.create API response."""
    message = draft.get("message")
    if not isinstance(message, dict):
        raise GmailDraftError("Gmail draft response did not include a message.")
    message_id = str(message.get("id") or "").strip()
    if not message_id:
        raise GmailDraftError("Gmail draft response did not include a message id.")
    return message_id


def create_draft_body(
    *,
    sender_email: str,
    to: str,
    cc: str = "",
    subject: str,
    body_text: str,
    attachment_bytes: bytes,
    attachment_filename: str,
    operation_uuid: str | None = None,
    message_id_header: str | None = None,
) -> dict[str, dict[str, str]]:
    message = EmailMessage(policy=GMAIL_DRAFT_EMAIL_POLICY)
    message["To"] = to
    if cc:
        message["Cc"] = cc
    message["From"] = sender_email
    message["Subject"] = subject
    if operation_uuid:
        message["X-COI-Operation-ID"] = operation_uuid
    if message_id_header:
        message["Message-ID"] = message_id_header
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
        "id_token": getattr(credentials, "id_token", None),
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


def ensure_gmail_credentials(credentials_info: dict[str, Any]) -> dict[str, Any]:
    """Refresh Google credentials when possible; fail clearly when the session expired."""
    from google.auth.exceptions import GoogleAuthError, RefreshError
    from google.auth.transport.requests import Request

    credentials = credentials_from_dict(credentials_info)
    if credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except RefreshError as exc:
            raise GmailDraftError(GMAIL_SESSION_EXPIRED_MESSAGE) from exc
        except GoogleAuthError as exc:
            raise GmailDraftError(GMAIL_SESSION_EXPIRED_MESSAGE) from exc
        except Exception as exc:
            raise GmailDraftError(GMAIL_SESSION_EXPIRED_MESSAGE) from exc
        refreshed = credentials_to_dict(credentials)
        credentials_info.clear()
        credentials_info.update(refreshed)
        return credentials_info
    if credentials.expired:
        raise GmailDraftError(GMAIL_SESSION_EXPIRED_MESSAGE)
    return credentials_info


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
    scopes: tuple[str, ...] | list[str] | None = None,
    force_consent: bool = False,
) -> tuple[str, str, str | None]:
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        _client_config(config),
        scopes=list(scopes or [GMAIL_COMPOSE_SCOPE]),
        state=state,
    )
    flow.redirect_uri = config.redirect_uri
    authorization_kwargs = {
        "access_type": "offline",
        "include_granted_scopes": "true",
    }
    if force_consent:
        authorization_kwargs["prompt"] = "consent"
    authorization_url, generated_state = flow.authorization_url(**authorization_kwargs)
    return authorization_url, generated_state, getattr(flow, "code_verifier", None)


def exchange_code_for_credentials(
    *,
    config: GmailOAuthConfig,
    code: str,
    state: str,
    code_verifier: str | None = None,
    scopes: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    from google_auth_oauthlib.flow import Flow

    flow = Flow.from_client_config(
        _client_config(config),
        scopes=list(scopes or [GMAIL_COMPOSE_SCOPE]),
        state=state,
        code_verifier=code_verifier,
        autogenerate_code_verifier=False,
    )
    flow.redirect_uri = config.redirect_uri
    try:
        flow.fetch_token(code=code)
    except Warning as exc:
        # oauthlib raises a bare Warning when the granted scope list differs
        # from the requested one. Google echoes `openid email profile` back as
        # both the short aliases and the full userinfo URLs, so the lists never
        # match even when every requested scope was granted. Keep the token in
        # that case; anything actually missing still fails.
        token = getattr(exc, "token", None)
        granted = set(getattr(exc, "new_scope", None) or [])
        requested = set(flow.oauth2session.scope or [])
        if token is None or not requested.issubset(granted):
            raise GmailDraftError(
                "Google did not grant every permission needed for Gmail drafts."
            ) from exc
        flow.oauth2session.token = token
    return credentials_to_dict(flow.credentials)


def verify_google_identity(credentials_info: dict[str, Any], *, client_id: str) -> dict[str, str]:
    from google.auth.transport import requests
    from google.oauth2 import id_token

    raw_id_token = credentials_info.get("id_token")
    if not raw_id_token:
        raise GmailDraftError("Google login did not return an identity token.")

    # google-auth allows no clock skew by default, so a host clock a second
    # behind Google rejects a fresh token as "used too early". Match the
    # leeway the OIDC login path already grants.
    claims = id_token.verify_oauth2_token(
        raw_id_token,
        requests.Request(),
        client_id,
        clock_skew_in_seconds=GOOGLE_ID_TOKEN_CLOCK_SKEW_SECONDS,
    )
    email = str(claims.get("email") or "").strip().lower()
    if not email:
        raise GmailDraftError("Google login did not provide an email address.")
    if claims.get("email_verified") is False:
        raise GmailDraftError("Google login email is not verified.")
    return {
        "email": email,
        "name": str(claims.get("name") or "").strip(),
        "sub": str(claims.get("sub") or "").strip(),
        "iss": str(claims.get("iss") or "").strip(),
    }


def create_oauth_state(
    session: Session,
    *,
    state: str,
    email: str = "",
    purpose: str = GMAIL_OAUTH_PURPOSE,
    redirect_after: str | None = "Create COI",
    code_verifier: str | None = None,
    app_user_id: int | None = None,
    web_session_id: int | None = None,
    ttl_minutes: int = 15,
) -> OAuthState:
    now = datetime.utcnow()
    row = OAuthState(
        state=state,
        email=email.lower().strip(),
        purpose=purpose,
        redirect_after=redirect_after,
        code_verifier=code_verifier,
        app_user_id=app_user_id,
        web_session_id=web_session_id,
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
    email: str | None = None,
    purpose: str = GMAIL_OAUTH_PURPOSE,
    app_user_id: int | None = None,
    web_session_id: int | None = None,
) -> OAuthState:
    query = session.query(OAuthState).filter(
        OAuthState.state == state,
        OAuthState.purpose == purpose,
    )
    if email is not None:
        query = query.filter(OAuthState.email == email.lower().strip())
    if app_user_id is not None:
        query = query.filter(OAuthState.app_user_id == app_user_id)
    if web_session_id is not None:
        query = query.filter(OAuthState.web_session_id == web_session_id)
    row = query.one_or_none()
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


def build_gmail_service(credentials_info: dict[str, Any]):
    """Build an authenticated Gmail API client using bundled discovery data."""
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build

    try:
        credentials = credentials_from_dict(credentials_info)
        http = httplib2.Http(timeout=GMAIL_HTTP_TIMEOUT_SEC)
        authorized_http = AuthorizedHttp(credentials, http=http)
        return build(
            "gmail",
            "v1",
            http=authorized_http,
            cache_discovery=False,
            static_discovery=True,
        )
    except Exception as exc:
        raise GmailDraftError(
            "Gmail client setup failed. Log out and sign in with Google again."
        ) from exc


def _is_transient_gmail_error(exc: BaseException) -> bool:
    from googleapiclient.errors import HttpError

    if isinstance(exc, (BrokenPipeError, ConnectionError, TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) in {
        errno.EPIPE,
        errno.ECONNRESET,
        errno.ETIMEDOUT,
    }:
        return True
    if isinstance(exc, ssl.SSLError):
        return True
    if isinstance(exc, HttpError):
        status = getattr(getattr(exc, "resp", None), "status", None)
        return status in GMAIL_RETRYABLE_HTTP_STATUS
    return False


def _execute_gmail_draft_create(service, draft_body: dict[str, Any]) -> dict[str, Any]:
    return service.users().drafts().create(userId="me", body=draft_body).execute()


def coi_operation_message_id(operation_uuid: str) -> str:
    safe_uuid = (operation_uuid or "").strip().lower()
    if not safe_uuid or any(ch not in "0123456789abcdef-" for ch in safe_uuid):
        raise GmailDraftError("COI draft operation id is invalid.")
    return f"<coi-{safe_uuid}@insurance-doc-platform.local>"


def find_gmail_draft_by_message_id(service, message_id_header: str) -> dict[str, Any] | None:
    """Find a previously created draft using its deterministic RFC 822 Message-ID."""
    response = (
        service.users()
        .drafts()
        .list(userId="me", q=f"rfc822msgid:{message_id_header}", maxResults=10)
        .execute()
    )
    drafts = response.get("drafts") or []
    return drafts[0] if drafts else None


def create_gmail_draft(
    *,
    credentials_info: dict[str, Any],
    sender_email: str,
    to: str,
    cc: str = "",
    subject: str,
    body_text: str,
    attachment_bytes: bytes,
    attachment_filename: str,
    operation_uuid: str,
    check_existing: bool = True,
    service=None,
) -> dict[str, Any]:
    if len(attachment_bytes) > GMAIL_DRAFT_MAX_ATTACHMENT_BYTES:
        raise GmailDraftError(
            "COI PDF is too large to email through Gmail. Download the PDF and attach it manually."
        )

    ensure_gmail_credentials(credentials_info)
    message_id_header = coi_operation_message_id(operation_uuid)
    draft_body = create_draft_body(
        sender_email=sender_email,
        to=to,
        cc=cc,
        subject=subject,
        body_text=body_text,
        attachment_bytes=attachment_bytes,
        attachment_filename=attachment_filename,
        operation_uuid=operation_uuid,
        message_id_header=message_id_header,
    )
    active_service = service or build_gmail_service(credentials_info)
    try:
        if check_existing:
            existing = find_gmail_draft_by_message_id(active_service, message_id_header)
            if existing:
                return existing
        return _execute_gmail_draft_create(active_service, draft_body)
    except GmailDraftError:
        raise
    except Exception as exc:
        if _is_transient_gmail_error(exc):
            raise GmailDraftAmbiguousError(
                "Gmail may have created this draft, but the response was interrupted. "
                "Use Reconcile before creating a replacement."
            ) from exc
        raise GmailDraftError(GMAIL_DRAFT_FAILED_MESSAGE) from exc
