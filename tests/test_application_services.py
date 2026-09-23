from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import event

from core.application import backup_service as backup_service_module
from core.application.admin_service import AdminService
from core.application.backup_service import BackupService
from core.application.coi_delivery import COIDeliveryService
from core.application.coi_workflow import (
    COIGeneratedInterest,
    COIGenerationOptions,
    COIWorkflowService,
)
from core.application.context import RequestContext
from core.application.extraction_runs import ExtractionRunService
from core.application.policy_normalization import ACCOUNT_TYPE_BY_POLICY
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_query import PolicyQueryService
from core.application.policy_review import PolicyReviewService
from core.application.policy_service_support import compute_completeness_score
from core.application.portfolio import PortfolioService
from core.application.telemetry_queries import TelemetryQueryService
from core.audit import AuditActor
from core.backup_bundle import BackupBundleError
from core.database import (
    AdditionalInterest,
    ApiUsage,
    AppEvent,
    AppUser,
    AuditEvent,
    Coverage,
    Customer,
    CustomerEntity,
    DocumentIssuance,
    Driver,
    Policy,
    PolicyRevision,
    Vehicle,
    get_session,
    init_db,
)
from core.history_model import PolicyHistory
from core.platform.runtime import AppRuntime
from tests.baseline_fixtures import seed_policy_master_term_and_baseline
from tests.policy_app import PolicyService


def test_request_context_from_actor():
    actor = AuditActor(user_id=1, email="user@example.com", role="admin")

    ctx = RequestContext.from_actor(actor, correlation_id="evt_1", is_admin=True)

    assert ctx.actor == actor
    assert ctx.user_email == "user@example.com"
    assert ctx.correlation_id == "evt_1"
    assert ctx.is_admin is True


def test_policy_query_and_persistence_services_own_current_behavior(mock_db_session):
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


def test_policy_query_for_edit_eager_loads_complete_dialog_graph(mock_db_session):
    policy = Policy(policy_number="EDIT-100", insured_name="Editable Insured")
    policy.vehicles.append(Vehicle(make="Ford", vin="1FTBW1X80MKA12345"))
    policy.drivers.append(Driver(full_name="Editable Driver"))
    policy.coverages.append(Coverage(type="Auto Liability"))
    policy.additional_interests.append(
        AdditionalInterest(name="Certificate Holder", interest_type="Certificate Holder")
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    mock_db_session.add(
        PolicyHistory(
            policy_id=policy.id,
            source="Manual_Edit",
            event_type="POLICY_EDIT",
            policy_version=1,
            changes=[],
        )
    )
    mock_db_session.commit()

    loaded = PolicyQueryService(mock_db_session).get_policy_for_edit(policy.id)
    mock_db_session.expunge_all()

    assert loaded.policy_number == "EDIT-100"
    assert [row.full_name for row in loaded.drivers] == ["Editable Driver"]
    assert [row.make for row in loaded.vehicles] == ["Ford"]
    assert [row.type for row in loaded.coverages] == ["Auto Liability"]
    assert [row.name for row in loaded.additional_interests] == ["Certificate Holder"]
    assert [row.policy_version for row in loaded.history] == [1]


def test_policy_service_facade_uses_split_services(mock_db_session):
    facade = PolicyService(mock_db_session)

    assert isinstance(facade._query, PolicyQueryService)
    assert isinstance(facade._persistence, PolicyPersistenceService)
    assert facade.count_policies("missing") == 0


def _review_extraction(
    *,
    policy_number: str = "REV-100",
    carrier_name: str = "Review Carrier",
    insured_name: str = "Review Logistics LLC",
    premium: str = "$100",
) -> dict:
    return {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "policy_number": policy_number,
            "carrier_name": carrier_name,
            "insured_name": insured_name,
            "premium": premium,
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }


def test_policy_review_get_policy_by_number_exact_match(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="END-PARENT.1",
            carrier_name="Review Carrier",
            insured_name="Endorsement Parent LLC",
        )
    )
    mock_db_session.commit()

    found = PolicyReviewService(mock_db_session).get_policy_by_number("END-PARENT.1")

    assert found is not None
    assert found.policy_number == "END-PARENT.1"


def test_policy_review_preview_detects_existing_policy(mock_db_session):
    mock_db_session.add(
        Policy(
            policy_number="REV-EXISTING",
            carrier_name="Review Carrier",
            insured_name="Review Logistics LLC",
        )
    )
    mock_db_session.commit()

    preview = PolicyReviewService(mock_db_session).preview(
        _review_extraction(policy_number="REV-EXISTING")
    )

    assert preview.has_existing_policy is True
    assert preview.duplicate_action == "update_existing"
    assert preview.diff_preview is not None


