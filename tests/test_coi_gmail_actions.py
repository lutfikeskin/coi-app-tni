import pytest
from types import SimpleNamespace

import views.create_coi as create_coi


class _Column:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


class _Telemetry:
    def __init__(self):
        self.events = []

    def record_event(self, event_name, **kwargs):
        self.events.append((event_name, kwargs))


class _RerunRequested(RuntimeError):
    pass


def _patch_action_streamlit(monkeypatch, session_state):
    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi.st, "columns", lambda *args, **kwargs: [_Column()] * 3)
    monkeypatch.setattr(create_coi.st, "download_button", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "button", lambda *args, **kwargs: True)
    monkeypatch.setattr(create_coi.st, "caption", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "error", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "success", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi.st,
        "rerun",
        lambda: (_ for _ in ()).throw(_RerunRequested()),
    )
    monkeypatch.setattr(create_coi, "log_event", lambda *args, **kwargs: None)


def test_single_coi_pdf_is_reused_until_inputs_change(monkeypatch):
    session_state = {}
    generated = []

    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            generated.append((policy_data, holder_data, desc_font_size))
            return f"pdf-{len(generated)}".encode()

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "COIGenerator", _Generator)
    policy = {"policy_number": "P-1"}
    holder = {"name": "Holder One"}

    first = create_coi._get_or_generate_single_coi_pdf(policy, holder, 8)
    second = create_coi._get_or_generate_single_coi_pdf(dict(policy), dict(holder), 8)
    changed = create_coi._get_or_generate_single_coi_pdf(
        policy, {"name": "Holder Two"}, 8
    )

    assert first == second == b"pdf-1"
    assert changed == b"pdf-2"
    assert len(generated) == 2


def test_single_coi_telemetry_records_once_per_signature(monkeypatch):
    session_state = {}
    telemetry = _Telemetry()

    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            return b"pdf-bytes"

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "COIGenerator", _Generator)
    policy = {"policy_number": "P-1", "coi_type": "Additional Insured"}
    holder = {"name": "Holder One"}

    create_coi._get_or_generate_single_coi_pdf(
        policy,
        holder,
        8,
        telemetry=telemetry,
        policy_id=42,
        coi_type="Additional Insured",
        selected_vehicle_count=2,
    )
    create_coi._get_or_generate_single_coi_pdf(
        dict(policy),
        dict(holder),
        8,
        telemetry=telemetry,
        policy_id=42,
        coi_type="Additional Insured",
        selected_vehicle_count=2,
    )

    assert len(telemetry.events) == 1
    event_name, kwargs = telemetry.events[0]
    assert event_name == "coi_generated_single"
    assert kwargs["status"] == "success"
    assert kwargs["count_value"] == 1
    assert kwargs["object_id"] == 42
    assert kwargs["metadata"]["selected_vehicle_count"] == 2


def test_fragment_delegates_actions_without_page_telemetry(monkeypatch):
    received = []
    monkeypatch.setattr(
        create_coi,
        "_render_generated_coi_actions",
        lambda **kwargs: received.append(kwargs),
    )

    create_coi._render_generated_coi_actions_fragment.__wrapped__(
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert received == [
        {
            "telemetry": None,
            "policy_id": 42,
            "pdf": b"pdf",
            "filename": "coi.pdf",
            "insured_name": "Insured",
            "recipient_email": "holder@example.com",
            "key_suffix": "single_current_42",
        }
    ]


def test_fragment_telemetry_uses_and_closes_short_lived_session(monkeypatch):
    session_state = SimpleNamespace(db_engine="engine")
    session = SimpleNamespace(closed=False)
    session.close = lambda: setattr(session, "closed", True)
    events = []

    class _FragmentTelemetry:
        def __init__(self, received_session):
            assert received_session is session

        def record_event(self, event_name, **kwargs):
            events.append((event_name, kwargs))

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)
    monkeypatch.setattr(create_coi, "TelemetryService", _FragmentTelemetry)

    create_coi._record_gmail_draft_event(
        None,
        "gmail_coi_draft_created",
        status="success",
    )

    assert events == [("gmail_coi_draft_created", {"status": "success"})]
    assert session.closed is True


