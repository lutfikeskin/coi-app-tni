import copy

import pytest

import core.history_model  # noqa: F401 - registers PolicyHistory for SQLAlchemy mappers
from core.application.errors import ApplicationValidationError
from core.application.extraction_quality import ExtractionQualityService
from core.application.extraction_runs import ExtractionRunService
from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_review import PolicyReviewService
from core.database import (
    ApiUsage,
    AppEvent,
    AuditEvent,
    Document,
    ExtractedField,
    ExtractionRun,
    Policy,
    PolicyRevision,
)
from core.history_model import PolicyHistory


def _application_payload():
    return {
        "_source_document_sha256": "a" * 64,
        "classification": {"document_type": "application", "policy_type": "commercial_auto"},
        "policy": {
            "policy_number": "APP-100",
            "carrier_name": "GEICO",
            "insured_name": "Acme Logistics LLC",
            "effective_date": "2026-03-04",
            "expiration_date": "2027-03-04",
            "status": "Active",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }


def test_extraction_run_records_steps_and_links_saved_policy(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_test_run",
        document_sha256="b" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.record_pipeline_step(run.id, "validated", "success")
    mock_db_session.add_all(
        [
            ApiUsage(
                correlation_id=run.correlation_id,
                model_name="gemini-3.1-flash-lite",
                input_tokens=11,
                cached_input_tokens=3,
                output_tokens=2,
                total_tokens=13,
                cost=0.01,
                status="success",
                request_type="classification",
            ),
            ApiUsage(
                correlation_id=run.correlation_id,
                model_name="gemini-3.1-flash-lite",
                input_tokens=17,
                cached_input_tokens=5,
                output_tokens=7,
                total_tokens=24,
                cost=0.02,
                status="success",
                request_type="universal_one_shot",
            ),
        ]
    )
    mock_db_session.commit()
    runs.finish_pipeline_run(
        run.id,
        "success",
        {"source": "api", "duration_ms": 12, "prompt_tokens": 8, "output_tokens": 4},
        result_summary={"policy_type": "commercial_auto", "document_type": "declarations_page"},
    )
    saved = mock_db_session.get(ExtractionRun, run.id)
    assert saved.status == "success"
    assert saved.steps_json[-1]["name"] == "validated"
    assert (saved.input_tokens, saved.cached_input_tokens, saved.output_tokens) == (28, 8, 9)
    assert saved.total_tokens == 37
    assert saved.cost == 0.03


def test_successful_completion_clears_prior_error_class(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_recovered_run",
        document_sha256="e" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.fail_pipeline_run(run.id, "transient_error")
    runs.finish_pipeline_run(run.id, "success", {"source": "api"})

    recovered = mock_db_session.get(ExtractionRun, run.id)
    assert recovered.status == "success"
    assert recovered.error_class is None


def test_application_save_is_active_bound_policy(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_application",
        document_sha256="c" * 64,
        requested_policy_type="commercial_auto",
    )
    payload = _application_payload()
    payload["_extraction_run_id"] = run.id
    payload["_source_document_sha256"] = run.document_sha256
    payload["policy"]["status"] = "Pending"
    payload["policy"]["policy_status"] = "pending"

    success, _ = PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)
    assert success is True
    policy = mock_db_session.query(Policy).one()
    assert policy.status == "Active"
    assert policy.policy_status == "active"
    assert payload["policy"]["status"] == "Active"
    assert payload["policy"]["policy_status"] == "active"
    assert policy.document_type == "application"
    assert mock_db_session.get(ExtractionRun, run.id).policy_id == policy.id


def test_legacy_pending_application_rejects_lifecycle_edit(mock_db_session):
    policy = Policy(
        policy_number="APP-LEGACY-100",
        carrier_name="GEICO",
        insured_name="Acme Logistics LLC",
        policy_type="commercial_auto",
        document_type="application",
        status="Pending",
        policy_status="pending",
    )
    mock_db_session.add(policy)
    mock_db_session.commit()

    with pytest.raises(
        ApplicationValidationError,
        match="lifecycle status edits must use the policy lifecycle authority",
    ):
        PolicyPersistenceService(mock_db_session).update_policy(
            policy,
            {"policy": {"status": "Active", "policy_status": "active"}},
        )

    mock_db_session.expire_all()
    refreshed = mock_db_session.query(Policy).filter_by(policy_number="APP-LEGACY-100").one()
    assert refreshed.status == "Pending"
    assert refreshed.policy_status == "pending"


def test_reviewed_provenance_keeps_raw_and_corrected_values(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_correction",
        document_sha256="d" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.finish_pipeline_run(
        run.id,
        "success",
        {"source": "api", "duration_ms": 1},
        result_summary={"policy_type": "commercial_auto", "document_type": "declarations_page"},
    )
    original = _application_payload()
    original["classification"]["document_type"] = "declarations_page"
    original["policy"]["policy_number"] = "RAW-100"
    reviewed = _application_payload()
    reviewed["classification"]["document_type"] = "declarations_page"
    reviewed["policy"]["policy_number"] = "FINAL-100"
    reviewed["_source_document_sha256"] = "d" * 64
    reviewed["_extraction_run_id"] = run.id
    reviewed["_original_extraction_result"] = original

    success, _ = PolicyPersistenceService(mock_db_session).save_policy_from_extraction(reviewed)
    assert success is True
    field = (
        mock_db_session.query(ExtractedField)
        .filter_by(field_name="policy_number", extraction_run_id=run.id)
        .one()
    )
    assert field.raw_value == {"value": "RAW-100"}
    assert field.normalized_value == {"value": "FINAL-100"}
    assert field.human_corrected is True
    assert field.provenance["repair_source"] == "model_output"

    rows = ExtractionQualityService(mock_db_session).correction_summary()
    assert any(
        row["field_name"] == "policy_number"
        and row["repair_source"] == "model_output"
        and row["corrected"] == 1
        for row in rows
    )


def _kimpho_shaped_payload(*, premium: str = "$2,800") -> dict:
    vins = [f"1HGCM82633A{index:06d}" for index in range(10)]
    coverages = [
        {
            "coverage_code": code,
            "family": "physical_damage",
            "vehicle_vin": vin,
            "deductible": 1000 if code == "COMP" else 2500,
            "limits": {},
        }
        for vin in vins
        for code in ("COMP", "COLL")
    ]
    coverages.extend(
        [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "auto_liability",
                "limits": {"combined_single_limit": 1_000_000},
            },
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "limits": {"per_occurrence": 100_000},
                "deductible": 1000,
            },
            {
                "coverage_code": "UM_CSL",
                "family": "uninsured_motorist",
                "limits": {"combined_single_limit": 1_000_000},
            },
            {
                "coverage_code": "MED_PAY",
                "family": "medical_payments",
                "limit_descriptor": "Included",
                "limits": {},
            },
            {
                "coverage_code": "GL_OCCURRENCE",
                "family": "general_liability",
                "limits": {"per_occurrence": 1_000_000},
            },
            {
                "coverage_code": "GL_AGGREGATE",
                "family": "general_liability",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "GL_PRODUCTS_COMP_OPS",
                "family": "general_liability",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "CARGO_REEFER",
                "family": "cargo",
                "limits": {"per_occurrence": 50_000},
            },
        ]
    )
    assert len(coverages) == 28
    return {
        "classification": {
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
            "confidence": "high",
            "signals": [],
        },
        "policy": {
            "policy_number": "KIMPHO-NOOP-100",
            "carrier_name": "GEICO Marine Insurance Company",
            "insured_name": "Kimpho Inc",
            "premium": premium,
        },
        "vehicles": [
            {
                "vin": vin,
                "make": "Honda",
                "model": "Accord",
                "gvw": 4001,
                "type": "Private Passenger Auto",
                "chassis": "Passenger",
            }
            for vin in vins
        ],
        "drivers": [],
        "coverages": coverages,
        "additional_interests": [],
    }


@pytest.mark.parametrize("invalid_vin", [False, True])
def test_final_product_validation_accepts_bundled_gl_but_rejects_invalid_vin(
    mock_db_session, invalid_vin
):
    payload = _kimpho_shaped_payload()
    payload["classification"]["policy_type"] = "commercial_auto"
    if invalid_vin:
        payload["vehicles"][0]["vin"] = "INVALID"
        with pytest.raises(ApplicationValidationError) as error:
            PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)
        assert "INVALID_VIN" in {field.code for field in error.value.field_errors}
        assert mock_db_session.query(Policy).count() == 0
        assert mock_db_session.query(PolicyRevision).count() == 0
    else:
        assert PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)[0]
        assert len(mock_db_session.query(Policy).one().coverages) == 28


