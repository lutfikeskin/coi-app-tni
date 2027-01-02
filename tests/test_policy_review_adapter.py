"""Tests for the Milestone 14 reviewed-extraction adapter sidecar authority.

These tests exercise the ``PolicyPersistenceService`` sidecar as an explicit
application-boundary seam: canonical facts come from the canonical draft,
operational metadata comes from an allowlisted sidecar, and anything outside
those lists cannot cross into the persistence payload.
"""

from __future__ import annotations

import pytest

from core.application.policy_persistence import PolicyPersistenceService
from core.application.policy_review import PolicyReviewService


def test_coverage_edits_clear_amount_and_reject_old_flat_inputs():
    from core.application.dto.extraction_review import ReviewCollectionOverrides
    from core.application.errors import ApplicationValidationError
    from core.application.extraction_review import resolve_review_edits

    source = {
        "policy": {"liability_limit": "$1,000,000"},
        "coverages": [
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1000000}}
        ],
    }
    with pytest.raises(ApplicationValidationError):
        resolve_review_edits(source, {"liability_limit": "$2,000,000"})
    cleared = resolve_review_edits(
        source,
        collections=ReviewCollectionOverrides(
            coverages=[
                {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": None}}
            ]
        ),
    )
    assert len(cleared["coverages"]) == 1
    assert cleared["coverages"][0]["limits"]["combined_single_limit"] is None
    assert source["coverages"][0]["limits"]["combined_single_limit"] == 1000000
    deleted = resolve_review_edits(source, collections=ReviewCollectionOverrides(coverages=[]))
    assert deleted["coverages"] == []
    assert not deleted["policy"].get("liability_limit")


def test_flat_legacy_cargo_labels_keep_suffix_magnitude():
    from core.application.policy_factory import prepare_extraction_candidate

    candidate = prepare_extraction_candidate(
        {
            "policy": {
                "cargo_limit": "$100K Cargo w/",
                "cargo_deductible": "$1K Deductible",
            }
        }
    )
    assert candidate["coverages"][0]["per_occurrence"] == 100000
    assert candidate["coverages"][0]["deductible"] == 1000


def test_flat_source_adaptation_and_structured_correction_of_invalid_source():
    from core.application.dto.extraction_review import ReviewCollectionOverrides
    from core.application.errors import ApplicationValidationError
    from core.application.extraction_review import resolve_review_edits

    source = {"policy": {"cargo_limit": "$100,000", "cargo_deductible": "$1,000"}}
    adapted = resolve_review_edits(source)
    assert adapted["coverages"][0]["deductible"] == 1000
    assert adapted["coverages"][0]["limits"]["per_occurrence"] == 100000
    source["policy"]["cargo_limit"] = "$100,000 - $200,000"
    with pytest.raises(ApplicationValidationError):
        resolve_review_edits(source)
    corrected = resolve_review_edits(
        source,
        collections=ReviewCollectionOverrides(
            coverages=[
                {
                    "coverage_code": "CARGO_LEGAL_LIAB",
                    "deductible": 0,
                    "limits": {"per_occurrence": 200000},
                }
            ]
        ),
    )
    assert corrected["coverages"][0]["deductible"] == 0
    assert corrected["coverages"][0]["limits"]["per_occurrence"] == 200000
    assert source["policy"]["cargo_limit"] == "$100,000 - $200,000"
    deleted = resolve_review_edits(source, collections=ReviewCollectionOverrides(coverages=[]))
    assert deleted["coverages"] == []
    assert not deleted["policy"].get("cargo_limit")


def _canonical_projection() -> dict:
    return {
        "policy": {
            "policy_number": "CANONICAL001",
            "carrier_name": "Canonical Carrier",
            "underwriter_name": "Canonical Underwriter",
            "naic_number": "12345",
            "account_type": "Commercial",
            "state": "TX",
            "financial_responsibility_name": "Canonical FR",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Canonical Insured",
            "business_name": "Canonical Business LLC",
            "insured_address": "1 Canonical Way",
            "insured_city": "Austin",
            "insured_state_code": "TX",
            "insured_zip": "78701",
            "premium": "$1,000",
            "premium_amount": "1000.00",
            "premium_currency": "USD",
        },
        "vehicles": [
            {"year": 2020, "make": "Honda", "model": "Accord", "vin": "1HGCM82633A004352"}
        ],
        "drivers": [{"full_name": "Canonical Driver", "license_number": "D123"}],
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "type": "Comprehensive",
                "deductible": 500,
                "vehicle_vin": "1HGCM82633A004352",
            }
        ],
        "additional_interests": [
            {"name": "Canonical Bank", "address": "1 Bank Way", "interest_type": "Loss Payee"}
        ],
        "product_extensions": {"commercial_auto.fleet_rating": "A"},
    }


