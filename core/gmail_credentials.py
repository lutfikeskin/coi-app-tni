from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import requests
from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from sqlalchemy.orm import Session

from core.database import GmailOAuthCredential
from core.gmail_service import (
    GMAIL_COMPOSE_SCOPE,
    GmailDraftError,
    GmailOAuthConfig,
    credentials_from_dict,
    credentials_to_dict,
)

GOOGLE_TOKEN_REVOKE_URL = "https://oauth2.googleapis.com/revoke"

_ACCESS_TOKEN_SKEW = timedelta(minutes=5)
# (app_user_id, sha256(refresh_token)) -> (access_token, expiry_utc_naive)
_ACCESS_TOKENS: dict[tuple[int, str], tuple[str, datetime]] = {}


def _access_token_key(app_user_id: int, refresh_token: str) -> tuple[int, str]:
    return (app_user_id, hashlib.sha256(refresh_token.encode("utf-8")).hexdigest())


def forget_access_token(app_user_id: int | None) -> None:
    """Drop cached access tokens for one app user after revocation or failures."""
    for key in list(_ACCESS_TOKENS):
        if key[0] == app_user_id:
            _ACCESS_TOKENS.pop(key, None)


class GmailCredentialError(GmailDraftError):
    """Raised when durable Gmail authorization cannot be used safely."""


class GmailAuthorizationRequired(GmailCredentialError):
    """Raised only when Google authorization is absent or definitely invalid."""


@dataclass(frozen=True)
class GmailConnectionStatus:
    connected: bool
    authorized_email: str = ""
    invalid_reason: str = ""