def test_kimpho_shaped_noop_reextraction_links_run_without_history_or_provenance(mock_db_session):
    initial = _kimpho_shaped_payload()
    assert (
        PolicyPersistenceService(mock_db_session).save_policy_from_extraction(
            copy.deepcopy(initial)
        )[0]
        is True
    )
    policy = mock_db_session.query(Policy).filter_by(policy_number="KIMPHO-NOOP-100").one()
    source_hash = "f" * 64
    document = Document(
        tenant_id=1,
        sha256=source_hash,
        document_type="memorandum",
        source_channel="upload",
        parse_status="extracted",
        review_status="completed",
        policy_id=policy.id,
    )
    mock_db_session.add(document)
    mock_db_session.commit()
    run = ExtractionRunService(mock_db_session).start_pipeline_run(
        correlation_id="extract_kimpho_noop",
        document_sha256=source_hash,
        requested_policy_type="commercial_auto",
    )
    incoming = _kimpho_shaped_payload()
    incoming["_source_document_sha256"] = source_hash
    incoming["_extraction_run_id"] = run.id

    review = PolicyReviewService(mock_db_session)
    first = review.save_reviewed(incoming, has_existing_policy=True)
    second = review.save_reviewed(incoming, has_existing_policy=True)

    mock_db_session.refresh(run)
    assert first.success is True
    assert first.updated_existing is False
    assert second.success is True
    assert second.updated_existing is False
    assert run.policy_id == policy.id
    assert run.document_id == document.id
    assert mock_db_session.query(PolicyHistory).filter_by(policy_id=policy.id).count() == 0
    assert mock_db_session.query(ExtractedField).filter_by(extraction_run_id=run.id).count() == 0
    assert (
        mock_db_session.query(AuditEvent)
        .filter_by(action="extraction.noop_matched", correlation_id=run.correlation_id)
        .count()
        == 1
    )
    assert (
        mock_db_session.query(AppEvent)
        .filter_by(event_name="extraction_noop_matched", correlation_id=run.correlation_id)
        .count()
        == 1
    )

    edited = _kimpho_shaped_payload(premium="$2,900")
    edited["_source_document_sha256"] = source_hash
    edited["_extraction_run_id"] = run.id
    updated = review.save_reviewed(edited, has_existing_policy=True)

    assert updated.success is True
    assert updated.updated_existing is True
    # M15: canonical writes do not append legacy PolicyHistory; they create revisions.
    assert mock_db_session.query(PolicyHistory).filter_by(policy_id=policy.id).count() == 0
    assert (
        mock_db_session.query(PolicyRevision)
        .filter_by(policy_term_id=policy.policy_term_id)
        .count()
        == 2
    )


