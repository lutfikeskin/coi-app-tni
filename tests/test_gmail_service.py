import base64
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock

import pytest

import core.gmail_service as gmail_service_module
from core.gmail_service import (
    GMAIL_CONNECT_SCOPES,
    GOOGLE_LOGIN_PURPOSE,
    GOOGLE_LOGIN_SCOPES,
    GmailDraftAmbiguousError,
    GmailDraftError,
    GmailOAuthConfig,
    build_authorization_url,
    build_gmail_draft_compose_url,
    build_gmail_service,
    clear_gmail_draft_session_state,
    consume_oauth_state,
    create_draft_body,
    create_gmail_draft,
    create_oauth_state,
    ensure_gmail_credentials,
    exchange_code_for_credentials,
    extract_draft_message_id,
    verify_google_identity,
)


def test_google_login_authorization_url_requests_identity_scopes_without_prompt(monkeypatch):
    captured = {}

    class DummyFlow:
        def __init__(self, state):
            self.state = state
            self.redirect_uri = None

        def authorization_url(self, **kwargs):
            captured["authorization_kwargs"] = kwargs
            captured["redirect_uri"] = self.redirect_uri
            return "https://accounts.google.test/auth", self.state

    def fake_from_client_config(config, scopes, state=None):
        captured["config"] = config
        captured["scopes"] = scopes
        return DummyFlow(state)

    from google_auth_oauthlib.flow import Flow

    monkeypatch.setattr(Flow, "from_client_config", fake_from_client_config)

    url, state, code_verifier = build_authorization_url(
        config=GmailOAuthConfig(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://app.example",
        ),
        state="state-123",
        scopes=GOOGLE_LOGIN_SCOPES,
    )

    assert url == "https://accounts.google.test/auth"
    assert state == "state-123"
    assert code_verifier is None
    assert set(captured["scopes"]) == {
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/userinfo.profile",
    }
    assert captured["redirect_uri"] == "https://app.example"
    assert "prompt" not in captured["authorization_kwargs"]
    assert captured["authorization_kwargs"]["access_type"] == "offline"


def test_authorization_url_returns_pkce_code_verifier():
    url, state, code_verifier = build_authorization_url(
        config=GmailOAuthConfig(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://app.example",
        ),
        state="state-pkce",
        scopes=GMAIL_CONNECT_SCOPES,
    )

    assert state == "state-pkce"
    assert code_verifier
    assert len(code_verifier) >= 43
    assert "code_challenge=" in url
    assert "code_challenge_method=S256" in url


def test_build_authorization_url_force_consent(monkeypatch):
    captured = {}

    class DummyFlow:
        def __init__(self, state):
            self.state = state
            self.redirect_uri = None

        def authorization_url(self, **kwargs):
            captured["authorization_kwargs"] = kwargs
            return "https://accounts.google.test/auth", self.state

    def fake_from_client_config(config, scopes, state=None):
        return DummyFlow(state)

    from google_auth_oauthlib.flow import Flow

    monkeypatch.setattr(Flow, "from_client_config", fake_from_client_config)

    build_authorization_url(
        config=GmailOAuthConfig(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://app.example",
        ),
        state="state-consent",
        scopes=GOOGLE_LOGIN_SCOPES,
        force_consent=True,
    )

    assert captured["authorization_kwargs"]["prompt"] == "consent"
    assert captured["authorization_kwargs"]["access_type"] == "offline"
    assert "https://www.googleapis.com/auth/gmail.compose" in GMAIL_CONNECT_SCOPES


def _scope_changed_flow_factory(monkeypatch, granted_scopes):
    """Fake Flow whose fetch_token raises oauthlib's scope-changed Warning."""
    from types import SimpleNamespace

    from google_auth_oauthlib.flow import Flow

    class DummyFlow:
        def __init__(self, scopes):
            self.redirect_uri = None
            self.oauth2session = SimpleNamespace(scope=list(scopes), token=None)

        def fetch_token(self, code):
            warning = Warning("Scope has changed")
            warning.token = {"access_token": "access-1", "refresh_token": "refresh-1"}
            warning.new_scope = list(granted_scopes)
            raise warning

        @property
        def credentials(self):
            token = self.oauth2session.token
            assert token is not None, "fetch_token must succeed before credentials"
            return SimpleNamespace(
                token=token["access_token"],
                refresh_token=token["refresh_token"],
                token_uri="https://oauth2.googleapis.com/token",
                client_id="client-id",
                client_secret="client-secret",
                scopes=self.oauth2session.scope,
                id_token=None,
            )

    def fake_from_client_config(config, scopes, **kwargs):
        return DummyFlow(scopes)

    monkeypatch.setattr(Flow, "from_client_config", fake_from_client_config)


