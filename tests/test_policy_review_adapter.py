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
        "additional_interests": [{"name": "Raw Bank", "address": "Raw", "interest_type": "Loss Payee"}],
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
    payload = persistence._apply_canonical_projection_to_sidecar(
        _canonical_projection(), sidecar
    )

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