def test_policy_review_save_reviewed_copies_payload_and_sets_duplicate_action(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    created = review.save_reviewed(_review_extraction(policy_number="REV-SAVE", premium="$100"))
    assert created.success is True
    existing = mock_db_session.query(Policy).filter_by(policy_number="REV-SAVE").one()
    payload = _review_extraction(policy_number="REV-SAVE", premium="$250")

    result = review.save_reviewed(
        payload,
        has_existing_policy=True,
    )

    mock_db_session.refresh(existing)
    assert result.success is True
    assert result.duplicate_action == "update_existing"
    assert result.updated_existing is True
    assert existing.premium == "$250"
    assert "_duplicate_action" not in payload


def test_policy_review_owns_one_central_commit(mock_db_session, monkeypatch):
    review = PolicyReviewService(mock_db_session)
    persistence_calls = []
    commit_calls = []
    rollback_calls = []

    def persist(_payload, *, commit, review_identity, prepared_preview):
        persistence_calls.append((commit, review_identity.has_decision))
        return True, "Saved successfully"

    monkeypatch.setattr(review.persistence, "save_policy_from_extraction", persist)
    monkeypatch.setattr(mock_db_session, "commit", lambda: commit_calls.append(True))
    monkeypatch.setattr(mock_db_session, "rollback", lambda: rollback_calls.append(True))

    result = review.save_reviewed(_review_extraction(policy_number="REV-COMMIT"))

    assert result.success is True
    assert persistence_calls == [(False, False)]
    assert commit_calls == [True]
    assert rollback_calls == []


def test_final_dates_zero_deductible_and_extras_survive_save(mock_db_session):
    import copy
    import json

    from core.application.errors import ApplicationValidationError
    from modules.extraction.extraction_response import clean_coverage_zeros

    review = PolicyReviewService(mock_db_session)
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "declarations_page"},
        "policy": {
            "policy_number": "FINAL-1",
            "insured_name": "Test Fleet",
            "effective_date": "03/04/2026",
            "expiration_date": "03/04/2027",
            "um_stacked_effective_limit": 1000000,
        },
        "coverages": [{"coverage_code": "COMP", "deductible": 0}],
        "compliance": {"additional_insured": True},
        "extraction_audit": {"ontology_notes": ["reviewed"]},
        "product_extensions": {"commercial_auto.test_marker": "retained"},
    }
    clean_coverage_zeros(payload["coverages"])
    assert payload["coverages"][0]["deductible"] == 0
    invalid = copy.deepcopy(payload)
    invalid["policy"]["expiration_date"] = "03/04/2025"
    with pytest.raises(ApplicationValidationError):
        review.save_reviewed(invalid)
    assert mock_db_session.query(Policy).count() == 0

    assert review.save_reviewed(payload).success
    mock_db_session.expire_all()
    policy = mock_db_session.query(Policy).one()
    assert policy.effective_date.isoformat() == "2026-03-04"
    assert policy.coverages[0].deductible == 0
    extras = json.loads(policy.extraction_extras)
    assert extras["compliance"] == payload["compliance"]
    assert extras["policy_ontology"]["um_stacked_effective_limit"] == 1000000
    assert extras["product_extensions"] == payload["product_extensions"]
    extras["other_module"] = {"keep": True}
    extras["coverages_ontology"][0]["vehicle_vin"] = float("nan")
    policy.extraction_extras = json.dumps(extras)
    mock_db_session.commit()
    payload["policy"]["insured_name"] = "Corrected Fleet"
    payload["compliance"] = {"additional_insured": False}
    assert review.save_reviewed(payload).success
    mock_db_session.expire_all()
    extras = json.loads(mock_db_session.query(Policy).one().extraction_extras)
    assert extras["compliance"] == payload["compliance"]
    assert extras["other_module"] == {"keep": True}
    assert extras["coverages_ontology"][0]["vehicle_vin"] is None
    assert extras["product_extensions"] == payload["product_extensions"]
    preview = review.preview(payload)
    assert not preview.diff_preview["is_changed"]
    assert review.save_reviewed(payload).no_change


def test_policy_review_does_not_implement_projection_persistence():
    from core.application.policy_persistence import PolicyPersistenceService

    assert not hasattr(PolicyReviewService, "_write_reviewed_create")
    assert not hasattr(PolicyReviewService, "_write_reviewed_update")
    assert not hasattr(PolicyReviewService, "_persist_canonical_projection")
    assert hasattr(PolicyPersistenceService, "_persist_canonical_projection")


def test_policy_review_commit_false_propagates_failure_without_rollback(
    mock_db_session,
    monkeypatch,
):
    from core.application.canonical_policy_writer import UnsuccessfulProjectionError

    review = PolicyReviewService(mock_db_session)
    rollback_calls = []

    monkeypatch.setattr(
        review.persistence,
        "save_policy_from_extraction",
        lambda _payload, *, commit, review_identity, prepared_preview: (
            False,
            "projection rejected",
        ),
    )
    monkeypatch.setattr(mock_db_session, "rollback", lambda: rollback_calls.append(True))

    with pytest.raises(UnsuccessfulProjectionError, match="projection rejected"):
        review.save_reviewed(
            _review_extraction(policy_number="REV-UOW-FAIL"),
            commit=False,
        )

    assert rollback_calls == []