def test_exchange_code_accepts_google_scope_aliases(monkeypatch):
    # Google returns the short aliases alongside the full userinfo URLs.
    _scope_changed_flow_factory(
        monkeypatch,
        ["email", "profile", "openid", *GMAIL_CONNECT_SCOPES],
    )

    info = exchange_code_for_credentials(
        config=GmailOAuthConfig(
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://app.example/gmail/callback",
        ),
        code="code-1",
        state="state-1",
        scopes=GMAIL_CONNECT_SCOPES,
    )

    assert info["token"] == "access-1"
    assert info["refresh_token"] == "refresh-1"
    assert "https://www.googleapis.com/auth/gmail.compose" in info["scopes"]


def test_verify_google_identity_tolerates_clock_skew(monkeypatch):
    # A host clock a second behind Google makes a fresh id_token "used too
    # early" unless verification allows some skew.
    from google.oauth2 import id_token

    captured = {}

    def fake_verify(token, request, audience, **kwargs):
        captured.update(kwargs)
        return {"email": "Operator@Example.com", "sub": "sub-1", "iss": "accounts.google.com"}

    monkeypatch.setattr(id_token, "verify_oauth2_token", fake_verify)

    identity = verify_google_identity({"id_token": "jwt"}, client_id="client-id")

    assert captured["clock_skew_in_seconds"] >= 1
    assert identity["email"] == "operator@example.com"
    assert identity["sub"] == "sub-1"


def test_exchange_code_rejects_missing_requested_scope(monkeypatch):
    # The user unticked Gmail on Google's consent screen.
    _scope_changed_flow_factory(monkeypatch, ["email", "profile", "openid", *GOOGLE_LOGIN_SCOPES])

    with pytest.raises(GmailDraftError, match="did not grant every permission"):
        exchange_code_for_credentials(
            config=GmailOAuthConfig(
                client_id="client-id",
                client_secret="client-secret",
                redirect_uri="https://app.example/gmail/callback",
            ),
            code="code-1",
            state="state-1",
            scopes=GMAIL_CONNECT_SCOPES,
        )


def test_oauth_state_replay_is_rejected(mock_db_session):
    create_oauth_state(
        mock_db_session,
        state="state-replay",
        purpose=GOOGLE_LOGIN_PURPOSE,
        code_verifier="verifier-123",
    )

    row = consume_oauth_state(
        mock_db_session,
        state="state-replay",
        purpose=GOOGLE_LOGIN_PURPOSE,
    )
    assert row.code_verifier == "verifier-123"

    with pytest.raises(GmailDraftError, match="already used"):
        consume_oauth_state(
            mock_db_session,
            state="state-replay",
            purpose=GOOGLE_LOGIN_PURPOSE,
        )


def test_oauth_state_expiry_is_rejected(mock_db_session):
    create_oauth_state(
        mock_db_session,
        state="state-expired",
        purpose=GOOGLE_LOGIN_PURPOSE,
        ttl_minutes=-1,
    )

    with pytest.raises(GmailDraftError, match="expired"):
        consume_oauth_state(
            mock_db_session,
            state="state-expired",
            purpose=GOOGLE_LOGIN_PURPOSE,
        )


def test_build_gmail_draft_compose_url_uses_account_and_message_id():
    assert (
        build_gmail_draft_compose_url("abc123", "Agent@Example.com")
        == "https://mail.google.com/mail/?authuser=agent@example.com#inbox?compose=abc123"
    )


def test_build_gmail_draft_compose_url_encodes_account_and_message_id():
    assert (
        build_gmail_draft_compose_url("abc/123", "agent+coi@example.com")
        == "https://mail.google.com/mail/?authuser=agent%2Bcoi@example.com#inbox?compose=abc%2F123"
    )


