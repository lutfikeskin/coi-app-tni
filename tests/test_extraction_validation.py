"""Provider-free tests for the M9 deterministic validation runtime."""

from copy import deepcopy

from modules.extraction.products.commercial_auto.validators import (
    validate_commercial_auto,
)
from modules.extraction.validation import (
    ValidationFinding,
    ValidationResult,
    build_validation_metadata,
    serialize_findings,
    summarize_findings,
)


VALID_VIN = "1HGCM82633A004352"


def test_validation_findings_are_immutable_and_serialized_in_stable_rule_order():
    warning = ValidationFinding(
        "WARNING", "DUPLICATE_VIN", "vehicles[1].vin", "vehicle[1]", "static warning"
    )
    error = ValidationFinding(
        "ERROR", "INVALID_VIN", "vehicles[0].vin", "vehicle[0]", "static error"
    )
    result_a = ValidationResult((warning, error))
    result_b = ValidationResult((error, warning))

    assert result_a == result_b
    assert [finding.code for finding in result_a] == ["INVALID_VIN", "DUPLICATE_VIN"]
    assert serialize_findings(result_a) == serialize_findings(result_b)
    assert result_a.findings[0].as_dict() == {
        "severity": "ERROR",
        "code": "INVALID_VIN",
        "field_path": "vehicles[0].vin",
        "entity_key": "vehicle[0]",
        "message": "static error",
    }


def test_validation_summary_is_bounded_and_has_fixed_aggregate_shape():
    findings = tuple(
        ValidationFinding(
            "ERROR",
            "INVALID_VIN",
            f"vehicles[{index}].vin",
            f"vehicle[{index}]",
            "static message",
        )
        for index in range(55)
    )
    summary = summarize_findings(findings)

    assert summary["total_count"] == 55
    assert summary["severity_counts"] == {"ERROR": 55, "WARNING": 0}
    assert summary["reason_code_counts"] == {"INVALID_VIN": 55}
    assert len(summary["field_paths"]) == 50
    assert len(summary["entity_keys"]) == 50
    assert summary["field_paths_truncated"] is True
    assert summary["entity_keys_truncated"] is True


def test_commercial_auto_validation_covers_rules_without_mutating_or_echoing_values():
    payload = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
        },
        "policy": {
            "policy_number": "SENTINEL_POLICY_123",
            "naic_number": "bad-naic",
            "effective_date": "2026-01-01",
            "expiration_date": "2025-01-01",
        },
        "vehicles": [
            {"vin": VALID_VIN},
            {"vin": VALID_VIN},
            {"vin": "SENTINEL_VIN"},
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_CSL",
                "family": "physical_damage",
                "limit_structure": "split",
                "limits": {
                    "combined_single_limit": -1,
                    "per_person": 1.5,
                },
                "deductible": -2,
            },
            {
                "coverage_code": "NOT_A_REAL_CODE",
                "limits": {},
            },
            {
                "coverage_code": "GL_OCCURRENCE",
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 1000000},
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": None,
            },
            {
                "coverage_code": "COLL",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": VALID_VIN,
            },
            {
                "coverage_code": "COLL",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": VALID_VIN,
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": "SENTINEL_VIN",
            },
        ],
        "extraction_audit": {
            "rejected_coverages": [
                {"coverage_code": "GL_OCCURRENCE", "reason": "not_allowed_for_policy_type:commercial_auto"},
                {"coverage_code": "SENTINEL_CODE", "reason": "not_allowed_for_policy_type:commercial_auto"},
            ],
            "classification_warnings": ["model/user product disagreement"],
        },
    }
    original = deepcopy(payload)

    result = validate_commercial_auto(payload)
    metadata = build_validation_metadata(result)
    codes = [finding.code for finding in result]

    assert payload == original
    assert "MISSING_POLICY_NUMBER" not in codes
    assert {
        "INVALID_DATE_RANGE",
        "INVALID_VIN",
        "INVALID_NAIC",
        "INVALID_COVERAGE_CODE",
        "DISALLOWED_COVERAGE_CODE",
        "COVERAGE_FAMILY_MISMATCH",
        "LIMIT_STRUCTURE_MISMATCH",
        "DISALLOWED_LIMIT_KEY",
        "INVALID_LIMIT",
        "INVALID_DEDUCTIBLE",
        "BROKEN_VEHICLE_REFERENCE",
        "DUPLICATE_VIN",
        "DUPLICATE_COVERAGE_IDENTITY",
        "PRODUCT_MISMATCH",
    } <= set(codes)
    assert all(
        value not in str(metadata)
        for value in ("SENTINEL_POLICY_123", "SENTINEL_VIN", "bad-naic", "SENTINEL_CODE")
    )
    assert metadata["summary"]["total_count"] == len(result)


def test_required_identifiers_cover_coi_and_endorsement_shapes():
    coi = {
        "classification": {
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
        },
        "policy": {},
        "coi_summary": {"policies": [{"policy_number": ""}, {}]},
    }
    endorsement = {
        "classification": {
            "document_type": "endorsement",
            "policy_type": "commercial_auto",
        },
        "policy_data_source": "endorsement_summary",
        "endorsement": {"parent_policy_number": None},
    }

    coi_result = validate_commercial_auto(coi)
    endorsement_result = validate_commercial_auto(endorsement)

    assert [finding.field_path for finding in coi_result if finding.code == "MISSING_POLICY_NUMBER"] == [
        "coi_summary.policies[0].policy_number",
        "coi_summary.policies[1].policy_number",
    ]
    assert [finding.field_path for finding in endorsement_result if finding.code == "MISSING_POLICY_NUMBER"] == [
        "endorsement.parent_policy_number"
    ]