def test_reviewed_coi_summary_saves_as_single_policy_update(mock_db_session):
    review = PolicyReviewService(mock_db_session)
    created = review.save_reviewed(
        {
            "classification": {"policy_type": "commercial_auto", "document_type": "memorandum"},
            "policy": {
                "policy_number": "OWENS-1",
                "carrier_name": "Old Carrier",
                "insured_name": "Owens Logistics",
                "premium": "$100",
            },
            "vehicles": [],
            "drivers": [],
            "coverages": [],
            "additional_interests": [],
        }
    )
    assert created.success is True
    existing = mock_db_session.query(Policy).filter_by(policy_number="OWENS-1").one()
    payload = {
        "classification": {"policy_type": "commercial_auto", "document_type": "memorandum"},
        "document_type": "memorandum",
        "policy_data_source": "coi_summary",
        "policy": {
            "policy_number": "OWENS-1",
            "carrier_name": "New Carrier",
            "insured_name": "Owens Logistics",
            "premium": "$250",
        },
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "OWENS-1",
                    "carrier_name": "Old Carrier",
                    "insured_name": "Owens Logistics",
                    "premium": "$100",
                }
            ]
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
    }

    result = PolicyReviewService(mock_db_session).save_reviewed(
        payload,
        has_existing_policy=True,
        duplicate_action="update_existing",
    )

    mock_db_session.refresh(existing)
    assert result.success is True
    assert "COI summary save skipped" not in result.message
    assert existing.carrier_name == "New Carrier"
    assert existing.premium == "$250"


def test_policy_review_bulk_save_counts_new_updated_skipped_and_review(mock_db_session):
    upd = Policy(
        policy_number="BULK-UPD",
        carrier_name="Carrier A",
        insured_name="Existing Update LLC",
        premium="$100",
    )
    conflict = Policy(
        policy_number="BULK-CONFLICT",
        carrier_name="Carrier A",
        insured_name="Conflict LLC",
    )
    mock_db_session.add_all([upd, conflict])
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, upd)
    seed_policy_master_term_and_baseline(mock_db_session, conflict)

    result = PolicyReviewService(mock_db_session).save_extracted_batch(
        [
            {
                "filename": "skip.pdf",
                "data": {"extractable": False, "message": "not a policy"},
            },
            {
                "filename": "conflict.pdf",
                "data": _review_extraction(
                    policy_number="BULK-CONFLICT",
                    carrier_name="Carrier B",
                    insured_name="Conflict LLC",
                ),
            },
            {
                "filename": "update.pdf",
                "data": _review_extraction(
                    policy_number="BULK-UPD",
                    carrier_name="Carrier A",
                    insured_name="Existing Update LLC",
                    premium="$200",
                ),
            },
            {
                "filename": "new.pdf",
                "data": _review_extraction(
                    policy_number="BULK-NEW",
                    insured_name="Brand New LLC",
                ),
            },
        ]
    )

    assert result.processed_count == 1
    assert result.updated_count == 1
    assert result.skipped_count == 2
    assert [item["filename"] for item in result.review_items] == ["conflict.pdf"]
    assert "**1** new policy saved" in result.summary_message
    assert "**1** existing policy updated" in result.summary_message


def test_policy_review_manual_save_preserves_account_type_behavior(mock_db_session):
    service = PolicyReviewService(mock_db_session)
    payload = {
        "policy_number": "MANUAL-REV",
        "carrier_name": "Manual Carrier",
        "insured_name": "Manual Insured",
        "policy_type": "personal_auto",
        "account_type": ACCOUNT_TYPE_BY_POLICY.get("personal_auto", "Commercial"),
    }

    success, message = service.save_manual_policy(payload)

    saved = mock_db_session.query(Policy).filter_by(policy_number="MANUAL-REV").one()
    assert success is True
    assert message == "Saved policy manually."
    assert saved.account_type == "Personal"


def _portfolio_customer_with_entity(mock_db_session, name="Owner", source="extraction"):
    customer = Customer(full_name=name)
    mock_db_session.add(customer)
    mock_db_session.flush()
    mock_db_session.add(
        CustomerEntity(
            customer_id=customer.id,
            entity_name=name,
            entity_type="personal",
            is_primary=True,
            source=source,
        )
    )
    return customer


def _portfolio_policy(mock_db_session, customer, number, **overrides):
    data = {
        "customer_id": customer.id if customer else None,
        "policy_number": number,
        "insured_name": customer.full_name if customer else "Portfolio Insured",
        "carrier_name": "Portfolio Carrier",
        "premium": "$1,200.00",
        "expiration_date": date.today() + timedelta(days=10),
    }
    data.update(overrides)
    policy = Policy(**data)
    mock_db_session.add(policy)
    mock_db_session.flush()
    return policy


