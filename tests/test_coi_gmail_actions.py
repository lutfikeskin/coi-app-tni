from types import SimpleNamespace

import views.create_coi as create_coi


class _Delivery:
    def __init__(self):
        self.events = []
        self.audit_records = []

    def record_telemetry(self, event_name, **kwargs):
        self.events.append((event_name, kwargs))

    def record_gmail_draft_event(self, event_name, **kwargs):
        self.events.append((event_name, kwargs))
        status = kwargs.get("status")
        audit_action = {
            "failure": "gmail.draft_failed",
            "ambiguous": "gmail.draft_ambiguous",
        }.get(status, "gmail.draft_created")
        self.audit_records.append(
            (
                audit_action,
                {
                    "metadata": {
                        "source": "gmail_api",
                        "operation_id": (kwargs.get("metadata") or {}).get("operation_id"),
                        "attempt_count": (kwargs.get("metadata") or {}).get("attempt_count"),
                    }
                },
            )
        )


class _Workflow:
    def __init__(self, generator_factory):
        self.generator = generator_factory()
        self.recorded_interests = []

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

    def record_generated_interest(self, interest, *, correlation_id=None):
        self.recorded_interests.append((interest, correlation_id))
        return SimpleNamespace(created=len(self.recorded_interests) == 1, interest_id=1)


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
    delivery = _Delivery()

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
            delivery=delivery,
            policy_id=42,
            coi_type="Additional Insured",
            selected_vehicle_count=2,
        )

    assert len(delivery.events) == 1
    assert delivery.events[0][0] == "coi_generated_single"
    assert delivery.events[0][1]["status"] == "success"


def test_generated_single_coi_preview_does_not_record_holder(monkeypatch):
    session_state = {}

    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            return b"pdf-bytes"

    monkeypatch.setattr(create_coi.st, "session_state", session_state)
    workflow = _Workflow(_Generator)
    kwargs = {
        "p_data": {"policy_number": "P-1", "coi_type": "Certificate Holder"},
        "h_data": {
            "name": "Delta Express INC",
            "address": "100 Main St",
            "city": "Dallas",
            "state": "TX",
            "zip": "75001",
        },
        "desc_font_size": 8,
        "insured_name": "W&G LOGISTIC NO LIMITS LLC",
        "holder_name": "Delta Express INC",
        "coi_workflow": workflow,
        "policy_id": 42,
        "coi_type": "Certificate Holder",
    }

    first = create_coi._generate_coi_preview_pdf(**kwargs)
    second = create_coi._generate_coi_preview_pdf(**kwargs)

    assert first[:2] == second[:2] == (b"pdf-bytes", "COI - W&G LOGISTIC NO LIMITS LLC - Delta Express INC.pdf")
    assert workflow.recorded_interests == []


def test_bulk_preview_can_skip_holder_persistence(monkeypatch):
    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            return b"pdf-bytes"

    monkeypatch.setattr(create_coi.st, "session_state", {})
    workflow = _Workflow(_Generator)
    result = create_coi._generate_coi_preview_pdf(
        p_data={"policy_number": "P-1", "coi_type": "Certificate Holder"},
        h_data={"name": "Preview Holder"},
        desc_font_size=8,
        insured_name="Insured",
        holder_name="Preview Holder",
        coi_workflow=workflow,
        policy_id=42,
        coi_type="Certificate Holder",
    )

    assert result[0] == b"pdf-bytes"
    assert workflow.recorded_interests == []


def test_fragment_delegates_persisted_draft_actions(monkeypatch):
    received = []
    monkeypatch.setattr(
        create_coi, "_render_generated_coi_actions", lambda **kwargs: received.append(kwargs)
    )

    ctx = SimpleNamespace(services=SimpleNamespace(), delivery=SimpleNamespace())
    create_coi._render_generated_coi_actions_fragment.__wrapped__(
        ctx=ctx,
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        holder_name="Holder",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
        generated_interest=SimpleNamespace(holder_name="Holder"),
    )

    assert received[0]["ctx"] is ctx
    assert received[0]["use_fragment_delivery"] is True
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
    ctx = SimpleNamespace(services=SimpleNamespace(), delivery=SimpleNamespace())
    monkeypatch.setattr(create_coi, "_gmail_credentials_for_current_user", lambda services: None)
    monkeypatch.setattr(
        create_coi,
        "_render_gmail_connect_prompt",
        lambda _services: events.append(("prompt", "gmail")),
    )

    create_coi._render_generated_coi_actions(
        ctx=ctx,
        policy_id=42,
        pdf=b"pdf",
        filename="coi.pdf",
        insured_name="Insured",
        holder_name="Holder",
        recipient_email="holder@example.com",
        key_suffix="single_current_42",
        generated_interest=SimpleNamespace(holder_name="Holder"),
    )

    assert ("button", "Create Gmail draft") in events
    assert ("prompt", "gmail") not in events


