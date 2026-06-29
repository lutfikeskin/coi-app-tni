from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs, urlparse

from core.application.admin_service import AdminService
from core.application.coi_workflow import COIWorkflowService
from core.application.context import RequestContext
from core.application.policy_services import PolicyPersistenceService, PolicyQueryService
from core.application.telemetry_queries import TelemetryQueryService
from core.audit import AuditActor
from core.database import ApiUsage, AppEvent


def test_request_context_from_actor():
    actor = AuditActor(user_id=1, email="user@example.com", role="admin")

    ctx = RequestContext.from_actor(actor, correlation_id="evt_1", is_admin=True)

    assert ctx.actor == actor
    assert ctx.user_email == "user@example.com"
    assert ctx.correlation_id == "evt_1"
    assert ctx.is_admin is True


def test_policy_query_and_persistence_services_delegate_to_current_behavior(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    policy = persistence.create_policy_from_dict(
        {
            "policy_number": "DEC-100",
            "carrier_name": "Progressive",
            "insured_name": "Decoupled Logistics LLC",
            "policy_type": "commercial_auto",
        }
    )
    persistence.save_policy_object(policy)

    query = PolicyQueryService(mock_db_session)

    rows = query.search_policies("Decoupled", limit=10)
    assert [row.policy_number for row in rows] == ["DEC-100"]
    assert query.count_policies("Decoupled") == 1
    assert query.get_policy_by_number("DEC-100").insured_name == "Decoupled Logistics LLC"


def test_coi_workflow_helpers_match_current_coi_contract(mock_db_session):
    service = COIWorkflowService(session=mock_db_session)

    filename = service.safe_coi_pdf_filename('Acme: Logistics/Inc', 'Holder*Name?')
    assert filename == "COI - Acme Logistics Inc - Holder Name .pdf"

    subject = service.email_subject("Acme Logistics")
    assert subject == "COI for Acme Logistics - Truckers National Insurance \U0001f69a\U0001f4cb"

    url = service.gmail_compose_url("Acme Logistics", "ONE@example.com; two@example.com")
    query = parse_qs(urlparse(url).query)
    assert query["to"] == ["ONE@example.com,two@example.com"]
    assert query["su"] == [subject]

    errors, warnings = service.validate_generation(
        {
            "insured_name": "Acme Logistics",
            "carrier_name": "Carrier",
            "policy_number": "P1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "has_general_liability": True,
            "gl_limits_preset": "$1,000,000",
            "gl_general_aggregate": "$1,000,000",
            "has_auto_liability": False,
            "has_cargo": False,
            "naic_number": "",
            "insured_address": "",
        },
        {"name": "Holder"},
        "Certificate Holder",
        [],
    )
    assert errors == []
    assert "NAIC number is blank." in warnings
    assert "Insured address is blank." in warnings


def test_coi_workflow_prepares_draft_operation(mock_db_session):
    op = COIWorkflowService(session=mock_db_session).prepare_draft_operation(
        sender_email="sender@example.com",
        recipient_text="holder@example.com",
        subject="Subject",
        body_text="Body",
        attachment_bytes=b"%PDF-1.4",
        attachment_filename="coi.pdf",
        holder_name="Holder",
        policy_id=None,
        actor_user_id=None,
    )

    assert op.status == "prepared"
    assert op.holder_name == "Holder"
    assert op.recipients_json == ["holder@example.com"]
    assert op.attachment_sha256


def test_admin_service_resets_usage_and_records_events(mock_db_session):
    mock_db_session.add(
        ApiUsage(
            model_name="gemini-3.1-flash-lite",
            input_tokens=10,
            output_tokens=5,
            cost=0.1,
            status="success",
            request_type="extraction",
        )
    )
    mock_db_session.commit()

    result = AdminService(mock_db_session).reset_daily_usage_meter()

    assert result.success is True
    assert mock_db_session.query(ApiUsage).count() == 0
    assert mock_db_session.query(AppEvent).filter_by(event_name="admin_usage_reset").count() == 1


def test_telemetry_query_service_builds_dashboard_counts(mock_db_session):
    now = datetime.utcnow()
    mock_db_session.add_all(
        [
            AppEvent(
                timestamp=now,
                event_name="extraction_started",
                category="extraction",
                status="started",
            ),
            AppEvent(
                timestamp=now,
                event_name="extraction_completed",
                category="extraction",
                status="success",
                duration_ms=200,
            ),
            AppEvent(
                timestamp=now,
                event_name="coi_generated_single",
                category="coi",
                status="success",
                count_value=1,
            ),
            ApiUsage(
                timestamp=now,
                model_name="gemini-3.1-flash-lite",
                input_tokens=100,
                output_tokens=20,
                cost=0.02,
                status="success",
                request_type="extraction",
                latency_ms=300,
            ),
        ]
    )
    mock_db_session.commit()

    dashboard = TelemetryQueryService(mock_db_session).dashboard("Last 24 hours")

    assert dashboard.usage.calls == 1
    assert dashboard.extraction["total"] == 1
    assert dashboard.extraction["avg_duration_ms"] == 200
    assert dashboard.coi["total"] == 1
    assert dashboard.health_label == "Healthy"