def test_portfolio_dashboard_data_includes_totals_usage_and_buckets(mock_db_session):
    customer = _portfolio_customer_with_entity(mock_db_session, "Portfolio Owner")
    soon = _portfolio_policy(mock_db_session, customer, "PORT-SOON")
    later = _portfolio_policy(
        mock_db_session,
        customer,
        "PORT-LATER",
        premium="$300",
        expiration_date=date.today() + timedelta(days=45),
    )
    mock_db_session.add(Vehicle(policy_id=soon.id, vin="1M8GDM9AXKP042788"))
    mock_db_session.add(
        ApiUsage(
            timestamp=datetime.utcnow(),
            model_name="gemini-3.1-flash-lite",
            input_tokens=100,
            output_tokens=20,
            cost=0.25,
            status="success",
            request_type="extraction",
        )
    )
    mock_db_session.commit()

    statements: list[str] = []
    engine = mock_db_session.get_bind()

    def capture_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture_statement)
    try:
        dashboard = PortfolioService(mock_db_session).dashboard()
    finally:
        event.remove(engine, "before_cursor_execute", capture_statement)

    assert dashboard.total_policies == 2
    assert dashboard.total_vehicles == 1
    assert dashboard.total_premium == 1500.0
    assert dashboard.daily_spend == 0.25
    assert [policy.policy_number for policy in dashboard.expiring_soon] == ["PORT-SOON"]
    assert [policy.policy_number for policy in dashboard.expiring_later] == ["PORT-LATER"]
    assert dashboard.carrier_distribution == {"Portfolio Carrier": 2}
    assert dashboard.recent_policies
    assert len(statements) == 7


def test_portfolio_customer_search_and_count_respect_orphan_filter(mock_db_session):
    active = _portfolio_customer_with_entity(mock_db_session, "Active Portfolio")
    orphan = _portfolio_customer_with_entity(mock_db_session, "Orphan Portfolio")
    _portfolio_policy(mock_db_session, active, "PORT-ACTIVE")
    mock_db_session.commit()

    query = PolicyQueryService(mock_db_session)

    assert [c.full_name for c in query.search_customers(None)] == ["Active Portfolio"]
    assert [c.full_name for c in query.search_customers(None, orphan_filter="orphans")] == [
        "Orphan Portfolio"
    ]
    assert query.count_customers(None, orphan_filter="all") == 2
    assert query.count_customers("Active", orphan_filter="all") == 1


def test_portfolio_delete_policy_returns_customer_cleanup_shape(mock_db_session):
    customer = _portfolio_customer_with_entity(mock_db_session, "Delete Portfolio")
    policy = _portfolio_policy(mock_db_session, customer, "PORT-DEL")
    mock_db_session.commit()

    result = PolicyPersistenceService(mock_db_session).delete_policy(policy)

    assert result["deleted_policy_number"] == "PORT-DEL"
    assert result["customer_cleanup"]["deleted"] is True
    assert mock_db_session.query(Policy).count() == 0
    assert mock_db_session.query(Customer).count() == 0


def test_coi_workflow_helpers_match_current_coi_contract(mock_db_session):
    service = COIWorkflowService(session=mock_db_session)

    filename = service.safe_coi_pdf_filename("Acme: Logistics/Inc", "Holder*Name?")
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


