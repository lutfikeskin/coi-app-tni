from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import views.create_coi as create_coi
import views.coi.gmail_draft_ui as gmail_draft_ui


class _MockSessionState(dict):
    """Dict-backed session state with Streamlit-style attribute access."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def __setattr__(self, key, value):
        self[key] = value


def _session_state(**values):
    return _MockSessionState(values)


def _backend(service):
    return SimpleNamespace(
        oauth_config=object(),
        encryption_key="encryption-key",
        gmail_credentials=lambda session: service,
    )


def _backend_runtime(service):
    return SimpleNamespace(
        backup=lambda *args, **kwargs: None,
        gmail_credentials=lambda *args, **kwargs: service,
        auth_workflow=lambda session: MagicMock(),
    )


def _operation(**overrides):
    values = {
        "batch_uuid": None,
        "operation_uuid": "op-1",
        "holder_name": "Acme Logistics",
        "attachment_sha256": "hash-a",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_single_coi_draft_matches_holder_and_pdf_hash():
    op = _operation()
    assert create_coi._single_coi_draft_matches(
        op,
        holder_name="Acme Logistics",
        ignored_uuid=None,
        current_hash="hash-a",
    )


def test_single_coi_draft_does_not_match_different_holder():
    op = _operation(holder_name="Other Holder")
    assert not create_coi._single_coi_draft_matches(
        op,
        holder_name="Acme Logistics",
        ignored_uuid=None,
        current_hash="hash-a",
    )


def test_single_coi_draft_does_not_match_insured_name_instead_of_holder():
    op = _operation(holder_name="Certificate Holder LLC")
    assert not create_coi._single_coi_draft_matches(
        op,
        holder_name="Different Insured Name",
        ignored_uuid=None,
        current_hash="hash-a",
    )


def test_single_coi_draft_ignores_ignored_uuid_and_bulk_batches():
    ignored = _operation(operation_uuid="ignored-op")
    assert not create_coi._single_coi_draft_matches(
        ignored,
        holder_name="Acme Logistics",
        ignored_uuid="ignored-op",
        current_hash="hash-a",
    )
    bulk = _operation(batch_uuid="batch-1")
    assert not create_coi._single_coi_draft_matches(
        bulk,
        holder_name="Acme Logistics",
        ignored_uuid=None,
        current_hash="hash-a",
    )


def test_gmail_credentials_for_current_user_forwards_identity_checks(monkeypatch):
    session = MagicMock()
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)
    service = MagicMock()
    service.get_credentials.return_value = {"token": "tok"}
    service.get_status.return_value = SimpleNamespace(authorized_email="agent@example.com")
    backend = _backend(service)
    state = _session_state(
        current_app_user={"id": 1, "email": "agent@example.com", "google_subject": "sub-1"},
        current_app_user_email="agent@example.com",
        db_engine=object(),
    )
    monkeypatch.setattr(create_coi.st, "session_state", state)

    assert create_coi._gmail_credentials_for_current_user(backend) == {"token": "tok"}
    service.get_credentials.assert_called_once_with(
        1,
        expected_email="agent@example.com",
        expected_subject="sub-1",
    )
    service.get_status.assert_called_once_with(
        1,
        expected_email="agent@example.com",
        expected_subject="sub-1",
    )


def test_render_gmail_connect_prompt_shows_connect_when_disconnected(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(create_coi.st, "warning", lambda *args, **kwargs: calls.append("warning"))
    monkeypatch.setattr(create_coi.st, "error", lambda *args, **kwargs: calls.append("error"))
    monkeypatch.setattr(
        create_coi.st,
        "link_button",
        lambda label, url, **kwargs: calls.append(f"link:{label}"),
    )
    monkeypatch.setattr(create_coi.st, "button", lambda *args, **kwargs: False)
    monkeypatch.setattr(gmail_draft_ui, "gmail_connect_url", lambda *args, **kwargs: "https://oauth.example/connect")

    session = MagicMock()
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)

    class _Status:
        connected = False
        invalid_reason = None

    service = MagicMock()
    service.get_status.return_value = _Status()
    backend = _backend(service)

    state = _session_state(
        current_app_user={"id": 1, "email": "agent@example.com", "google_subject": "sub-1"},
        db_engine=object(),
    )
    monkeypatch.setattr(create_coi.st, "session_state", state)

    create_coi._render_gmail_connect_prompt(backend)

    assert any(call == "link:Connect Gmail" for call in calls)


def test_render_gmail_connect_prompt_hidden_when_connected(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(create_coi.st, "warning", lambda *args, **kwargs: calls.append("warning"))
    monkeypatch.setattr(create_coi.st, "success", lambda *args, **kwargs: calls.append("success"))
    monkeypatch.setattr(
        create_coi.st,
        "link_button",
        lambda label, url, **kwargs: calls.append(f"link:{label}"),
    )
    monkeypatch.setattr(create_coi.st, "button", lambda *args, **kwargs: False)

    session = MagicMock()
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)

    class _Status:
        connected = True
        invalid_reason = None
        authorized_email = "agent@example.com"

    service = MagicMock()
    service.get_status.return_value = _Status()
    backend = _backend(service)

    state = _session_state(
        current_app_user={"id": 1, "email": "agent@example.com", "google_subject": "sub-1"},
        db_engine=object(),
    )
    monkeypatch.setattr(create_coi.st, "session_state", state)

    create_coi._render_gmail_connect_prompt(backend)

    assert calls == []


def test_render_gmail_sidebar_section_shows_expander_when_connected(monkeypatch):
    expander_calls: list[str] = []

    class _Expander:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    session = MagicMock()
    monkeypatch.setattr(gmail_draft_ui, "get_session", lambda engine: session)

    class _Status:
        connected = True
        authorized_email = "agent@example.com"

    service = MagicMock()
    service.get_status.return_value = _Status()
    monkeypatch.setattr(
        gmail_draft_ui,
        "create_coi_services_from_streamlit",
        lambda runtime: _backend(service),
    )
    monkeypatch.setattr(gmail_draft_ui.st, "session_state", _session_state(
        current_app_user={"id": 1, "email": "agent@example.com", "google_subject": "sub-1"},
        db_engine=object(),
    ))
    monkeypatch.setattr(
        gmail_draft_ui.st,
        "expander",
        lambda label, **kwargs: expander_calls.append(label) or _Expander(),
    )
    monkeypatch.setattr(gmail_draft_ui.st, "caption", lambda *args, **kwargs: None)
    monkeypatch.setattr(gmail_draft_ui.st, "button", lambda *args, **kwargs: False)

    gmail_draft_ui.render_gmail_sidebar_section(object())

    assert expander_calls == ["Gmail account"]


def test_render_gmail_sidebar_section_hidden_when_disconnected(monkeypatch):
    expander_calls: list[str] = []

    session = MagicMock()
    monkeypatch.setattr(gmail_draft_ui, "get_session", lambda engine: session)

    class _Status:
        connected = False

    service = MagicMock()
    service.get_status.return_value = _Status()
    monkeypatch.setattr(
        gmail_draft_ui,
        "create_coi_services_from_streamlit",
        lambda runtime: _backend(service),
    )
    monkeypatch.setattr(gmail_draft_ui.st, "session_state", _session_state(
        current_app_user={"id": 1, "email": "agent@example.com", "google_subject": "sub-1"},
        db_engine=object(),
    ))
    monkeypatch.setattr(
        gmail_draft_ui.st,
        "expander",
        lambda label, **kwargs: expander_calls.append(label),
    )

    gmail_draft_ui.render_gmail_sidebar_section(object())

    assert expander_calls == []
