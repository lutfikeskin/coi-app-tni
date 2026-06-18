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


class _StopRequested(RuntimeError):
    pass


def _patch_action_streamlit(monkeypatch, session_state):
    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi.st, "columns", lambda *args, **kwargs: [_Column()] * 3)
    monkeypatch.setattr(create_coi.st, "download_button", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "button", lambda *args, **kwargs: True)
    monkeypatch.setattr(create_coi.st, "caption", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "error", lambda *args, **kwargs: None)
    monkeypatch.setattr(create_coi.st, "toast", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi.st,
        "rerun",
        lambda: (_ for _ in ()).throw(_RerunRequested()),
    )
    monkeypatch.setattr(create_coi, "log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi,
        "_gmail_service_for_current_user",
        lambda credentials: "cached-gmail-service",
    )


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


def test_gmail_service_is_reused_until_credentials_change(monkeypatch):
    session_state = {"gmail_authorized_email": "agent@example.com"}
    built = []

    def fake_build(credentials):
        service = object()
        built.append((credentials, service))
        return service

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "build_gmail_service", fake_build)

    first = create_coi._gmail_service_for_current_user({"token": "token-1"})
    reused = create_coi._gmail_service_for_current_user({"token": "token-1"})
    refreshed = create_coi._gmail_service_for_current_user({"token": "token-2"})

    assert first is reused
    assert refreshed is not first
    assert len(built) == 2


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


def test_email_coi_can_create_fresh_drafts_for_same_policy(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    _patch_action_streamlit(monkeypatch, session_state)
    calls = []

    def fake_create_gmail_draft(**kwargs):
        calls.append(kwargs)
        index = len(calls)
        return {"id": f"draft-{index}", "message": {"id": f"message-{index}"}}

    monkeypatch.setattr(create_coi, "create_gmail_draft", fake_create_gmail_draft)
    requests = iter(
        [
            SimpleNamespace(clicked={"request_id": "request-1", "popup_opened": True}),
            SimpleNamespace(clicked={"request_id": "request-2", "popup_opened": True}),
        ]
    )
    monkeypatch.setattr(create_coi, "gmail_draft_button", lambda **kwargs: next(requests))
    deliveries = []

    def fake_delivery(**kwargs):
        deliveries.append(kwargs)
        return SimpleNamespace(
            delivered={"request_id": kwargs["delivery"]["request_id"]}
        )

    monkeypatch.setattr(create_coi, "gmail_draft_delivery", fake_delivery)
    telemetry = _Telemetry()

    create_coi._render_generated_coi_actions(
        telemetry=telemetry,
        policy_id=42,
        pdf=b"first-pdf",
        filename="first.pdf",
        insured_name="First Insured",
        recipient_email="",
        key_suffix="single_current_42",
    )
    first_url = deliveries[0]["delivery"]["url"]

    create_coi._render_generated_coi_actions(
        telemetry=telemetry,
        policy_id=42,
        pdf=b"second-pdf",
        filename="second.pdf",
        insured_name="Second Insured",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )
    second_url = deliveries[1]["delivery"]["url"]

    assert len(calls) == 2
    assert calls[0]["attachment_bytes"] == b"first-pdf"
    assert calls[0]["gmail_service"] == "cached-gmail-service"
    assert calls[0]["to"] == ""
    assert calls[1]["attachment_bytes"] == b"second-pdf"
    assert calls[1]["to"] == "holder@example.com"
    assert first_url.endswith("#drafts?compose=message-1")
    assert second_url.endswith("#drafts?compose=message-2")
    assert "pending_gmail_draft_url" not in session_state
    assert not any(key.startswith("gmail_draft_url_") for key in session_state)
    assert [event[1]["status"] for event in telemetry.events] == ["success", "success"]


def test_pending_gmail_link_is_consumed_once(monkeypatch):
    url = "https://mail.google.test/draft"
    session_state = {"pending_gmail_draft_url": url}
    links = []
    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi.st, "success", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi.st,
        "link_button",
        lambda label, link_url, **kwargs: links.append((label, link_url, kwargs)),
    )
    monkeypatch.setattr(create_coi.st, "caption", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi.st,
        "stop",
        lambda: (_ for _ in ()).throw(_StopRequested()),
    )

    with pytest.raises(_StopRequested):
        create_coi._render_pending_gmail_draft_link()
    create_coi._render_pending_gmail_draft_link()

    assert links == [
        (
            "Open Gmail draft",
            url,
            {
                "type": "primary",
                "help": "Opens the attached draft in Gmail.",
                "key": "pending_gmail_draft_fallback",
            },
        )
    ]
    assert "pending_gmail_draft_url" not in session_state


def test_malformed_draft_response_records_only_failure(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(create_coi, "create_gmail_draft", lambda **kwargs: {})
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_button",
        lambda **kwargs: SimpleNamespace(
            clicked={"request_id": "request-1", "popup_opened": True}
        ),
    )
    delivered = []
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_delivery",
        lambda **kwargs: delivered.append(kwargs) or SimpleNamespace(),
    )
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

    assert len(telemetry.events) == 1
    assert telemetry.events[0][0] == "gmail_coi_draft_created"
    assert telemetry.events[0][1]["status"] == "failure"
    assert "pending_gmail_draft_url" not in session_state
    assert session_state["gmail_draft_delivery_single_current_42"]["request_id"] == "request-1"
    assert delivered[0]["delivery"]["error"]


def test_blocked_popup_uses_pending_draft_fallback(monkeypatch):
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
    }
    _patch_action_streamlit(monkeypatch, session_state)
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_button",
        lambda **kwargs: SimpleNamespace(
            clicked={"request_id": "request-1", "popup_opened": False}
        ),
    )
    monkeypatch.setattr(
        create_coi,
        "create_gmail_draft",
        lambda **kwargs: {"id": "draft-1", "message": {"id": "message-1"}},
    )
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_delivery",
        lambda **kwargs: pytest.fail("delivery component should not run for a blocked popup"),
    )

    with pytest.raises(_RerunRequested):
        create_coi._render_generated_coi_actions(
            telemetry=_Telemetry(),
            policy_id=42,
            pdf=b"pdf",
            filename="coi.pdf",
            insured_name="Insured",
            recipient_email="holder@example.com",
            key_suffix="single_current_42",
        )

    assert session_state["pending_gmail_draft_url"].endswith("#drafts?compose=message-1")
    assert "gmail_draft_delivery_single_current_42" not in session_state


def test_pending_delivery_is_forwarded_to_component_once(monkeypatch):
    delivery = {
        "request_id": "request-1",
        "url": "https://mail.google.test/draft",
    }
    session_state = {
        "current_app_user_email": "agent@example.com",
        "gmail_authorized_email": "agent@example.com",
        "gmail_credentials": {"token": "token"},
        "gmail_draft_delivery_single_current_42": delivery,
    }
    _patch_action_streamlit(monkeypatch, session_state)
    received = []
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_button",
        lambda **kwargs: SimpleNamespace(),
    )
    monkeypatch.setattr(
        create_coi,
        "gmail_draft_delivery",
        lambda **kwargs: received.append(kwargs)
        or SimpleNamespace(delivered={"request_id": "request-1"}),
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

    assert received == [
        {
            "key": "gmail_draft_delivery_single_current_42",
            "delivery": delivery,
        }
    ]
    assert "gmail_draft_delivery_single_current_42" not in session_state