class GmailCredentialService:
    def __init__(
        self,
        session: Session,
        *,
        encryption_key: str,
        oauth_config: GmailOAuthConfig,
    ) -> None:
        self.session = session
        self.oauth_config = oauth_config
        try:
            self._fernet = Fernet(encryption_key.strip().encode("ascii"))
        except (ValueError, TypeError) as exc:
            raise GmailCredentialError(
                "Gmail credential encryption is not configured correctly."
            ) from exc

    def _row(self, app_user_id: int) -> GmailOAuthCredential | None:
        return (
            self.session.query(GmailOAuthCredential)
            .filter(GmailOAuthCredential.app_user_id == app_user_id)
            .one_or_none()
        )

    def _decrypt(self, row: GmailOAuthCredential) -> str:
        try:
            return self._fernet.decrypt(row.encrypted_refresh_token).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise GmailCredentialError(
                "Stored Gmail authorization cannot be decrypted. Reconnect Gmail."
            ) from exc

    def get_status(
        self,
        app_user_id: int,
        *,
        expected_email: str | None = None,
        expected_subject: str | None = None,
    ) -> GmailConnectionStatus:
        row = self._row(app_user_id)
        if row is None:
            return GmailConnectionStatus(False)
        identity_mismatch = (
            expected_email is not None and row.authorized_email != expected_email.strip().lower()
        ) or (expected_subject is not None and row.google_subject != expected_subject.strip())
        return GmailConnectionStatus(
            connected=row.invalidated_at is None and not identity_mismatch,
            authorized_email=row.authorized_email,
            invalid_reason=("identity_mismatch" if identity_mismatch else row.invalid_reason or ""),
        )

    def store_authorization(
        self,
        *,
        app_user_id: int,
        expected_email: str,
        expected_subject: str,
        credentials_info: dict[str, Any],
        identity: dict[str, str],
    ) -> GmailOAuthCredential:
        expected_email = expected_email.strip().lower()
        authorized_email = str(identity.get("email") or "").strip().lower()
        authorized_subject = str(identity.get("sub") or "").strip()
        if authorized_email != expected_email or authorized_subject != expected_subject:
            raise GmailAuthorizationRequired(
                "Connect the same Google account that is signed into the app."
            )

        row = self._row(app_user_id)
        refresh_token = str(credentials_info.get("refresh_token") or "").strip()
        if not refresh_token and row is not None:
            refresh_token = self._decrypt(row)
        if not refresh_token:
            raise GmailAuthorizationRequired(
                "Google did not provide durable Gmail access. Reconnect Gmail and approve access."
            )

        now = datetime.utcnow()
        if row is None:
            row = GmailOAuthCredential(
                app_user_id=app_user_id,
                created_at=now,
            )
            self.session.add(row)
        row.authorized_email = authorized_email
        row.google_subject = authorized_subject
        row.encrypted_refresh_token = self._fernet.encrypt(refresh_token.encode("utf-8"))
        row.granted_scopes = sorted(set(credentials_info.get("scopes") or [GMAIL_COMPOSE_SCOPE]))
        row.updated_at = now
        row.last_refreshed_at = now
        row.invalidated_at = None
        row.invalid_reason = None
        self.session.commit()
        self.session.refresh(row)
        return row

    def get_credentials(
        self,
        app_user_id: int,
        *,
        expected_email: str | None = None,
        expected_subject: str | None = None,
    ) -> dict[str, Any]:
        row = self._row(app_user_id)
        if row is None or row.invalidated_at is not None:
            raise GmailAuthorizationRequired("Connect Gmail to create Gmail drafts.")
        status = self.get_status(
            app_user_id,
            expected_email=expected_email,
            expected_subject=expected_subject,
        )
        if not status.connected:
            raise GmailAuthorizationRequired(
                "Reconnect Gmail with the same Google account used to sign into the app."
            )
        refresh_token = self._decrypt(row)
        credentials_info = {
            "token": None,
            "refresh_token": refresh_token,
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": self.oauth_config.client_id,
            "client_secret": self.oauth_config.client_secret,
            "scopes": list(row.granted_scopes or [GMAIL_COMPOSE_SCOPE]),
        }
        cached = _ACCESS_TOKENS.get(_access_token_key(app_user_id, refresh_token))
        if cached is not None:
            token, expiry = cached
            if expiry - _ACCESS_TOKEN_SKEW > datetime.utcnow():
                return {**credentials_info, "token": token}
        # End the read transaction before the Google HTTP call.
        self.session.commit()
        return self.refresh_credentials(app_user_id, credentials_info=credentials_info)

    def refresh_credentials(
        self,
        app_user_id: int,
        *,
        credentials_info: dict[str, Any],
    ) -> dict[str, Any]:
        credentials = credentials_from_dict(credentials_info)
        try:
            credentials.refresh(Request())
        except RefreshError as exc:
            message = str(exc).lower()
            if "invalid_grant" in message or "revoked" in message:
                self.invalidate(app_user_id, reason="invalid_grant")
                raise GmailAuthorizationRequired(
                    "Gmail authorization expired or was revoked. Reconnect Gmail."
                ) from exc
            raise GmailCredentialError(
                "Google temporarily could not refresh Gmail access. Try again."
            ) from exc
        except Exception as exc:
            raise GmailCredentialError(
                "Google temporarily could not refresh Gmail access. Try again."
            ) from exc

        refreshed = credentials_to_dict(credentials)
        # Google normally omits a new refresh token during refresh. Never erase it.
        refreshed["refresh_token"] = refreshed.get("refresh_token") or credentials_info.get(
            "refresh_token"
        )
        refresh_token = refreshed.get("refresh_token")
        if credentials.token and credentials.expiry and refresh_token:
            _ACCESS_TOKENS[_access_token_key(app_user_id, str(refresh_token))] = (
                credentials.token,
                credentials.expiry,
            )
        row = self._row(app_user_id)
        if row is not None:
            row.last_refreshed_at = datetime.utcnow()
            row.updated_at = datetime.utcnow()
            self.session.commit()
        return refreshed

    def invalidate(self, app_user_id: int, *, reason: str) -> None:
        forget_access_token(app_user_id)
        row = self._row(app_user_id)
        if row is None:
            return
        row.invalidated_at = datetime.utcnow()
        row.invalid_reason = reason[:255]
        row.updated_at = datetime.utcnow()
        self.session.commit()

    def disconnect(self, app_user_id: int) -> bool:
        forget_access_token(app_user_id)
        row = self._row(app_user_id)
        if row is None:
            return True
        revoked = False
        try:
            token = self._decrypt(row)
            response = requests.post(
                GOOGLE_TOKEN_REVOKE_URL,
                data={"token": token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=10,
            )
            revoked = response.status_code in {200, 400}
        except Exception:
            revoked = False
        finally:
            self.session.delete(row)
            self.session.commit()
        return revoked