def test_apply_run_entity_links_refuses_policy_reassignment_without_commit(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_link_guard",
        document_sha256="c" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.apply_run_entity_links(run.id, document_id=None, policy_id=11, commit=False)
    mock_db_session.flush()
    mock_db_session.refresh(run)
    assert run.policy_id == 11

    with pytest.raises(ValueError, match="different policy"):
        runs.apply_run_entity_links(run.id, document_id=None, policy_id=22, commit=False)


def test_provenance_save_links_run_via_guarded_apply(mock_db_session):

    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_provenance_link",
        document_sha256="d" * 64,
        requested_policy_type="commercial_auto",
    )
    payload = _application_payload()
    payload["_extraction_run_id"] = run.id
    payload["_source_document_sha256"] = "d" * 64
    ok, _ = PolicyPersistenceService(mock_db_session).save_policy_from_extraction(payload)
    assert ok is True
    policy = mock_db_session.query(Policy).filter_by(policy_number="APP-100").one()
    mock_db_session.refresh(run)
    assert run.policy_id == policy.id
    assert run.document_id is not None
    document = mock_db_session.query(Document).filter_by(id=run.document_id).one()
    assert document.policy_id == policy.id


def test_record_pipeline_step_persists_bounded_duration_without_metadata(
    mock_db_session,
):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_diagnostic_run",
        document_sha256="c" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.record_pipeline_step(run.id, "gemini_context", "created", duration_ms=42.6)
    runs.record_pipeline_step(run.id, "gemini_file_cleanup", "failed", duration_ms=7)
    runs.record_pipeline_step(
        run.id,
        "gemini_context",
        "reused",
        metadata={"cache_name": "sensitive-cache-name"},
        duration_ms=0,
    )

    saved = mock_db_session.get(ExtractionRun, run.id)
    gemini_entries = [entry for entry in saved.steps_json if entry["name"].startswith("gemini")]
    assert len(gemini_entries) == 3
    assert saved.steps_json[0] == {
        "name": "gemini_context",
        "status": "created",
        "duration_ms": 42,
    }
    assert saved.steps_json[1] == {
        "name": "gemini_file_cleanup",
        "status": "failed",
        "duration_ms": 7,
    }
    assert saved.steps_json[2] == {
        "name": "gemini_context",
        "status": "reused",
        "duration_ms": 0,
        "metadata": {},
    }
    for entry in gemini_entries:
        assert isinstance(entry["duration_ms"], int)

    for index in range(25):
        runs.record_pipeline_step(run.id, f"step-{index}", "success")
    saved = mock_db_session.get(ExtractionRun, run.id)
    assert len(saved.steps_json) == 20
    assert saved.steps_json[-1]["name"] == "step-24"


