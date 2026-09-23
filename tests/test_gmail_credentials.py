from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from google.auth.exceptions import RefreshError

import core.gmail_credentials as credentials_module
from core.database import AppUser, GmailOAuthCredential
from core.gmail_credentials import (
    GmailAuthorizationRequired,
    GmailCredentialError,
    GmailCredentialService,
    forget_access_token,
)
from core.gmail_service import GmailOAuthConfig


def _service(session, key=None):
    return GmailCredentialService(
        session,
        encryption_key=(key or Fernet.generate_key()).decode("ascii"),
        oauth_config=GmailOAuthConfig(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://app.example",
        ),
    )


def _user(session):
    user = AppUser(
        email="agent@example.com",
        google_subject="subject-1",
        role="user",
        status="approved",
    )
    session.add(user)
    session.commit()
    return user


def _store(service, user, refresh_token="refresh-1"):
    return service.store_authorization(
        app_user_id=user.id,
        expected_email=user.email,
        expected_subject=user.google_subject,
        credentials_info={
            "refresh_token": refresh_token,
            "scopes": ["https://www.googleapis.com/auth/gmail.compose"],
        },
        identity={"email": user.email, "sub": user.google_subject},
    )


def test_store_encrypts_refresh_token_and_preserves_it_when_google_omits_new_one(mock_db_session):
    key = Fernet.generate_key()
    service = _service(mock_db_session, key)
    user = _user(mock_db_session)
    row = _store(service, user)

    assert b"refresh-1" not in row.encrypted_refresh_token
    _store(service, user, refresh_token="")
    assert service._decrypt(row) == "refresh-1"


def test_wrong_encryption_key_fails_closed(mock_db_session):
    user = _user(mock_db_session)
    _store(_service(mock_db_session), user)

    with pytest.raises(GmailCredentialError, match="cannot be decrypted"):
        _service(mock_db_session).get_credentials(user.id)


def test_identity_mismatch_is_rejected(mock_db_session):
    user = _user(mock_db_session)
    with pytest.raises(GmailAuthorizationRequired, match="same Google account"):
        _service(mock_db_session).store_authorization(
            app_user_id=user.id,
            expected_email=user.email,
            expected_subject=user.google_subject,
            credentials_info={"refresh_token": "refresh"},
            identity={"email": "other@example.com", "sub": "other-subject"},
        )


def test_invalid_grant_marks_connection_invalid(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)

    class Credentials:
        def refresh(self, request):
            raise RefreshError("invalid_grant: token revoked")

    monkeypatch.setattr(credentials_module, "credentials_from_dict", lambda value: Credentials())
    with pytest.raises(GmailAuthorizationRequired, match="Reconnect Gmail"):
        service.get_credentials(user.id)
    assert service.get_status(user.id).connected is False


def test_transient_refresh_failure_keeps_connection(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)

    class Credentials:
        def refresh(self, request):
            raise ConnectionError("temporary")

    monkeypatch.setattr(credentials_module, "credentials_from_dict", lambda value: Credentials())
    with pytest.raises(GmailCredentialError, match="temporarily"):
        service.get_credentials(user.id)
    assert service.get_status(user.id).connected is True


def _patch_refreshable_credentials(monkeypatch, session, calls, *, lifetime=None, token="access-1"):
    """Fake Google Credentials: refresh counts calls and asserts no open DB transaction."""
    if lifetime is None:
        lifetime = timedelta(hours=1)

    class Credentials:
        def __init__(self, data):
            self.token = data.get("token")
            self.refresh_token = data.get("refresh_token")
            self.token_uri = data.get("token_uri")
            self.client_id = data.get("client_id")
            self.client_secret = data.get("client_secret")
            self.scopes = data.get("scopes")
            self.expiry = None

        def refresh(self, request):
            assert not session.in_transaction()
            calls.append(1)
            self.token = token
            self.expiry = datetime.utcnow() + lifetime

    monkeypatch.setattr(credentials_module, "credentials_from_dict", Credentials)


def test_access_token_cache_hit_skips_second_refresh(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    calls = []
    _patch_refreshable_credentials(monkeypatch, mock_db_session, calls)

    first = service.get_credentials(user.id)
    second = service.get_credentials(user.id)

    assert first["token"] == "access-1"
    assert second["token"] == "access-1"
    assert len(calls) == 1


def test_access_token_cache_expiring_within_skew_refreshes(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    calls = []
    _patch_refreshable_credentials(
        monkeypatch, mock_db_session, calls, lifetime=timedelta(minutes=4)
    )

    service.get_credentials(user.id)
    service.get_credentials(user.id)

    assert len(calls) == 2


def test_access_token_cache_is_keyed_by_refresh_token(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    calls = []
    _patch_refreshable_credentials(monkeypatch, mock_db_session, calls)

    service.get_credentials(user.id)
    _store(service, user, refresh_token="refresh-2")
    service.get_credentials(user.id)
    service.get_credentials(user.id)

    assert len(calls) == 2


def test_forget_access_token_forces_a_new_refresh(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    calls = []
    _patch_refreshable_credentials(monkeypatch, mock_db_session, calls)

    service.get_credentials(user.id)
    forget_access_token(user.id)
    service.get_credentials(user.id)
    service.get_credentials(user.id)

    assert len(calls) == 2


def test_invalidate_and_disconnect_drop_cached_tokens(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    calls = []
    _patch_refreshable_credentials(monkeypatch, mock_db_session, calls)

    service.get_credentials(user.id)
    assert credentials_module._ACCESS_TOKENS
    service.invalidate(user.id, reason="invalid_grant")
    assert not credentials_module._ACCESS_TOKENS

    other = AppUser(
        email="second@example.com",
        google_subject="subject-2",
        role="user",
        status="approved",
    )
    mock_db_session.add(other)
    mock_db_session.commit()
    _store(service, other)
    service.get_credentials(other.id)
    assert credentials_module._ACCESS_TOKENS
    monkeypatch.setattr(
        credentials_module.requests,
        "post",
        lambda *args, **kwargs: SimpleNamespace(status_code=200),
    )
    assert service.disconnect(other.id) is True
    assert not credentials_module._ACCESS_TOKENS


def test_disconnect_deletes_local_credential_even_if_revocation_fails(mock_db_session, monkeypatch):
    service = _service(mock_db_session)
    user = _user(mock_db_session)
    _store(service, user)
    monkeypatch.setattr(
        credentials_module.requests,
        "post",
        lambda *args, **kwargs: SimpleNamespace(status_code=503),
    )

    assert service.disconnect(user.id) is False
    assert mock_db_session.query(GmailOAuthCredential).count() == 0