def test_build_gmail_draft_compose_url_rejects_empty_message_id():
    with pytest.raises(GmailDraftError, match="message id is missing"):
        build_gmail_draft_compose_url("", "agent@example.com")


def test_build_gmail_draft_compose_url_rejects_empty_account_email():
    with pytest.raises(GmailDraftError, match="account email is missing"):
        build_gmail_draft_compose_url("abc123", "")


def test_clear_gmail_draft_session_state_removes_pending_and_legacy_urls():
    state = {
        "pending_gmail_draft_url": "https://mail.google.test/pending",
        "gmail_draft_url_single_current_1": "https://mail.google.test/old",
        "gmail_draft_delivery_single_current_1": {"request_id": "request-1"},
        "gmail_draft_request_handled_single_current_1": "request-1",
        "gmail_draft_error_single_current_1": "failed",
        "gmail_api_service_cache": {"service": object()},
        "gmail_credentials": {"token": "keep-auth-cleanup-separate"},
        "unrelated": "keep",
    }

    clear_gmail_draft_session_state(state)

    assert "pending_gmail_draft_url" not in state
    assert "gmail_draft_url_single_current_1" not in state
    assert "gmail_draft_delivery_single_current_1" not in state
    assert "gmail_draft_request_handled_single_current_1" not in state
    assert "gmail_draft_error_single_current_1" not in state
    assert "gmail_api_service_cache" not in state
    assert state["gmail_credentials"]["token"] == "keep-auth-cleanup-separate"
    assert state["unrelated"] == "keep"


def test_extract_draft_message_id_reads_message_id():
    assert extract_draft_message_id({"message": {"id": "abc123"}}) == "abc123"


def test_extract_draft_message_id_rejects_missing_message():
    with pytest.raises(GmailDraftError, match="did not include a message"):
        extract_draft_message_id({})


def test_create_draft_body_includes_pdf_attachment():
    body = create_draft_body(
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI for Insured",
        body_text="Please see attached.",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI - Insured - Holder.pdf",
    )

    raw = body["message"]["raw"]
    message_bytes = base64.urlsafe_b64decode(raw.encode("utf-8"))
    message = BytesParser(policy=policy.default).parsebytes(message_bytes)

    assert message["To"] == "holder@example.com"
    assert message["From"] == "agent@example.com"
    assert message["Subject"] == "COI for Insured"

    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "COI - Insured - Holder.pdf"
    assert attachments[0].get_content_type() == "application/pdf"
    assert attachments[0].get_payload(decode=True) == b"%PDF-1.4 test"


def test_create_draft_body_includes_deterministic_operation_headers():
    operation_uuid = "11111111-1111-1111-1111-111111111111"
    message_id = f"<coi-{operation_uuid}@insurance-doc-platform.local>"
    body = create_draft_body(
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI.pdf",
        operation_uuid=operation_uuid,
        message_id_header=message_id,
    )
    message = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(body["message"]["raw"].encode("utf-8"))
    )

    assert message["X-COI-Operation-ID"] == operation_uuid
    assert message["Message-ID"] == message_id


def test_create_draft_body_keeps_mime_lines_within_limit():
    operation_uuid = "11111111-1111-1111-1111-111111111111"
    body = create_draft_body(
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI " + "Long Subject " * 40,
        body_text="Attached\n" + "Long body " * 200,
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI-" + ("long-name-" * 30) + ".pdf",
        operation_uuid=operation_uuid,
        message_id_header=f"<coi-{operation_uuid}@insurance-doc-platform.local>",
    )
    message_bytes = base64.urlsafe_b64decode(body["message"]["raw"].encode("utf-8"))

    assert all(len(line) <= 998 for line in message_bytes.splitlines())


def test_create_gmail_draft_returns_existing_match_without_create(monkeypatch):
    service = MagicMock()
    drafts = service.users.return_value.drafts.return_value
    drafts.list.return_value.execute.return_value = {
        "drafts": [{"id": "draft-1", "message": {"id": "message-1"}}]
    }
    monkeypatch.setattr(gmail_service_module, "ensure_gmail_credentials", lambda value: value)

    result = create_gmail_draft(
        credentials_info={"token": "token"},
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI.pdf",
        operation_uuid="11111111-1111-1111-1111-111111111111",
        service=service,
    )

    assert result["id"] == "draft-1"
    drafts.create.assert_not_called()