def test_coi_workflow_records_generated_interest_idempotently(mock_db_session):
    policy = Policy(
        policy_number="COI-INTEREST-1",
        insured_name="W&G LOGISTIC NO LIMITS LLC",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    actor = AuditActor(user_id=None, email="agent@example.com", role="user")
    service = COIWorkflowService(session=mock_db_session, actor=actor)
    request = COIGeneratedInterest(
        policy_id=policy.id,
        holder_name=" Delta Express INC ",
        address="100 Main St",
        city="Dallas",
        state="TX",
        zip_code="75001",
        interest_type="Certificate Holder",
    )

    created = service.record_generated_interest(request, correlation_id="coi_test")
    duplicate = service.record_generated_interest(
        COIGeneratedInterest(
            policy_id=policy.id,
            holder_name="delta express inc",
            address="100 MAIN ST",
            city="DALLAS",
            state="tx",
            zip_code="75001",
            interest_type="certificate holder".title(),
        ),
        correlation_id="coi_retry",
    )

    mock_db_session.refresh(policy)
    assert created.created is True
    assert duplicate.created is False
    assert duplicate.interest_id == created.interest_id
    assert [(row.name, row.address, row.interest_type) for row in policy.additional_interests] == [
        ("Delta Express INC", "100 Main St\nDallas, TX 75001", "Certificate Holder")
    ]
    # M15: COI-generated interest changes now create a PolicyRevision, not PolicyHistory.
    # The fixture supplies the deployment-time M5 baseline explicitly.
    assert mock_db_session.query(PolicyHistory).count() == 0
    assert mock_db_session.query(PolicyRevision).count() == 2
    events = (
        mock_db_session.query(AuditEvent).filter_by(action="coi.additional_interest_recorded").all()
    )
    assert len(events) == 1
    assert events[0].metadata_json == {
        "coi_type": "Certificate Holder",
        "status": "created",
    }


def test_coi_workflow_records_each_certificate_print(mock_db_session):
    policy = Policy(
        policy_number="COI-PRINT-1",
        insured_name="W&G LOGISTIC NO LIMITS LLC",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = COIWorkflowService(
        session=mock_db_session,
        actor=AuditActor(user_id=None, email="agent@example.com", role="user"),
    )
    request = COIGeneratedInterest(
        policy_id=policy.id,
        holder_name="Delta Express INC",
        address="100 Main St",
        city="Dallas",
        state="TX",
        zip_code="75001",
        interest_type="Certificate Holder",
    )

    first = service.record_generated_interest(request)
    service.record_certificate_issuance(
        request, interest_id=first.interest_id, delivery_channel="single_pdf"
    )
    second = service.record_generated_interest(request)
    service.record_certificate_issuance(
        request, interest_id=second.interest_id, delivery_channel="gmail_draft"
    )

    rows = mock_db_session.query(DocumentIssuance).order_by(DocumentIssuance.id).all()
    assert second.created is False
    assert len(policy.additional_interests) == 1
    assert len(rows) == 2
    assert [row.delivery_channel for row in rows] == ["single_pdf", "gmail_draft"]
    assert rows[0].holder_name_key == rows[1].holder_name_key
    assert rows[0].document_kind == "certificate_of_insurance"


def test_coi_workflow_preserves_manual_interests_and_distinguishes_type(mock_db_session):
    policy = Policy(policy_number="COI-INTEREST-2", insured_name="Acme")
    policy.additional_interests.append(
        AdditionalInterest(name="Manual Bank", address="1 Bank Way", interest_type="Loss Payee")
    )
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    service = COIWorkflowService(
        session=mock_db_session,
        actor=AuditActor(user_id=None, email="agent@example.com"),
    )

    for interest_type in ("Certificate Holder", "Additional Insured", "Lienholder"):
        service.record_generated_interest(
            COIGeneratedInterest(
                policy_id=policy.id,
                holder_name="Delta Express INC",
                interest_type=interest_type,
            )
        )

    mock_db_session.refresh(policy)
    assert {(row.name, row.interest_type) for row in policy.additional_interests} == {
        ("Manual Bank", "Loss Payee"),
        ("Delta Express INC", "Certificate Holder"),
        ("Delta Express INC", "Additional Insured"),
        ("Delta Express INC", "Lienholder"),
    }


def test_coi_workflow_rejects_invalid_interest_mutations(mock_db_session):
    policy = Policy(policy_number="COI-INTEREST-3", insured_name="Acme")
    mock_db_session.add(policy)
    mock_db_session.commit()
    seed_policy_master_term_and_baseline(mock_db_session, policy)
    valid = COIGeneratedInterest(policy_id=policy.id, holder_name="Holder")

    with pytest.raises(ValueError, match="database session"):
        COIWorkflowService(actor=AuditActor(None, "agent@example.com")).record_generated_interest(
            valid
        )
    without_actor = COIWorkflowService(session=mock_db_session).record_generated_interest(valid)
    assert without_actor.created is True
    with pytest.raises(ValueError, match="Holder name"):
        COIWorkflowService(
            session=mock_db_session, actor=AuditActor(None, "agent@example.com")
        ).record_generated_interest(COIGeneratedInterest(policy_id=policy.id, holder_name="  "))
    with pytest.raises(ValueError, match="Unsupported"):
        COIWorkflowService(
            session=mock_db_session, actor=AuditActor(None, "agent@example.com")
        ).record_generated_interest(
            COIGeneratedInterest(
                policy_id=policy.id,
                holder_name="Holder",
                interest_type="Loss Payee",
            )
        )
    with pytest.raises(ValueError, match="Policy not found"):
        COIWorkflowService(
            session=mock_db_session, actor=AuditActor(None, "agent@example.com")
        ).record_generated_interest(
            COIGeneratedInterest(policy_id=policy.id + 1000, holder_name="Holder")
        )

    service = COIWorkflowService(session=mock_db_session)
    reefer_errors, reefer_warnings = service.validate_generation(
        {
            "insured_name": "Acme Logistics",
            "carrier_name": "Carrier",
            "policy_number": "P1",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "has_general_liability": False,
            "has_auto_liability": False,
            "has_cargo": True,
            "cargo_limit": "$100,000",
            "has_reefer": True,
            "reefer_limit": "",
            "reefer_deductible": "",
            "naic_number": "12345",
            "insured_address": "1 Main",
        },
        {"name": "Holder"},
        "Additional Insured",
        [],
    )
    assert "Reefer Breakdown is selected but reefer limit is missing." in reefer_errors
    assert any("Reefer Breakdown deductible is missing" in w for w in reefer_warnings)


def test_coi_workflow_default_description_matches_create_coi_modes():
    service = COIWorkflowService()
    vehicle = Vehicle(
        year=2024,
        make="Freightliner",
        model="Cascadia",
        vin="3AKJHHDR1RSAB1234",
    )
    policy = Policy(
        policy_number="COI-DESC-1",
        insured_name="Acme Logistics",
        carrier_name="Carrier",
        policy_type="commercial_auto",
        vehicles=[vehicle],
    )

    additional = service.default_description(
        policy,
        "Additional Insured",
        [],
        "Holder LLC",
    )
    certificate_holder = service.default_description(
        policy,
        "Certificate Holder",
        [],
        "Holder LLC",
    )
    lienholder = service.default_description(
        policy,
        "Lienholder",
        [vehicle],
        "Bank LLC",
    )

    assert "Vehicle List: 2024 Freightliner Cascadia 3AKJHHDR1RSAB1234" in additional
    assert "Radius of Operation: Unlimited" in additional
    assert "Certificate Holder is also listed as an additional insured" in additional

    assert "Radius of Operation: Unlimited" in certificate_holder
    assert "also listed as an additional insured" not in certificate_holder

    assert "Vehicle List:" not in lienholder
    assert "Bank LLC is also listed as a Loss Payee" in lienholder
    assert "2024 Freightliner Cascadia (VIN: 3AKJHHDR1RSAB1234)" in lienholder
    assert "Comp Ded: \u2014 / Coll Ded: \u2014" in lienholder


def test_coi_workflow_purge_expired_drafts_requires_and_uses_session(mock_db_session):
    with pytest.raises(ValueError, match="database session"):
        COIWorkflowService().purge_expired_drafts()

    assert COIWorkflowService(session=mock_db_session).purge_expired_drafts() == 0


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


def test_coi_workflow_generates_from_payload_and_prepares_bulk_pdf():
    generated = []

    class _Generator:
        def generate_coi(self, policy_data, holder_data, desc_font_size):
            generated.append((policy_data, holder_data, desc_font_size))
            return b"%PDF-test"

    service = COIWorkflowService(generator_factory=_Generator)
    policy_data = {
        "insured_name": "Acme Logistics",
        "carrier_name": "Carrier",
        "policy_number": "P1",
        "effective_date": "2026-01-01",
        "expiration_date": "2027-01-01",
        "has_general_liability": False,
        "has_auto_liability": False,
        "has_cargo": False,
    }
    holder = {"name": "Holder"}

    result = service.generate_pdf_from_payload(
        policy_data,
        holder,
        COIGenerationOptions(desc_font_size=9),
    )
    bulk = service.prepare_bulk_pdf(
        policy_data=policy_data,
        holder_data=holder,
        insured_name="Acme Logistics",
        holder_name="Holder",
        recipient_email="holder@example.com",
        coi_type="Certificate Holder",
        selected_vehicles=[],
        desc_font_size=9,
    )

    assert result.pdf == b"%PDF-test"
    assert result.signature
    assert bulk.pdf == b"%PDF-test"
    assert bulk.filename == "COI - Acme Logistics - Holder.pdf"
    assert bulk.errors == []
    assert generated[0][2] == 9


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


def test_admin_service_can_skip_empty_retention_audit(mock_db_session):
    result = AdminService(mock_db_session).purge_audit(
        retention_days=365,
        record_when_empty=False,
    )

    assert result.success is True
    assert result.count == 0
    assert mock_db_session.query(AppEvent).count() == 0


def test_admin_service_approves_denies_users_and_records_audit(mock_db_session):
    admin = AppUser(email="owner@example.com", role="admin", status="approved")
    pending = AppUser(email="pending@example.com", role="user", status="pending")
    denied_candidate = AppUser(email="deny@example.com", role="user", status="pending")
    mock_db_session.add_all([admin, pending, denied_candidate])
    mock_db_session.commit()

    service = AdminService(mock_db_session)
    overview = service.user_approval_overview("owner@example.com")

    assert {user.email for user in overview.pending} == {
        "deny@example.com",
        "pending@example.com",
    }
    assert overview.admin_actor.email == "owner@example.com"

    approved = service.approve_app_user(pending.id, "owner@example.com")
    denied = service.deny_app_user(denied_candidate.id, "owner@example.com")

    assert approved.success is True
    assert denied.success is True
    assert pending.status == "approved"
    assert denied_candidate.status == "denied"
    actions = {action for (action,) in mock_db_session.query(AuditEvent.action).all()}
    assert {"admin.user_approved", "admin.user_denied"} <= actions


def test_admin_service_records_api_key_update(mock_db_session):
    actor = AuditActor(user_id=None, email="owner@example.com", role="admin")

    result = AdminService(mock_db_session, actor=actor).record_api_key_updated()

    event = mock_db_session.query(AuditEvent).filter_by(action="admin.api_key_updated").one()
    assert result.success is True
    assert event.actor_email == "owner@example.com"
    assert event.object_id == "gemini_api_key"


def test_audit_service_filter_options_and_export_recording(mock_db_session):
    actor = AuditActor(user_id=None, email="auditor@example.com", role="admin")
    service = AdminService(mock_db_session, actor=actor).audit
    service.record(
        "policy.saved",
        category="policy",
        outcome="success",
        actor=actor,
        object_type="policy",
        object_id="P1",
    )

    options = service.filter_options()
    service.record_export(actor=actor)
    exported = service.export_sanitized(action="policy.saved")

    assert options.actions == ["policy.saved"]
    assert options.categories == ["policy"]
    assert options.outcomes == ["success"]
    assert options.users == ["auditor@example.com"]
    assert options.object_types == ["policy"]
    assert b"policy.saved" in exported
    assert mock_db_session.query(AuditEvent).filter_by(action="audit.exported").count() == 1


def _source_db_bytes(tmp_path, policy_number="OPS-IMPORT") -> bytes:
    source_path = tmp_path / "source.db"
    engine = init_db(str(source_path))
    session = get_session(engine)
    try:
        customer = Customer(full_name="Operations Import")
        session.add(customer)
        session.flush()
        session.add(
            Policy(
                customer_id=customer.id,
                policy_number=policy_number,
                insured_name="Operations Import",
                carrier_name="Operations Carrier",
                effective_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
            )
        )
        session.commit()
    finally:
        session.close()
        engine.dispose()
    return source_path.read_bytes()


def test_backup_service_previews_merges_database_bytes_and_cleans_temp(
    mock_db_session,
    tmp_path,
    monkeypatch,
):
    created_paths: list[str] = []
    real_mkstemp = backup_service_module.tempfile.mkstemp

    def fake_mkstemp(*, suffix):
        fd, path = real_mkstemp(suffix=suffix, dir=tmp_path)
        created_paths.append(path)
        return fd, path

    monkeypatch.setattr(backup_service_module.tempfile, "mkstemp", fake_mkstemp)
    service = BackupService(mock_db_session)
    data = _source_db_bytes(tmp_path)

    preview = service.preview_database_import(data)
    result = service.merge_database_import(data)

    assert preview.policy_count == 1
    assert result.imported_policies == 1
    assert mock_db_session.query(Policy).filter_by(policy_number="OPS-IMPORT").count() == 1
    assert created_paths
    assert all(not Path(path).exists() for path in created_paths)
    assert mock_db_session.query(AppEvent).filter_by(event_name="admin_database_merge").count() == 1
    assert (
        mock_db_session.query(AuditEvent).filter_by(action="admin.database_imported").count() == 1
    )


def test_backup_export_audit_uses_fresh_session_after_close(mock_db_session):
    """Mirrors settings download on_click: closed modal session must not block audit writes."""
    actor = AuditActor(user_id=1, email="admin@example.com", role="admin")
    engine = mock_db_session.get_bind()
    runtime = AppRuntime(engine=engine)

    stale = BackupService(mock_db_session, actor=actor)
    stale.record_backup_export(
        "admin.backup_exported",
        "success",
        {"source": "unified_backup"},
    )
    mock_db_session.close()

    with runtime.session_scope() as fresh_session:
        runtime.backup(fresh_session, actor=actor).record_backup_export(
            "admin.holder_exported",
            "success",
            {"source": "holder_library"},
        )

    verify = get_session(engine)
    try:
        actions = {
            row.action
            for row in verify.query(AuditEvent).filter(
                AuditEvent.action.in_(("admin.backup_exported", "admin.holder_exported"))
            )
        }
        assert actions == {"admin.backup_exported", "admin.holder_exported"}
    finally:
        verify.close()


def test_prepare_unified_backup_file_writes_disk_not_session_bytes(tmp_path):
    """Prepared backup metadata is path-only; zip bytes live on disk until cleanup."""
    db_path = tmp_path / "insurance_data.db"
    engine = init_db(str(db_path))
    cache_dir = tmp_path / "backups"
    session = get_session(engine)
    try:
        service = BackupService(
            session,
            db_path=db_path,
            prepared_backup_dir=cache_dir,
        )
        prepared = service.prepare_unified_backup_file()
        session_meta = {
            "path": str(prepared.path),
            "filename": prepared.filename,
            "size_bytes": prepared.size_bytes,
        }
        assert "zip_bytes" not in session_meta
        assert all(not isinstance(value, (bytes, bytearray)) for value in session_meta.values())
        assert prepared.path.is_file()
        assert prepared.path.parent == cache_dir
        assert prepared.size_bytes == prepared.path.stat().st_size
        assert prepared.size_bytes > 0

        read_back = service.read_prepared_backup_bytes(prepared.path)
        assert len(read_back) == prepared.size_bytes

        service.cleanup_prepared_backup(prepared.path)
        assert not prepared.path.exists()
        service.cleanup_prepared_backup(prepared.path)  # idempotent
    finally:
        session.close()
        engine.dispose()


def test_prepare_unified_backup_file_enforces_size_ceiling(tmp_path, monkeypatch):
    db_path = tmp_path / "insurance_data.db"
    engine = init_db(str(db_path))
    session = get_session(engine)
    try:
        service = BackupService(
            session,
            db_path=db_path,
            prepared_backup_dir=tmp_path / "backups",
        )
        monkeypatch.setattr(
            service,
            "build_unified_backup",
            lambda: b"x" * 100,
        )
        with pytest.raises(BackupBundleError, match="exceeds"):
            service.prepare_unified_backup_file(max_bytes=50)
    finally:
        session.close()
        engine.dispose()


def test_backup_service_unified_import_failure_records_audit_and_telemetry(mock_db_session):
    service = BackupService(mock_db_session)

    with pytest.raises(BackupBundleError):
        service.import_unified_backup(b"not a zip")

    assert mock_db_session.query(AuditEvent).filter_by(action="admin.backup_imported").count() == 1
    assert (
        mock_db_session.query(AppEvent).filter_by(event_name="admin_app_backup_merge").count() == 1
    )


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


def test_telemetry_query_service_exposes_view_dataframes(mock_db_session):
    now = datetime.utcnow()
    mock_db_session.add_all(
        [
            AppEvent(
                timestamp=now,
                event_name="extraction_failed",
                category="extraction",
                status="failure",
                message="failed",
            ),
            ApiUsage(
                timestamp=now,
                model_name="gemini-3.1-flash-lite",
                input_tokens=10,
                output_tokens=2,
                cost=0.01,
                status="failure",
                request_type="extraction",
                error_message="timeout",
                latency_ms=50,
            ),
        ]
    )
    mock_db_session.commit()

    service = TelemetryQueryService(mock_db_session)
    window = service.build_window("Last 24 hours")

    by_type = service.usage_by_type_dataframe(window)
    incidents = service.incident_dataframe(window)
    summary = service.event_summary_dataframe(days=1)

    assert by_type.iloc[0]["request_type"] == "extraction"
    assert set(incidents["source"]) == {"app_event", "llm_usage"}
    assert summary.iloc[0]["event_name"] == "extraction_failed"


def test_coi_delivery_service_records_coi_audit(mock_db_session):
    actor = AuditActor(user_id=1, email="agent@example.com", role="user")
    delivery = COIDeliveryService(mock_db_session, actor=actor)
    delivery.record_coi_audit(
        "coi.downloaded",
        "success",
        policy_id=42,
        metadata={"source": "single_pdf"},
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "coi.downloaded"
    assert event.object_id == "42"


def test_coi_delivery_service_records_gmail_draft_audit(mock_db_session):
    delivery = COIDeliveryService(mock_db_session)
    delivery.record_gmail_draft_audit(
        {
            "status": "ambiguous",
            "correlation_id": "corr-1",
            "metadata": {"operation_id": "op-1", "attempt_count": 1},
        }
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "gmail.draft_ambiguous"


def test_extraction_run_service_records_failed_audit(mock_db_session):
    actor = AuditActor(user_id=1, email="agent@example.com", role="user")
    service = ExtractionRunService(mock_db_session, actor=actor)
    content = b"sample-pdf-bytes"
    service.record_failed(
        correlation_id="extract_test",
        content=content,
        error_class="ValueError",
        metadata={"parallel": False},
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "extraction.failed"
    assert event.metadata_json["error_class"] == "ValueError"
    assert event.metadata_json["parallel"] is False


def test_compute_completeness_score_is_pure_without_session():
    score = compute_completeness_score(
        {"policy_number": "P-1", "carrier_name": "Carrier"},
        "policy_declaration",
    )
    assert "score" in score
    assert "coi_ready" in score


def test_portfolio_records_database_export(mock_db_session):
    actor = AuditActor(user_id=1, email="admin@example.com", role="admin")
    portfolio = PortfolioService(mock_db_session, actor=actor)
    portfolio.record_database_export(
        scope="current_view",
        report_format="excel",
        policy_count=12,
    )
    mock_db_session.commit()
    event = mock_db_session.query(AuditEvent).one()
    assert event.action == "database.exported"
    assert event.metadata_json["scope"] == "current_view"
    assert event.metadata_json["format"] == "excel"
    assert event.metadata_json["policy_count"] == 12
    assert event.object_id == "current_view"
