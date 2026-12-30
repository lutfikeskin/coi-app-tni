"""Deterministic validator tests for the General Liability product module."""

from __future__ import annotations

import copy

from policyextract.products.general_liability.validators import (
    AMBIGUOUS_GL_TRIGGER,
    CLAIMS_MADE_MISSING_RETRO_DATE,
    INVALID_GL_SUBLIMIT_ORDER,
    MISSING_GL_AGGREGATE,
    MISSING_GL_OCCURRENCE,
    UNEXPECTED_VEHICLE_SCHEDULE,
    validate_general_liability,
)
from policyextract.validation import derive_system_review_disposition


def _valid_gl_payload(**overrides) -> dict:
    payload = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "general_liability",
            "confidence": "high",
        },
        "policy": {
            "policy_number": "CGL-SYN-1001",
            "effective_date": "2026-01-01",
            "expiration_date": "2027-01-01",
            "insured_name": "Synthetic Builders LLC",
            "carrier_name": "Synthetic Mutual Insurance Company",
            "naic_number": "12345",
        },
        "coverages": [
            {
                "coverage_code": "GL_OCCURRENCE",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1_000_000},
            },
            {
                "coverage_code": "GL_AGGREGATE",
                "family": "general_liability",
                "limit_structure": "aggregate",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "GL_PRODUCTS_COMP_OPS",
                "family": "general_liability",
                "limit_structure": "aggregate",
                "limits": {"aggregate": 2_000_000},
            },
            {
                "coverage_code": "GL_PERSONAL_ADV_INJURY",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1_000_000},
            },
            {
                "coverage_code": "GL_DAMAGE_RENTED_PREMISES",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100_000},
            },
            {
                "coverage_code": "MED_PAY",
                "family": "medical_payments",
                "limit_structure": "split",
                "limits": {"per_person": 5_000},
            },
        ],
        "vehicles": [],
        "drivers": [],
        "product_data": {
            "general_liability": {
                "coverage_trigger": "occurrence",
                "retroactive_date": None,
                "aggregate_applies_per": "project",
                "deductible_or_sir_type": "deductible",
                "deductible_or_sir_amount": 1_000,
                "deductible_or_sir_basis": "per_occurrence",
            }
        },
    }
    payload.update(overrides)
    return payload


def _codes(result) -> set[str]:
    return {finding.code for finding in result.findings}


def test_valid_occurrence_gl_declarations_passes():
    result = validate_general_liability(_valid_gl_payload(), None, None)
    assert result.findings == ()
    review = derive_system_review_disposition(True, result)
    assert review.disposition == "PASS"


def test_valid_claims_made_gl_with_retro_date_passes():
    payload = _valid_gl_payload()
    payload["product_data"]["general_liability"]["coverage_trigger"] = "claims_made"
    payload["product_data"]["general_liability"]["retroactive_date"] = "2020-01-01"
    result = validate_general_liability(payload, None, None)
    assert result.findings == ()


def test_missing_gl_occurrence_triggers_review():
    payload = _valid_gl_payload()
    payload["coverages"] = [
        row for row in payload["coverages"] if row["coverage_code"] != "GL_OCCURRENCE"
    ]
    result = validate_general_liability(payload, None, None)
    assert MISSING_GL_OCCURRENCE in _codes(result)
    assert derive_system_review_disposition(True, result).disposition == "REVIEW"


def test_missing_gl_aggregate_triggers_review():
    payload = _valid_gl_payload()
    payload["coverages"] = [
        row for row in payload["coverages"] if row["coverage_code"] != "GL_AGGREGATE"
    ]
    result = validate_general_liability(payload, None, None)
    assert MISSING_GL_AGGREGATE in _codes(result)
    assert derive_system_review_disposition(True, result).disposition == "REVIEW"


def test_claims_made_missing_or_invalid_retro_date_triggers_review():
    payload = _valid_gl_payload()
    payload["product_data"]["general_liability"]["coverage_trigger"] = "claims_made"
    payload["product_data"]["general_liability"]["retroactive_date"] = None
    result = validate_general_liability(payload, None, None)
    assert CLAIMS_MADE_MISSING_RETRO_DATE in _codes(result)
    assert derive_system_review_disposition(True, result).disposition == "REVIEW"

    bad_date = copy.deepcopy(payload)
    bad_date["product_data"]["general_liability"]["retroactive_date"] = "not-a-date"
    assert CLAIMS_MADE_MISSING_RETRO_DATE in _codes(
        validate_general_liability(bad_date, None, None)
    )


def test_invalid_gl_sublimit_order_flags_each_violation():
    # Products/Comp Ops < Each Occurrence
    p1 = _valid_gl_payload()
    p1["coverages"][2]["limits"]["aggregate"] = 500_000
    assert INVALID_GL_SUBLIMIT_ORDER in _codes(validate_general_liability(p1, None, None))

    # Personal & Adv Injury > Each Occurrence
    p2 = _valid_gl_payload()
    p2["coverages"][3]["limits"]["per_occurrence"] = 2_000_000
    assert INVALID_GL_SUBLIMIT_ORDER in _codes(validate_general_liability(p2, None, None))

    # Damage to Rented Premises > Each Occurrence
    p3 = _valid_gl_payload()
    p3["coverages"][4]["limits"]["per_occurrence"] = 1_500_000
    assert INVALID_GL_SUBLIMIT_ORDER in _codes(validate_general_liability(p3, None, None))

    # Med Pay > Each Occurrence
    p4 = _valid_gl_payload()
    p4["coverages"][5]["limits"]["per_person"] = 1_200_000
    assert INVALID_GL_SUBLIMIT_ORDER in _codes(validate_general_liability(p4, None, None))


def test_unexpected_vehicle_schedule_triggers_review():
    payload = _valid_gl_payload(
        vehicles=[{"vin": "1HGCM82633A004352", "year": 2022, "make": "Ford"}]
    )
    result = validate_general_liability(payload, None, None)
    assert UNEXPECTED_VEHICLE_SCHEDULE in _codes(result)
    assert derive_system_review_disposition(True, result).disposition == "REVIEW"


def test_ambiguous_gl_trigger_flags_missing_or_unknown():
    missing = _valid_gl_payload()
    missing["product_data"] = {}
    assert AMBIGUOUS_GL_TRIGGER in _codes(validate_general_liability(missing, None, None))

    unknown = _valid_gl_payload()
    unknown["product_data"]["general_liability"]["coverage_trigger"] = "unknown"
    assert AMBIGUOUS_GL_TRIGGER in _codes(validate_general_liability(unknown, None, None))


def test_disallowed_auto_coverage_blocks_general_liability():
    payload = _valid_gl_payload()
    payload["coverages"].append(
        {
            "coverage_code": "AUTO_LIAB_CSL",
            "family": "auto_liability",
            "limit_structure": "csl",
            "limits": {"combined_single_limit": 1_000_000},
        }
    )
    result = validate_general_liability(payload, None, None)
    assert "DISALLOWED_COVERAGE_CODE" in _codes(result)
    assert derive_system_review_disposition(True, result).disposition == "BLOCK"


def test_product_extensions_override_trigger_and_retro_date_during_review_validation():
    payload = _valid_gl_payload()
    payload["product_data"] = {"general_liability": {"coverage_trigger": "unknown"}}
    payload["product_extensions"] = {
        "general_liability.coverage_trigger": "claims_made",
        "general_liability.retroactive_date": "2021-06-01",
    }
    result = validate_general_liability(payload, None, None)
    assert result.findings == ()