def test_fragment_telemetry_uses_and_closes_short_lived_session(monkeypatch):
    delivery = _Delivery()

    class _Runtime:
        @staticmethod
        def session_scope():
            from contextlib import contextmanager

            @contextmanager
            def _scope():
                yield object()

            return _scope()

    ctx = SimpleNamespace(
        runtime=_Runtime(),
        fresh_delivery=lambda _session: delivery,
    )
    create_coi._record_gmail_draft_event(
        ctx,
        None,
        "gmail_coi_draft_created",
        status="success",
    )

    assert delivery.events == [("gmail_coi_draft_created", {"status": "success"})]


def test_create_coi_gmail_draft_persists_interest_only_after_success(monkeypatch):
    from core.application.coi_workflow import COIGeneratedInterest
    from views.coi import coi_draft_flow

    recorded: list = []
    interest = COIGeneratedInterest(
        policy_id=1,
        holder_name="Holder Co",
        interest_type="Certificate Holder",
    )

    class _Ops:
        def enqueue(self, **kwargs):
            return SimpleNamespace(operation_uuid="op-1")

    monkeypatch.setattr(
        coi_draft_flow,
        "record_coi_interests",
        lambda ctx, interests, **kwargs: recorded.append(list(interests)),
    )
    monkeypatch.setattr(
        coi_draft_flow,
        "process_coi_gmail_draft",
        lambda **kwargs: SimpleNamespace(
            operation_uuid="op-1",
            status="failed",
            error_message="provider rejected",
        ),
    )

    failed = coi_draft_flow.create_coi_gmail_draft(
        ctx=SimpleNamespace(),
        operation_service=_Ops(),
        delivery=None,
        credentials={},
        sender_email="agent@example.com",
        recipient_text="holder@example.com",
        subject="COI",
        body_text="body",
        attachment_bytes=b"%PDF",
        attachment_filename="coi.pdf",
        holder_name="Holder Co",
        policy_id=1,
        actor_user_id=1,
        generated_interest=interest,
    )
    assert failed.status == "failed"
    assert recorded == []

    monkeypatch.setattr(
        coi_draft_flow,
        "process_coi_gmail_draft",
        lambda **kwargs: SimpleNamespace(
            operation_uuid="op-1",
            status="succeeded",
            error_message=None,
        ),
    )
    succeeded = coi_draft_flow.create_coi_gmail_draft(
        ctx=SimpleNamespace(),
        operation_service=_Ops(),
        delivery=None,
        credentials={},
        sender_email="agent@example.com",
        recipient_text="holder@example.com",
        subject="COI",
        body_text="body",
        attachment_bytes=b"%PDF",
        attachment_filename="coi.pdf",
        holder_name="Holder Co",
        policy_id=1,
        actor_user_id=1,
        generated_interest=interest,
    )
    assert succeeded.status == "succeeded"
    assert recorded == [[interest]]


def test_record_coi_download_records_audit_event():
    from views.coi.coi_draft_flow import record_coi_download

    class _CoiDelivery:
        def __init__(self):
            self.audit_calls = []

        def record_coi_audit(self, action, outcome, *, policy_id, metadata=None, correlation_id=None):
            self.audit_calls.append(
                (action, outcome, policy_id, metadata, correlation_id),
            )

    delivery = _CoiDelivery()

    class _Runtime:
        @staticmethod
        def session_scope():
            from contextlib import contextmanager

            @contextmanager
            def _scope():
                yield object()

            return _scope()

    ctx = SimpleNamespace(
        runtime=_Runtime(),
        fresh_delivery=lambda _session: delivery,
    )
    record_coi_download(ctx, 42, "single_pdf")

    assert delivery.audit_calls == [
        ("coi.downloaded", "success", 42, {"source": "single_pdf"}, None),
    ]


def test_gmail_audit_records_ambiguous_operation_without_recipient(monkeypatch):
    delivery = _Delivery()

    class _Runtime:
        @staticmethod
        def session_scope():
            from contextlib import contextmanager

            @contextmanager
            def _scope():
                yield object()

            return _scope()

    ctx = SimpleNamespace(
        runtime=_Runtime(),
        fresh_delivery=lambda _session: delivery,
    )
    create_coi._record_gmail_draft_event(
        ctx,
        None,
        "gmail_coi_draft_created",
        status="ambiguous",
        correlation_id="corr-1",
        metadata={"operation_id": "op-1", "attempt_count": 1},
    )

    action, values = delivery.audit_records[0]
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
        ctx=SimpleNamespace(services=SimpleNamespace()),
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
        ctx=SimpleNamespace(services=SimpleNamespace()),
        policy_id=42,
        insured_name="Insured",
        recipient_email="holder@example.com",
        holder_name="Holder",
        errors=[],
        warnings=[],
        pdf=b"%PDF-1.4 test",
        filename="COI.pdf",
        generation_error=None,
        generated_interest=SimpleNamespace(holder_name="Holder"),
    )

    assert actions[0]["holder_name"] == "Holder"
    assert actions[0]["generated_interest"].holder_name == "Holder"
