"""Read-only Gmail authorization for the shared mailbox inbox triage watches.

The grant belongs to the mailbox (sales@), not to the admin who connected it:
whoever signs in during Connect must sign in as that mailbox. The refresh token
is encrypted with ``GMAIL_TOKEN_ENCRYPTION_KEY`` like personal Gmail grants.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests
from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from sqlalchemy.orm import Session

from core.audit import AuditActor, AuditService
from core.gmail_service import (
    GMAIL_READONLY_SCOPE,
    INBOX_TRIAGE_CONNECT_SCOPES,
    INBOX_TRIAGE_OAUTH_PURPOSE,
    GmailOAuthConfig,
    build_authorization_url,
    consume_oauth_state,
    create_oauth_state,
    credentials_from_dict,
    exchange_code_for_credentials,
    verify_google_identity,
)
from core.inbox_triage_models import InboxMailboxCredential

from .contracts import InboxProviderError

GOOGLE_TOKEN_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"


class MailboxAuthorizationError(RuntimeError):
    """Connecting the mailbox failed. ``code`` is safe to show; details are not."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class MailboxStatus:
    mailbox: str
    connected: bool = False
    connected_at: datetime | None = None
    last_polled_at: datetime | None = None
    last_poll_status: str = ""
    invalid_reason: str = ""