def test_record_pipeline_step_keeps_bounded_strategy_metadata(mock_db_session):
    runs = ExtractionRunService(mock_db_session)
    run = runs.start_pipeline_run(
        correlation_id="extract_strategy_step",
        document_sha256="e" * 64,
        requested_policy_type="commercial_auto",
    )
    runs.record_pipeline_step(
        run.id,
        "strategy",
        "success",
        metadata={
            "extraction_strategy": "ONE_SHOT",
            "strategy_reason_code": "DEFAULT_ONE_SHOT",
            "mapping_pass_enabled": False,
            "mapping_pass_call_count": 0,
            "page_count": 3,
            "prompt": "do not persist this",
        },
    )
    saved = mock_db_session.get(ExtractionRun, run.id)
    assert saved.steps_json[-1]["metadata"] == {
        "extraction_strategy": "ONE_SHOT",
        "strategy_reason_code": "DEFAULT_ONE_SHOT",
        "mapping_pass_enabled": False,
        "mapping_pass_call_count": 0,
        "page_count": 3,
    }


def _seed_user(session, email: str):
    from core.database import AppUser

    user = AppUser(email=email, role="user", status="approved")
    session.add(user)
    session.commit()
    return int(user.id)


def test_start_pipeline_run_records_actor_from_argument_or_audit_actor(mock_db_session):
    from core.audit import AuditActor

    alice = _seed_user(mock_db_session, "alice@example.com")
    bob = _seed_user(mock_db_session, "bob@example.com")

    explicit = ExtractionRunService(mock_db_session).start_pipeline_run(
        correlation_id="extract_actor_explicit",
        document_sha256="c" * 64,
        requested_policy_type=None,
        actor_user_id=alice,
    )
    from_actor = ExtractionRunService(
        mock_db_session,
        actor=AuditActor(user_id=bob, email="bob@example.com", role="user"),
    ).start_pipeline_run(
        correlation_id="extract_actor_from_service",
        document_sha256="c" * 64,
        requested_policy_type=None,
    )
    system = ExtractionRunService(mock_db_session).start_pipeline_run(
        correlation_id="extract_actor_system",
        document_sha256="c" * 64,
        requested_policy_type=None,
    )

    assert explicit.actor_user_id == alice
    assert from_actor.actor_user_id == bob
    assert system.actor_user_id is None