def test_create_draft_body_allows_blank_recipient():
    body = create_draft_body(
        sender_email="agent@example.com",
        to="",
        subject="COI for Insured",
        body_text="Please see attached.",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI.pdf",
    )

    message_bytes = base64.urlsafe_b64decode(body["message"]["raw"].encode("utf-8"))
    message = BytesParser(policy=policy.default).parsebytes(message_bytes)

    assert str(message["To"] or "") == ""
    assert next(iter(message.iter_attachments())).get_filename() == "COI.pdf"


def test_build_gmail_service_uses_authorized_http(monkeypatch):
    captured = {}
    expected_service = object()

    def fake_build(api, version, **kwargs):
        captured.update({"api": api, "version": version, **kwargs})
        return expected_service

    monkeypatch.setattr(
        gmail_service_module,
        "credentials_from_dict",
        lambda credentials: "credentials-object",
    )
    monkeypatch.setattr("googleapiclient.discovery.build", fake_build)
    monkeypatch.setattr("httplib2.Http", lambda timeout: f"http-{timeout}")
    monkeypatch.setattr(
        "google_auth_httplib2.AuthorizedHttp",
        lambda credentials, http: f"authorized-{http}",
    )

    service = build_gmail_service({"token": "token"})

    assert service is expected_service
    assert captured["api"] == "gmail"
    assert captured["version"] == "v1"
    assert captured["http"] == "authorized-http-60"
    assert captured["cache_discovery"] is False
    assert captured["static_discovery"] is True


def test_create_draft_body_sets_cc_only_when_given():
    kwargs = {
        "sender_email": "agent@example.com",
        "to": "holder@example.com",
        "subject": "COI",
        "body_text": "Attached",
        "attachment_bytes": b"%PDF-1.4 test",
        "attachment_filename": "COI.pdf",
    }
    without_cc = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(create_draft_body(**kwargs)["message"]["raw"].encode("utf-8"))
    )
    assert without_cc["Cc"] is None

    with_cc = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(
            create_draft_body(**kwargs, cc="customer@example.com")["message"]["raw"].encode("utf-8")
        )
    )
    assert with_cc["Cc"] == "customer@example.com"


def test_create_gmail_draft_skips_existing_lookup_when_check_disabled(monkeypatch):
    service = MagicMock()
    drafts = service.users.return_value.drafts.return_value
    drafts.create.return_value.execute.return_value = {
        "id": "draft-new",
        "message": {"id": "message-new"},
    }
    monkeypatch.setattr(gmail_service_module, "ensure_gmail_credentials", lambda value: value)

    result = create_gmail_draft(
        credentials_info={"token": "token"},
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI.pdf",
        operation_uuid="11111111-1111-1111-1111-111111111111",
        check_existing=False,
        service=service,
    )

    assert result["id"] == "draft-new"
    drafts.list.assert_not_called()
    drafts.create.assert_called_once()


def test_create_gmail_draft_checks_existing_by_default(monkeypatch):
    service = MagicMock()
    drafts = service.users.return_value.drafts.return_value
    drafts.list.return_value.execute.return_value = {"drafts": []}
    drafts.create.return_value.execute.return_value = {
        "id": "draft-new",
        "message": {"id": "message-new"},
    }
    monkeypatch.setattr(gmail_service_module, "ensure_gmail_credentials", lambda value: value)

    create_gmail_draft(
        credentials_info={"token": "token"},
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI",
        body_text="Attached",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI.pdf",
        operation_uuid="11111111-1111-1111-1111-111111111111",
        service=service,
    )

    drafts.list.assert_called_once()
    drafts.create.assert_called_once()