def _raw_payload() -> dict:
    return {
        "policy": {
            "policy_number": "RAW-FORMAT-123",
            "carrier_name": "Raw Carrier",
            "insured_name": "Raw Insured",
            "business_name": "Raw Business LLC",
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
            "classification_confidence": "high",
            "classification_signals": '{"x": 1}',
            "field_confidences": {"policy_number": "high", "insured_name": "low"},
            "premium_audit_flag": None,
            "status": "Active",
            "policy_status": "active",
            "customer_id": 999,
            "account_id": 888,
        },
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
            "confidence": "high",
        },
        "vehicles": [{"year": 1999, "make": "Raw", "model": "Raw", "vin": "SIDEOCARVIN0000"}],
        "drivers": [{"full_name": "Raw Driver", "license_number": "R123"}],
        "coverages": [{"coverage_code": "RAW", "family": "physical_damage", "type": "Raw"}],
        "additional_interests": [
            {"name": "Raw Bank", "address": "Raw", "interest_type": "Loss Payee"}
        ],
        "product_extensions": {"commercial_auto.fleet_rating": "B", "raw.ext": "raw"},
        "audits": {"premium": {"flag": "ok"}},
        "extraction_audit": {"coverage_text_candidates": ["raw"]},
        "compliance": {"mcs90_noted": "yes"},
        "field_evidence": {"policy_number": [{"source": "model_output"}]},
        "_extraction_run_id": 42,
        "_source_document_sha256": "ab" * 32,
        "_source_filename": "raw.pdf",
        "_original_extraction_result": {"raw_model": "SECRET_MODEL_TEXT"},
        "_duplicate_action": "update_existing",
        "raw_model": "SECRET_MODEL_TEXT",
        "unknown_top_key": "should not cross",
    }