class MailboxCredentialStore:
    def __init__(
        self,
        session: Session,
        *,
        encryption_key: str,
        client_id: str,
        client_secret: str,
        tenant_id: int = 1,
    ) -> None:
        self.session = session
        self.client_id = client_id
        self.client_secret = client_secret
        self.tenant_id = tenant_id
        try:
            self._fernet = Fernet(encryption_key.strip().encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise MailboxAuthorizationError("encryption_not_configured") from exc

    def _row(self, mailbox: str) -> InboxMailboxCredential | None:
        return (
            self.session.query(InboxMailboxCredential)
            .filter(
                InboxMailboxCredential.tenant_id == self.tenant_id,
                InboxMailboxCredential.mailbox_email == mailbox.strip().lower(),
            )
            .one_or_none()
        )

    def status(self, mailbox: str) -> MailboxStatus:
        row = self._row(mailbox) if mailbox else None
        if row is None:
            return MailboxStatus(mailbox=mailbox)
        return MailboxStatus(
            mailbox=row.mailbox_email,
            connected=row.invalidated_at is None,
            connected_at=row.updated_at,
            last_polled_at=row.last_polled_at,
            last_poll_status=row.last_poll_status or "",
            invalid_reason=row.invalid_reason or "",
        )

    def store(
        self,
        *,
        mailbox: str,
        identity: dict[str, str],
        credentials_info: dict[str, Any],
        connected_by_user_id: int | None,
    ) -> InboxMailboxCredential:
        mailbox = mailbox.strip().lower()
        if str(identity.get("email") or "").strip().lower() != mailbox:
            raise MailboxAuthorizationError("wrong_account")
        if GMAIL_READONLY_SCOPE not in set(credentials_info.get("scopes") or []):
            raise MailboxAuthorizationError("scope_missing")
        row = self._row(mailbox)
        refresh_token = str(credentials_info.get("refresh_token") or "").strip()
        if not refresh_token and row is not None:
            refresh_token = self._decrypt(row)
        if not refresh_token:
            raise MailboxAuthorizationError("no_refresh_token")
        now = datetime.utcnow()
        if row is None:
            row = InboxMailboxCredential(
                tenant_id=self.tenant_id, mailbox_email=mailbox, created_at=now
            )
            self.session.add(row)
        row.google_subject = str(identity.get("sub") or "").strip()
        row.encrypted_refresh_token = self._fernet.encrypt(refresh_token.encode("utf-8"))
        row.granted_scopes = sorted(set(credentials_info.get("scopes") or []))
        row.connected_by_user_id = connected_by_user_id
        row.updated_at = now
        row.invalidated_at = None
        row.invalid_reason = None
        self.session.flush()
        return row

    def access_credentials(self, mailbox: str) -> dict[str, Any]:
        """Return fresh credentials for the Gmail API. Ends the read transaction first."""

        row = self._row(mailbox)
        if row is None or row.invalidated_at is not None:
            raise InboxProviderError("mailbox_not_connected")
        credentials_info = {
            "token": None,
            "refresh_token": self._decrypt(row),
            "token_uri": GOOGLE_TOKEN_URI,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scopes": list(row.granted_scopes or [GMAIL_READONLY_SCOPE]),
        }
        # No transaction stays open across the Google HTTP call.
        self.session.commit()
        credentials = credentials_from_dict(credentials_info)
        try:
            credentials.refresh(Request())
        except RefreshError as exc:
            message = str(exc).lower()
            if "invalid_grant" in message or "revoked" in message:
                self.invalidate(mailbox, reason="invalid_grant")
                raise InboxProviderError("mailbox_authorization_revoked") from exc
            raise InboxProviderError("mailbox_refresh_failed") from exc
        except Exception as exc:
            raise InboxProviderError("mailbox_refresh_failed") from exc
        return {**credentials_info, "token": credentials.token}

    def record_poll(self, mailbox: str, status: str) -> None:
        row = self._row(mailbox)
        if row is None:
            return
        row.last_polled_at = datetime.utcnow()
        row.last_poll_status = status[:32]
        self.session.commit()

    def invalidate(self, mailbox: str, *, reason: str) -> None:
        row = self._row(mailbox)
        if row is None:
            return
        row.invalidated_at = datetime.utcnow()
        row.invalid_reason = reason[:255]
        row.updated_at = datetime.utcnow()
        self.session.commit()

    def disconnect(self, mailbox: str) -> bool:
        """Revoke the grant at Google (best effort) and delete it here."""

        row = self._row(mailbox)
        if row is None:
            return True
        revoked = False
        try:
            response = requests.post(
                GOOGLE_TOKEN_REVOKE_URL,
                data={"token": self._decrypt(row)},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=10,
            )
            revoked = response.status_code in {200, 400}
        except Exception:
            revoked = False
        finally:
            self.session.delete(row)
            self.session.flush()
        return revoked

    def _decrypt(self, row: InboxMailboxCredential) -> str:
        try:
            return self._fernet.decrypt(row.encrypted_refresh_token).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise InboxProviderError("mailbox_credential_unreadable") from exc


class MailboxConnectionService:
    """Connect and disconnect flows for the admin page. The caller commits."""

    def __init__(self, session: Session, *, encryption_key: str, tenant_id: int = 1) -> None:
        self.session = session
        self.encryption_key = encryption_key
        self.tenant_id = tenant_id
        self.audit = AuditService(session)

    def _store(self, config: GmailOAuthConfig) -> MailboxCredentialStore:
        return MailboxCredentialStore(
            self.session,
            encryption_key=self.encryption_key,
            client_id=config.client_id,
            client_secret=config.client_secret,
            tenant_id=self.tenant_id,
        )

    def build_connect_url(
        self,
        *,
        config: GmailOAuthConfig,
        mailbox: str,
        app_user_id: int,
        web_session_id: int | None,
    ) -> str:
        authorization_url, generated_state, code_verifier = build_authorization_url(
            config=config,
            scopes=INBOX_TRIAGE_CONNECT_SCOPES,
            force_consent=True,
            login_hint=mailbox,
        )
        create_oauth_state(
            self.session,
            state=generated_state,
            email=mailbox,
            purpose=INBOX_TRIAGE_OAUTH_PURPOSE,
            redirect_after="/admin/inbox-triage",
            code_verifier=code_verifier,
            app_user_id=app_user_id,
            web_session_id=web_session_id,
            ttl_minutes=15,
        )
        return authorization_url

    def complete(
        self,
        *,
        config: GmailOAuthConfig,
        mailbox: str,
        code: str,
        state: str,
        app_user_id: int,
        web_session_id: int | None,
        actor: AuditActor | None,
    ) -> None:
        try:
            oauth_state = consume_oauth_state(
                self.session,
                state=state,
                email=mailbox,
                purpose=INBOX_TRIAGE_OAUTH_PURPOSE,
                app_user_id=app_user_id,
                web_session_id=web_session_id,
            )
            credentials = exchange_code_for_credentials(
                config=config,
                code=code,
                state=state,
                code_verifier=oauth_state.code_verifier,
                scopes=INBOX_TRIAGE_CONNECT_SCOPES,
            )
            identity = verify_google_identity(credentials, client_id=config.client_id)
        except MailboxAuthorizationError:
            raise
        except Exception as exc:
            raise MailboxAuthorizationError("callback_failed") from exc
        self._store(config).store(
            mailbox=mailbox,
            identity=identity,
            credentials_info=credentials,
            connected_by_user_id=app_user_id,
        )
        self.audit.record(
            "inbox_triage.mailbox_connect",
            category="authentication",
            outcome="success",
            actor=actor,
            object_type="inbox_mailbox",
            object_id=mailbox,
            metadata={"provider": "google", "scope": "gmail.readonly"},
            commit=False,
        )

    def disconnect(
        self, *, config: GmailOAuthConfig, mailbox: str, actor: AuditActor | None
    ) -> bool:
        revoked = self._store(config).disconnect(mailbox)
        self.audit.record(
            "inbox_triage.mailbox_disconnect",
            category="authentication",
            outcome="success" if revoked else "partial_success",
            actor=actor,
            object_type="inbox_mailbox",
            object_id=mailbox,
            metadata={"provider": "google"},
            commit=False,
        )
        return revoked

    def record_failure(self, *, mailbox: str, reason_code: str, actor: AuditActor | None) -> None:
        self.audit.record(
            "inbox_triage.mailbox_connect",
            category="authentication",
            outcome="failure",
            actor=actor,
            object_type="inbox_mailbox",
            object_id=mailbox,
            metadata={"provider": "google", "reason_code": reason_code},
            commit=False,
        )