def test_create_gmail_draft_marks_transient_create_ambiguous_without_retry(monkeypatch):
    service = MagicMock()
    drafts = service.users.return_value.drafts.return_value
    drafts.list.return_value.execute.return_value = {"drafts": []}
    drafts.create.return_value.execute.side_effect = BrokenPipeError("broken pipe")
    builds = []

    monkeypatch.setattr(
        gmail_service_module,
        "build_gmail_service",
        lambda credentials: builds.append(credentials) or service,
    )
    monkeypatch.setattr(
        gmail_service_module, "ensure_gmail_credentials", lambda credentials: credentials
    )
    with pytest.raises(GmailDraftAmbiguousError):
        create_gmail_draft(
            credentials_info={"token": "token"},
            sender_email="agent@example.com",
            to="holder@example.com",
            subject="COI",
            body_text="Attached",
            attachment_bytes=b"%PDF-1.4 test",
            attachment_filename="coi.pdf",
            operation_uuid="11111111-1111-1111-1111-111111111111",
        )

    assert len(builds) == 1
    assert drafts.create.return_value.execute.call_count == 1


def test_create_gmail_draft_rejects_oversized_attachments():
    with pytest.raises(GmailDraftError, match="too large"):
        create_gmail_draft(
            credentials_info={"token": "token"},
            sender_email="agent@example.com",
            to="holder@example.com",
            subject="COI",
            body_text="Attached",
            attachment_bytes=b"x" * (25 * 1024 * 1024 + 1),
            attachment_filename="coi.pdf",
            operation_uuid="11111111-1111-1111-1111-111111111111",
        )


def test_ensure_gmail_credentials_requires_relogin_when_expired_without_refresh(monkeypatch):
    class _Credentials:
        expired = True
        refresh_token = None

    monkeypatch.setattr(
        gmail_service_module,
        "credentials_from_dict",
        lambda data: _Credentials(),
    )

    with pytest.raises(GmailDraftError, match="session expired"):
        ensure_gmail_credentials({"token": "token"})


def test_ensure_gmail_credentials_refreshes_expired_token(monkeypatch):
    refreshed = {"token": "new-token", "refresh_token": "refresh-token"}

    class _Credentials:
        expired = True
        refresh_token = "refresh-token"

        def refresh(self, request):
            self.expired = False

    monkeypatch.setattr(
        gmail_service_module,
        "credentials_from_dict",
        lambda data: _Credentials(),
    )
    monkeypatch.setattr(
        gmail_service_module,
        "credentials_to_dict",
        lambda credentials: refreshed,
    )

    credentials_info = {"token": "old-token", "refresh_token": "refresh-token"}
    result = ensure_gmail_credentials(credentials_info)

    assert result == refreshed
    assert credentials_info == refreshed


def test_ensure_gmail_credentials_refresh_failure_raises_gmail_draft_error(monkeypatch):
    from google.auth.exceptions import RefreshError

    class _Credentials:
        expired = True
        refresh_token = "refresh-token"

        def refresh(self, request):
            raise RefreshError("revoked")

    monkeypatch.setattr(
        gmail_service_module,
        "credentials_from_dict",
        lambda data: _Credentials(),
    )

    with pytest.raises(GmailDraftError, match="session expired") as exc_info:
        ensure_gmail_credentials({"token": "token", "refresh_token": "refresh-token"})

    assert isinstance(exc_info.value.__cause__, RefreshError)


def test_create_gmail_draft_non_retryable_http_error(monkeypatch):
    from googleapiclient.errors import HttpError

    class _Response:
        status = 403
        reason = "Forbidden"

    service = MagicMock()
    drafts = service.users.return_value.drafts.return_value
    drafts.list.return_value.execute.return_value = {"drafts": []}
    drafts.create.return_value.execute.side_effect = HttpError(_Response(), b"forbidden")
    builds = []

    monkeypatch.setattr(
        gmail_service_module,
        "build_gmail_service",
        lambda credentials: builds.append(credentials) or service,
    )
    monkeypatch.setattr(
        gmail_service_module, "ensure_gmail_credentials", lambda credentials: credentials
    )
    with pytest.raises(GmailDraftError, match="draft creation failed"):
        create_gmail_draft(
            credentials_info={"token": "token"},
            sender_email="agent@example.com",
            to="holder@example.com",
            subject="COI",
            body_text="Attached",
            attachment_bytes=b"%PDF-1.4 test",
            attachment_filename="coi.pdf",
            operation_uuid="11111111-1111-1111-1111-111111111111",
        )

    assert len(builds) == 1