def test_reviewed_sidecar_is_allowlisted(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    sidecar = persistence._operational_sidecar(_raw_payload())

    # Canonical content collections must not leak into the sidecar.
    for key in ("vehicles", "drivers", "coverages", "additional_interests", "product_extensions"):
        assert key not in sidecar

    # Unknown extraction fields must not cross the boundary.
    assert "raw_model" not in sidecar
    assert "unknown_top_key" not in sidecar

    # Allowlisted top-level operational metadata is preserved.
    assert sidecar["_extraction_run_id"] == 42
    assert sidecar["_source_document_sha256"] == "ab" * 32
    assert sidecar["_source_filename"] == "raw.pdf"
    assert sidecar["_duplicate_action"] == "update_existing"
    assert sidecar["_original_extraction_result"]["raw_model"] == "SECRET_MODEL_TEXT"
    assert sidecar["field_evidence"]["policy_number"][0]["source"] == "model_output"
    assert sidecar["classification"]["policy_type"] == "commercial_auto"

    # The ``policy`` block is also allowlisted.
    sidecar_policy = sidecar["policy"]
    assert sidecar_policy["policy_number"] == "RAW-FORMAT-123"
    assert sidecar_policy["policy_type"] == "commercial_auto"
    assert sidecar_policy["status"] == "Active"
    assert sidecar_policy["field_confidences"] == {
        "policy_number": "high",
        "insured_name": "low",
    }

    # Canonical scalar facts must not be in the sidecar.
    assert "insured_name" not in sidecar_policy
    assert "business_name" not in sidecar_policy
    assert "carrier_name" not in sidecar_policy
    assert "naic_number" not in sidecar_policy
    assert "customer_id" not in sidecar_policy
    assert "account_id" not in sidecar_policy


def test_apply_canonical_projection_keeps_canonical_scalar_facts(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    sidecar = persistence._operational_sidecar(_raw_payload())
    payload = persistence._apply_canonical_projection_to_sidecar(_canonical_projection(), sidecar)

    # The raw policy_number formatting exception is the only scalar fact a
    # sidecar may carry; the rest come from the canonical projection.
    policy = payload["policy"]
    assert policy["policy_number"] == "RAW-FORMAT-123"
    assert policy["insured_name"] == "Canonical Insured"
    assert policy["business_name"] == "Canonical Business LLC"
    assert policy["carrier_name"] == "Canonical Carrier"
    assert policy["naic_number"] == "12345"

    # Operational policy metadata is still merged from the sidecar.
    assert policy["policy_type"] == "commercial_auto"
    assert policy["status"] == "Active"
    assert policy["field_confidences"]["policy_number"] == "high"

    # Allowlisted top-level sidecar metadata is present.
    assert payload["classification"]["policy_type"] == "commercial_auto"
    assert payload["_extraction_run_id"] == 42
    assert payload["_source_document_sha256"] == "ab" * 32

    # Unknown sidecar keys are dropped.
    assert "raw_model" not in payload
    assert "unknown_top_key" not in payload


def test_apply_canonical_projection_ignores_non_allowed_policy_keys(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    canonical = _canonical_projection()
    sidecar = {
        "policy": {
            "policy_number": "RAW",
            "insured_name": "Sidecar Insured",
            "carrier_name": "Sidecar Carrier",
            "raw_confidence": "high",
            "unknown_key": "x",
        }
    }
    payload = persistence._apply_canonical_projection_to_sidecar(canonical, sidecar)

    assert payload["policy"]["policy_number"] == "RAW"
    assert payload["policy"]["insured_name"] == "Canonical Insured"
    assert payload["policy"]["carrier_name"] == "Canonical Carrier"
    assert "raw_confidence" not in payload["policy"]
    assert "unknown_key" not in payload["policy"]


def test_apply_canonical_projection_child_collections_are_canonical(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    canonical = _canonical_projection()
    sidecar = persistence._operational_sidecar(_raw_payload())
    payload = persistence._apply_canonical_projection_to_sidecar(canonical, sidecar)

    assert payload["vehicles"] == canonical["vehicles"]
    assert payload["drivers"] == canonical["drivers"]
    assert payload["coverages"] == canonical["coverages"]
    assert payload["additional_interests"] == canonical["additional_interests"]
    assert payload["vehicles"][0]["vin"] == "1HGCM82633A004352"


def test_apply_canonical_projection_empty_collections_clear(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    canonical = _canonical_projection()
    canonical["vehicles"] = []
    canonical["coverages"] = []
    sidecar = {
        "policy": {"policy_number": "RAW"},
        # Even if a sidecar somehow carried a non-allowed collection, canonical
        # full-replacement semantics win.
        "vehicles": [{"vin": "SIDE"}],
    }
    payload = persistence._apply_canonical_projection_to_sidecar(canonical, sidecar)

    assert payload["vehicles"] == []
    assert payload["coverages"] == []


def test_apply_canonical_projection_product_extensions_are_canonical(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    canonical = _canonical_projection()
    sidecar = {
        "policy": {"policy_number": "RAW"},
        "product_extensions": {
            "commercial_auto.fleet_rating": "B",
            "sidecar.ext": "x",
        },
    }
    payload = persistence._apply_canonical_projection_to_sidecar(canonical, sidecar)

    assert payload["product_extensions"] == canonical["product_extensions"]


def test_reviewed_sidecar_does_not_mutate_payload(mock_db_session):
    persistence = PolicyPersistenceService(mock_db_session)
    payload = _raw_payload()
    before = payload["_original_extraction_result"]["raw_model"]
    sidecar = persistence._operational_sidecar(payload)
    sidecar["_original_extraction_result"]["raw_model"] = "MUTATED"
    assert payload["_original_extraction_result"]["raw_model"] == before


def test_reviewed_save_preserves_extraction_provenance(mock_db_session):
    from core.database import Document, ExtractionRun, Policy, PolicyRevision

    review = PolicyReviewService(mock_db_session)
    run = ExtractionRun(
        tenant_id=1,
        correlation_id="adapter-provenance",
        document_sha256="cd" * 32,
        status="started",
    )
    mock_db_session.add(run)
    mock_db_session.flush()

    payload = {
        "classification": {
            "policy_type": "commercial_auto",
            "document_type": "policy_declaration",
        },
        "policy": {
            "policy_number": "ADAPTER-PROV",
            "carrier_name": "Adapter Carrier",
            "insured_name": "Adapter Insured",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "premium": "$1,000",
            "field_confidences": {"policy_number": "high", "insured_name": "high"},
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
        "additional_interests": [],
        "_extraction_run_id": run.id,
        "_source_document_sha256": run.document_sha256,
    }

    result = review.save_reviewed(payload)
    assert result.success is True

    policy = mock_db_session.query(Policy).filter_by(policy_number="ADAPTER-PROV").one()
    revision = mock_db_session.query(PolicyRevision).one()
    assert revision.source_extraction_run_id == run.id
    assert revision.source_document_id is not None

    document = mock_db_session.get(Document, revision.source_document_id)
    assert document is not None
    assert document.policy_id == policy.id
    assert document.policy_term_id == policy.policy_term_id


def test_vehicle_diff_describes_changed_attribute_only():
    from web.presenters.history_display import review_collection_changes

    old = [("1HGCM82633A123456", "2023", "ford", "transit", "9001", "cargo van", "", "")]
    new = [("1HGCM82633A123456", "2023", "ford", "transit", "", "cargo van", "", "")]
    [(label, before, after)] = review_collection_changes("vehicles", old, new)
    assert "123456" in label
    assert before == "Weight (lb): 9001"
    assert after == "Weight (lb): Will be cleared"


def test_vehicle_diff_pairs_remaining_vins_when_one_vehicle_is_replaced():
    from web.presenters.history_display import review_collection_changes

    old = [("1HGCM82633A004352", "2023", "ford", "transit", "9001"), ("REMOVED", "2022")]
    new = [("1HGCM82633A004352", "2023", "ford", "transit", ""), ("ADDED", "2024")]
    rows = list(review_collection_changes("vehicles", old, new))
    assert len(rows) == 3
    assert rows[0][1:] == ("Weight (lb): 9001", "Weight (lb): Will be cleared")
    assert rows[1][2] == "—"
    assert rows[2][1] == "—"


def test_coverage_diff_separates_removed_rows_and_preserves_zero_deductible():
    from web.presenters.history_display import review_collection_changes

    old = [("COMP", "physical_damage", "Comprehensive", "VIN123456", "", "", "", "", "", "0", "")]
    [(label, before, after)] = review_collection_changes("coverages", old, [])
    assert "123456" in label
    assert "Deductible $0" in before
    assert "(COMP)" not in before
    assert after == "—"


@pytest.mark.parametrize("updating", [True, False])
def test_missing_history_blocks_updates_but_not_related_policy_creation(updating):
    from core.application.extraction_review import build_extraction_review_read
    from core.application.policy_review import PolicyReviewPreview

    preview = PolicyReviewPreview(
        duplicate_info={"status": "exact_policy_match" if updating else "possible_related_policy"},
        diff_preview={"save_blocker": "History must be initialized."},
        has_existing_policy=updating,
        duplicate_action="update_existing" if updating else "create_new",
    )
    read = build_extraction_review_read(
        job_uuid="history-check",
        display_filename="test.pdf",
        extraction_run_id=None,
        data={"policy": {"policy_number": "TEST-1"}},
        preview=preview,
    )
    assert read.can_save is not updating
    assert bool(read.unavailable_reason) is updating