def test_email_coi_creates_draft_and_stores_open_link(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    links = []
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(
        create_coi,
        "create_gmail_draft",
        lambda **kwargs: {"id": "draft-1", "message": {"id": "message-1"}},
    )
    monkeypatch.setattr(
        create_coi.st,
        "link_button",
        lambda label, link_url, **kwargs: links.append((label, link_url, kwargs)),
    )
    telemetry = _Telemetry()

    with pytest.raises(_RerunRequested):
        create_coi._render_generated_coi_actions(
            telemetry=telemetry,
            policy_id=42,
            pdf=b"pdf",
            filename="coi.pdf",
            insured_name="Insured",
            recipient_email="holder@example.com",
            key_suffix="single_current_42",
        )

    assert session_state["gmail_draft_url_single_current_42"].endswith(
        "#inbox?compose=message-1"
    )
    assert telemetry.events[0][1]["status"] == "success"


def test_email_coi_shows_open_link_after_draft_exists(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
        "gmail_draft_url_single_current_42": (
            "https://mail.google.com/mail/?authuser=agent@example.com#inbox?compose=message-1"
        ),
    }
    links = []
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(create_coi.st, "button", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        create_coi.st,
        "link_button",
        lambda label, link_url, **kwargs: links.append((label, link_url, kwargs)),
    )

    create_coi._render_generated_coi_actions(
        telemetry=_Telemetry(),
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert links[0][0] == "Open Gmail draft"
    assert links[0][1].endswith("#inbox?compose=message-1")


def test_email_coi_failure_records_error_without_traceback(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    errors = []
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(
        create_coi,
        "create_gmail_draft",
        lambda **kwargs: (_ for _ in ()).throw(
            create_coi.GmailDraftError("Gmail upload failed.")
        ),
    )
    monkeypatch.setattr(create_coi.st, "error", lambda message: errors.append(message))
    telemetry = _Telemetry()

    create_coi._render_generated_coi_actions(
        telemetry=telemetry,
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert errors == ["Gmail upload failed."]
    assert telemetry.events[0][1]["status"] == "failure"
    assert "gmail_draft_url_single_current_42" not in session_state


def test_email_coi_malformed_draft_response(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    errors = []
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(
        create_coi,
        "create_gmail_draft",
        lambda **kwargs: {},
    )
    monkeypatch.setattr(create_coi.st, "error", lambda message: errors.append(message))
    telemetry = _Telemetry()

    create_coi._render_generated_coi_actions(
        telemetry=telemetry,
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert errors
    assert "did not include a message" in errors[0]
    assert telemetry.events[0][1]["status"] == "failure"
    assert "gmail_draft_url_single_current_42" not in session_state


def test_gmail_audit_uses_draft_failed_on_failure(monkeypatch):
    session_state = SimpleNamespace(db_engine="engine")
    audit_records = []
    session = SimpleNamespace(closed=False)
    session.close = lambda: setattr(session, "closed", True)

    class _AuditService:
        def __init__(self, received_session):
            self.session = received_session

        def record(self, action, **kwargs):
            audit_records.append((action, kwargs))

    class _FragmentTelemetry:
        def __init__(self, received_session):
            assert received_session is session

        def record_event(self, event_name, **kwargs):
            pass

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)
    monkeypatch.setattr(create_coi, "AuditService", _AuditService)
    monkeypatch.setattr(create_coi, "TelemetryService", _FragmentTelemetry)
    monkeypatch.setattr(create_coi, "current_audit_actor", lambda state: None)

    create_coi._record_gmail_draft_event(
        None,
        "gmail_coi_draft_created",
        status="failure",
        correlation_id="corr-1",
    )

    assert audit_records == [
        (
            "gmail.draft_failed",
            {
                "category": "gmail",
                "outcome": "failure",
                "actor": None,
                "correlation_id": "corr-1",
                "object_type": None,
                "object_id": None,
                "metadata": {"source": "gmail_api"},
            },
        )
    ]
    assert session.closed is True


def test_single_preview_panel_shows_validation_before_viewer(monkeypatch):
    viewer_calls = []
    monkeypatch.setattr(create_coi, "pdf_viewer", lambda **kwargs: viewer_calls.append(kwargs))
    monkeypatch.setattr(create_coi, "_render_generated_coi_actions_fragment", lambda **kwargs: None)
    monkeypatch.setattr(create_coi.st, "markdown", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "subheader", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "error", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "info", lambda *args, **kwargs: None)

    create_coi._render_single_preview_panel(
        policy_id=42,
        insured_name="Insured",
        recipient_email="holder@example.com",
        holder_name="Holder",
        errors=["Holder Name is required."],
        warnings=[],
        pdf=b"pdf",
        filename="coi.pdf",
        generation_error=None,
    )

    assert viewer_calls == []


def test_single_preview_panel_renders_viewer_when_valid(monkeypatch):
    viewer_calls = []
    monkeypatch.setattr(create_coi, "pdf_viewer", lambda **kwargs: viewer_calls.append(kwargs))
    monkeypatch.setattr(create_coi, "_render_generated_coi_actions_fragment", lambda **kwargs: None)
    monkeypatch.setattr(create_coi.st, "markdown", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "subheader", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "success", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "caption", lambda *args, **kwargs: None)

    create_coi._render_single_preview_panel(
        policy_id=42,
        insured_name="Insured",
        recipient_email="holder@example.com",
        holder_name="Holder",
        errors=[],
        warnings=[],
        pdf=b"%PDF-1.4 test",
        filename="COI - Insured - Holder.pdf",
        generation_error=None,
    )

    assert len(viewer_calls) == 1
    assert viewer_calls[0]["input"] == b"%PDF-1.4 test"