def test_list_and_get_runs_can_be_restricted_to_one_actor(mock_db_session):
    alice = _seed_user(mock_db_session, "alice@example.com")
    bob = _seed_user(mock_db_session, "bob@example.com")
    runs = ExtractionRunService(mock_db_session)
    alice_run = runs.start_pipeline_run(
        correlation_id="extract_scope_alice",
        document_sha256="d" * 64,
        requested_policy_type=None,
        actor_user_id=alice,
    )
    bob_run = runs.start_pipeline_run(
        correlation_id="extract_scope_bob",
        document_sha256="d" * 64,
        requested_policy_type=None,
        actor_user_id=bob,
    )
    legacy_run = runs.start_pipeline_run(
        correlation_id="extract_scope_legacy",
        document_sha256="d" * 64,
        requested_policy_type=None,
    )

    everything = runs.list_runs()
    assert everything.total_items == 3
    assert {item.id for item in everything.items} == {alice_run.id, bob_run.id, legacy_run.id}

    only_alice = runs.list_runs(restrict_to_actor_id=alice)
    assert only_alice.total_items == 1
    assert [item.id for item in only_alice.items] == [alice_run.id]

    assert runs.get_run(bob_run.id, restrict_to_actor_id=bob) is not None
    assert runs.get_run(bob_run.id, restrict_to_actor_id=alice) is None
    # Unattributed (system/legacy) runs are hidden from scoped callers.
    assert runs.get_run(legacy_run.id, restrict_to_actor_id=alice) is None
    assert runs.get_run(legacy_run.id) is not None


def test_run_identity_is_recorded_for_both_succeeded_and_failed_runs(mock_db_session):
    from policyextract.pipeline.cache_version import CACHE_VERSION, product_module_identity

    runs = ExtractionRunService(mock_db_session)
    ok_run = runs.start_pipeline_run(
        correlation_id="extract_identity_ok",
        document_sha256="a" * 64,
        requested_policy_type="commercial_auto",
        provider="gemini",
        cache_version=CACHE_VERSION,
    )
    runs.record_pipeline_step(
        ok_run.id,
        "invocation",
        "success",
        metadata={
            "model": "gemini-3.1-flash-lite",
            "model_version": "gemini-3.1-flash-lite-001",
            "finish_reason": "STOP",
        },
    )
    runs.finish_pipeline_run(
        ok_run.id,
        "success",
        {
            "source": "api",
            "duration_ms": 50,
            "prompt_tokens": 100,
            "output_tokens": 20,
            "thoughts_tokens": 30,
            "llm_retries": 1,
            "model_version": "gemini-3.1-flash-lite-001",
        },
        result_summary={
            "policy_type": "commercial_auto",
            "document_type": "declarations_page",
            "quality_flags": {"rejected_coverages": 0},
        },
    )
    saved_ok = mock_db_session.get(ExtractionRun, ok_run.id)
    assert saved_ok.output_tokens == 50  # 20 candidates + 30 thoughts
    assert saved_ok.retry_count == 1
    assert saved_ok.steps_json[-1]["metadata"]["model_version"] == "gemini-3.1-flash-lite-001"
    assert saved_ok.quality_flags_json["run_identity"] == {
        "provider": "gemini",
        "model_version": "gemini-3.1-flash-lite-001",
        "product_version": product_module_identity("commercial_auto")["version"],
        "cache_version": CACHE_VERSION,
        "retry_count": 1,
    }

    fail_run = runs.start_pipeline_run(
        correlation_id="extract_identity_fail",
        document_sha256="b" * 64,
        requested_policy_type="commercial_auto",
        provider="gemini",
        cache_version=CACHE_VERSION,
    )
    runs.fail_pipeline_run(
        fail_run.id,
        "output_truncated",
        {
            "llm_retries": 2,
            "model_version": "gemini-3.1-flash-lite-001",
        },
    )
    saved_fail = mock_db_session.get(ExtractionRun, fail_run.id)
    assert saved_fail.status == "failed"
    assert saved_fail.error_class == "output_truncated"
    assert saved_fail.retry_count == 2
    assert saved_fail.quality_flags_json["run_identity"] == {
        "provider": "gemini",
        "model_version": "gemini-3.1-flash-lite-001",
        "product_version": product_module_identity("commercial_auto")["version"],
        "cache_version": CACHE_VERSION,
        "retry_count": 2,
    }
