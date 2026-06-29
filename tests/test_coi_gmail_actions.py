from types import SimpleNamespace

import views.create_coi as create_coi


class _Telemetry:
    def __init__(self):
        self.events = []

    def record_event(self, event_name, **kwargs):
        self.events.append((event_name, kwargs))


class _Workflow:
    def __init__(self, generator_factory):
        self.generator = generator_factory()

    def generate_pdf_from_payload(self, policy_data, holder_data, options, *, policy_id=None):
        return SimpleNamespace(
            pdf=self.generator.generate_coi(
                policy_data,
                holder_data,
                options.desc_font_size,
            ),
            correlation_id="coi_test",
            duration_ms=0,
        )


def test_holder_quick_fill_normalizes_newline_recipients(monkeypatch):
    state = {}
    monkeypatch.setattr(create_coi.st, "session_state", state)

    create_coi._apply_holder_to_session(
        {
            "name": "Holder",
            "email": "one@example.com\ntwo@example.com",
        }
    )

    assert state["h_email"] == "one@example.com,two@example.com"


def test_single_coi_pdf_is_reused_until_inputs_change(monkeypatch):
    session_state = {}
    generated = []

    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            generated.append((policy_data, holder_data, desc_font_size))
            return f"pdf-{len(generated)}".encode()

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    workflow = _Workflow(_Generator)
    policy = {"policy_number": "P-1"}
    holder = {"name": "Holder One"}

    first = create_coi._get_or_generate_single_coi_pdf(
        policy, holder, 8, coi_workflow=workflow
    )
    second = create_coi._get_or_generate_single_coi_pdf(
        dict(policy), dict(holder), 8, coi_workflow=workflow
    )
    changed = create_coi._get_or_generate_single_coi_pdf(
        policy, {"name": "Holder Two"}, 8, coi_workflow=workflow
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
    workflow = _Workflow(_Generator)
    policy = {"policy_number": "P-1", "coi_type": "Additional Insured"}
    holder = {"name": "Holder One"}

    for _ in range(2):
        create_coi._get_or_generate_single_coi_pdf(
            dict(policy),
            dict(holder),
            8,
            coi_workflow=workflow,
            telemetry=telemetry,
            policy_id=42,
            coi_type="Additional Insured",
            selected_vehicle_count=2,
        )

    assert len(telemetry.events) == 1
    assert telemetry.events[0][0] == "coi_generated_single"
    assert telemetry.events[0][1]["status"] == "success"


def test_fragment_delegates_persisted_draft_actions(monkeypatch):
    received = []
    monkeypatch.setattr(
        create_coi, "_render_generated_coi_actions", lambda **kwargs: received.append(kwargs)
    )

    create_coi._render_generated_coi_actions_fragment.__wrapped__(
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        holder_name="Holder",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert received[0]["telemetry"] is None
    assert received[0]["holder_name"] == "Holder"
    assert received[0]["recipient_email"] == "holder@example.com"


def test_disconnected_gmail_actions_show_disabled_draft_without_connect_prompt(monkeypatch):
    events = []
    monkeypatch.setattr(create_coi.st, "session_state", {})
    monkeypatch.setattr(create_coi.st, "download_button", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        create_coi.st,
        "button",
        lambda label, **kwargs: events.append(("button", label)) or False,
    )
    monkeypatch.setattr(create_coi, "_gmail_credentials_for_current_user", lambda: None)
    monkeypatch.setattr(
        create_coi,
        "_render_gmail_connect_prompt",
        lambda: events.append(("prompt", "gmail")),
    )

    create_coi._render_generated_coi_actions(
        telemetry=None,
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        holder_name="Holder",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
    )

    assert ("button", "Create Gmail draft") in events
    assert ("prompt", "gmail") not in events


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
        None, "gmail_coi_draft_created", status="success"
    )

    assert events == [("gmail_coi_draft_created", {"status": "success"})]
    assert session.closed is True


def test_gmail_audit_records_ambiguous_operation_without_recipient(monkeypatch):
    session_state = SimpleNamespace(db_engine="engine")
    audit_records = []
    session = SimpleNamespace(closed=False)
    session.close = lambda: setattr(session, "closed", True)

    class _AuditService:
        def __init__(self, received_session):
            assert received_session is session

        def record(self, action, **kwargs):
            audit_records.append((action, kwargs))

    class _FragmentTelemetry:
        def __init__(self, received_session):
            assert received_session is session

        def record_event(self, *args, **kwargs):
            pass

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    monkeypatch.setattr(create_coi, "get_session", lambda engine: session)
    monkeypatch.setattr(create_coi, "AuditService", _AuditService)
    monkeypatch.setattr(create_coi, "TelemetryService", _FragmentTelemetry)
    monkeypatch.setattr(create_coi, "current_audit_actor", lambda state: None)

    create_coi._record_gmail_draft_event(
        None,
        "gmail_coi_draft_created",
        status="ambiguous",
        correlation_id="corr-1",
        metadata={"operation_id": "op-1", "attempt_count": 1},
    )

    action, values = audit_records[0]
    assert action == "gmail.draft_ambiguous"
    assert values["metadata"] == {
        "source": "gmail_api",
        "operation_id": "op-1",
        "attempt_count": 1,
    }
    assert "recipient" not in str(values).lower()


def test_single_preview_panel_shows_validation_before_viewer(monkeypatch):
    viewer_calls = []
    monkeypatch.setattr(create_coi, "pdf_viewer", lambda **kwargs: viewer_calls.append(kwargs))
    monkeypatch.setattr(create_coi, "_render_generated_coi_actions_fragment", lambda **kwargs: None)
    for name in ("markdown", "subheader", "error", "warning", "info"):
        monkeypatch.setattr(create_coi.st, name, lambda *args, **kwargs: None)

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


def test_single_preview_panel_passes_holder_to_delivery_fragment(monkeypatch):
    actions = []
    monkeypatch.setattr(create_coi, "pdf_viewer", lambda **kwargs: None)
    monkeypatch.setattr(
        create_coi,
        "_render_generated_coi_actions_fragment",
        lambda **kwargs: actions.append(kwargs),
    )
    for name in ("markdown", "subheader", "success", "caption"):
        monkeypatch.setattr(create_coi.st, name, lambda *args, **kwargs: None)

    create_coi._render_single_preview_panel(
        policy_id=42,
        insured_name="Insured",
        recipient_email="holder@example.com",
        holder_name="Holder",
        errors=[],
        warnings=[],
        pdf=b"%PDF-1.4 test",
        filename="COI.pdf",
        generation_error=None,
    )

    assert actions[0]["holder_name"] == "Holder"
