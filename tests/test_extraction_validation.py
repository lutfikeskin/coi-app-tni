"""Provider-free tests for the M9 deterministic validation runtime."""

from copy import deepcopy

import pytest

from modules.extraction.product_profiles import get_product_profile
from modules.extraction.products.commercial_auto.validators import (
    validate_commercial_auto,
)
from modules.extraction.validation import (
    ValidationFinding,
    ValidationResult,
    build_validation_metadata,
    derive_system_review_disposition,
    is_known_validation_code,
    register_validation_code,
    register_validation_codes,
    registered_validation_codes,
    serialize_findings,
    summarize_findings,
    system_review_from_summary,
)
from modules.extraction.validation import result as validation_result_module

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
                {
                    "coverage_code": "GL_OCCURRENCE",
                    "reason": "not_allowed_for_policy_type:commercial_auto",
                },
                {
                    "coverage_code": "SENTINEL_CODE",
                    "reason": "not_allowed_for_policy_type:commercial_auto",
                },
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

    assert [
        finding.field_path for finding in coi_result if finding.code == "MISSING_POLICY_NUMBER"
    ] == [
        "coi_summary.policies[0].policy_number",
        "coi_summary.policies[1].policy_number",
    ]
    assert [
        finding.field_path
        for finding in endorsement_result
        if finding.code == "MISSING_POLICY_NUMBER"
    ] == ["endorsement.parent_policy_number"]


def test_validation_code_registry_allows_product_extensions_and_rejects_malformed(monkeypatch):
    monkeypatch.setattr(
        validation_result_module,
        "_REGISTERED_PRODUCT_CODES",
        set(validation_result_module._REGISTERED_PRODUCT_CODES),
    )

    assert register_validation_code("WC_EXPERIENCE_MOD_OUT_OF_RANGE") == (
        "WC_EXPERIENCE_MOD_OUT_OF_RANGE"
    )
    assert register_validation_codes(("BOP_PROPERTY_LIMIT_MISSING", "UMBRELLA_NO_UNDERLYING")) == (
        "BOP_PROPERTY_LIMIT_MISSING",
        "UMBRELLA_NO_UNDERLYING",
    )
    assert is_known_validation_code("WC_EXPERIENCE_MOD_OUT_OF_RANGE")
    all_codes = registered_validation_codes()
    assert all_codes.index("PRODUCT_MISMATCH") < all_codes.index("BOP_PROPERTY_LIMIT_MISSING")
    assert all_codes.index("BOP_PROPERTY_LIMIT_MISSING") < all_codes.index("UMBRELLA_NO_UNDERLYING")
    assert all_codes.index("UMBRELLA_NO_UNDERLYING") < all_codes.index(
        "WC_EXPERIENCE_MOD_OUT_OF_RANGE"
    )

    metadata = build_validation_metadata(
        (
            ValidationFinding("WARNING", "WC_EXPERIENCE_MOD_OUT_OF_RANGE", "policy.mod", None, "x"),
            ValidationFinding("ERROR", "INVALID_VIN", "vehicles[0].vin", "vehicle[0]", "x"),
            ValidationFinding("WARNING", "BOP_PROPERTY_LIMIT_MISSING", "coverages[0]", None, "x"),
        )
    )
    disposition = derive_system_review_disposition(True, metadata)
    assert disposition.disposition == "BLOCK"
    assert disposition.reason_codes == (
        "INVALID_VIN",
        "BOP_PROPERTY_LIMIT_MISSING",
        "WC_EXPERIENCE_MOD_OUT_OF_RANGE",
    )
    round_trip = system_review_from_summary(
        {
            "system_review_disposition": disposition.disposition,
            "system_review_priority": disposition.priority,
            "system_reason_codes": list(disposition.reason_codes),
        }
    )
    assert round_trip == disposition

    for bad_code in ("", "lowercase_code", "HAS SPACE", "1NUMERIC_START", "A", "NON_EXTRACTABLE"):
        with pytest.raises(ValueError):
            register_validation_code(bad_code)

    malformed = derive_system_review_disposition(
        True,
        {
            "findings": [{"severity": "ERROR", "code": "UNREGISTERED_CODE"}],
            "summary": {
                "total_count": 1,
                "severity_counts": {"ERROR": 1, "WARNING": 0},
                "reason_code_counts": {"UNREGISTERED_CODE": 1},
            },
        },
    )
    assert malformed.disposition == "REVIEW"
    assert malformed.reason_codes == ("VALIDATION_METADATA_MALFORMED",)


def test_personal_auto_validation_blocks_broken_extractions_instead_of_silently_passing():
    profile = get_product_profile("personal_auto")
    assert profile is not None

    broken_payload = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
        },
        "policy": {
            "policy_number": None,
            "effective_date": "2026-06-01",
            "expiration_date": "2026-01-01",
            "insured_name": "",
            "carrier_name": "N/A",
            "naic_number": "BAD",
        },
        "vehicles": [
            {"vin": "SHORTVIN"},
            {"vin": VALID_VIN},
            {"vin": VALID_VIN},
        ],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": -100, "per_accident": 300000},
            },
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100000},
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": -500,
                "vehicle_vin": "SHORTVIN",
            },
        ],
    }
    original = deepcopy(broken_payload)

    result = profile.validate_result(broken_payload)
    metadata = build_validation_metadata(result)
    disposition = derive_system_review_disposition(True, metadata)
    codes = {finding.code for finding in result}

    assert broken_payload == original
    assert disposition.disposition == "BLOCK"
    assert {
        "MISSING_POLICY_NUMBER",
        "MISSING_INSURED_NAME",
        "MISSING_CARRIER_NAME",
        "INVALID_DATE_RANGE",
        "INVALID_VIN",
        "INVALID_NAIC",
        "DISALLOWED_COVERAGE_CODE",
        "INVALID_LIMIT",
        "INVALID_DEDUCTIBLE",
        "BROKEN_VEHICLE_REFERENCE",
        "DUPLICATE_VIN",
    } <= codes
    assert "SHORTVIN" not in str(metadata)


def test_personal_auto_validation_catches_missing_and_unparseable_dates():
    profile = get_product_profile("personal_auto")
    missing_dates = {
        "classification": {"document_type": "declarations_page", "policy_type": "personal_auto"},
        "policy": {
            "policy_number": "PA-12345",
            "insured_name": "Jane Doe",
            "carrier_name": "GEICO",
            "effective_date": None,
            "expiration_date": "",
        },
        "vehicles": [],
        "coverages": [],
    }
    missing_result = profile.validate_result(missing_dates)
    assert {f.code for f in missing_result} == {
        "MISSING_EFFECTIVE_DATE",
        "MISSING_EXPIRATION_DATE",
    }
    assert derive_system_review_disposition(True, missing_result).disposition == "BLOCK"

    bad_date = deepcopy(missing_dates)
    bad_date["policy"]["effective_date"] = "not-a-date"
    bad_date["policy"]["expiration_date"] = "2026-12-31"
    bad_date_result = profile.validate_result(bad_date)
    assert {f.code for f in bad_date_result} == {"INVALID_DATE_RANGE"}
    assert derive_system_review_disposition(True, bad_date_result).disposition == "BLOCK"


def test_personal_auto_validation_passes_valid_policy_without_commercial_auto_checks():
    profile = get_product_profile("personal_auto")
    valid_payload = {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
        },
        "policy": {
            "policy_number": "PA-987654",
            "effective_date": "2026-01-01",
            "expiration_date": "2026-07-01",
            "insured_name": "Jane Doe",
            "carrier_name": "State Farm",
            "naic_number": "25178",
        },
        "vehicles": [{"year": 2022, "make": "Honda", "model": "Accord", "vin": VALID_VIN}],
        "coverages": [
            {
                "coverage_code": "AUTO_LIAB_BI",
                "family": "auto_liability",
                "limit_structure": "split",
                "limits": {"per_person": 100000, "per_accident": 300000},
            },
            {
                "coverage_code": "AUTO_LIAB_PD",
                "family": "auto_liability",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100000},
            },
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 500,
                "vehicle_vin": VALID_VIN,
            },
            {
                "coverage_code": "COLL",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 500,
                "vehicle_vin": VALID_VIN,
            },
        ],
    }

    result = profile.validate_result(valid_payload)
    assert len(result) == 0
    assert derive_system_review_disposition(True, result).disposition == "PASS"


def _personal_auto_declarations_payload(**policy_overrides):
    policy = {
        "policy_number": "PA-TEST-0001",
        "effective_date": "2026-01-01",
        "expiration_date": "2026-07-01",
        "insured_name": "Test Insured",
        "carrier_name": "Example Mutual",
    }
    policy.update(policy_overrides)
    return {
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "personal_auto",
        },
        "policy": policy,
        "vehicles": [],
        "coverages": [],
    }


def test_personal_auto_application_without_policy_number_is_not_blocked():
    # Applications are issued before a policy number exists; commercial auto
    # does not require one there and neither did the base save path.
    profile = get_product_profile("personal_auto")
    payload = _personal_auto_declarations_payload(policy_number=None)
    payload["classification"]["document_type"] = "application"

    result = profile.validate_result(payload)

    assert "MISSING_POLICY_NUMBER" not in {finding.code for finding in result}
    assert derive_system_review_disposition(True, result).disposition == "PASS"


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("carrier_name", "MISSING_CARRIER_NAME"),
        ("insured_name", "MISSING_INSURED_NAME"),
        ("expiration_date", "MISSING_EXPIRATION_DATE"),
    ],
)
def test_personal_auto_missing_editable_core_field_requires_review_not_block(field, code):
    profile = get_product_profile("personal_auto")
    payload = _personal_auto_declarations_payload(**{field: None})

    result = profile.validate_result(payload)

    assert [(finding.code, finding.severity) for finding in result] == [(code, "WARNING")]
    disposition = derive_system_review_disposition(True, result)
    assert disposition.disposition == "REVIEW"
    assert code in disposition.reason_codes


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("policy_number", "MISSING_POLICY_NUMBER"),
        ("effective_date", "MISSING_EFFECTIVE_DATE"),
    ],
)
def test_personal_auto_missing_policy_number_or_effective_date_still_blocks(field, code):
    profile = get_product_profile("personal_auto")
    payload = _personal_auto_declarations_payload(**{field: None})

    result = profile.validate_result(payload)

    assert [(finding.code, finding.severity) for finding in result] == [(code, "ERROR")]
    assert derive_system_review_disposition(True, result).disposition == "BLOCK"


def test_personal_auto_pre_1981_short_vin_requires_review_not_block():
    # Model years before 1981 predate the 17-character VIN standard, so the
    # printed identifier cannot be corrected to a modern VIN.
    profile = get_product_profile("personal_auto")
    legacy_vin = "1A23B456789"
    payload = _personal_auto_declarations_payload()
    payload["vehicles"] = [{"year": "1972", "make": "Example", "vin": legacy_vin}]
    payload["coverages"] = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 500,
            "vehicle_vin": legacy_vin,
        }
    ]

    result = profile.validate_result(payload)
    metadata = build_validation_metadata(result)

    assert [(finding.code, finding.severity) for finding in result] == [("INVALID_VIN", "WARNING")]
    disposition = derive_system_review_disposition(True, metadata)
    assert disposition.disposition == "REVIEW"
    assert disposition.reason_codes == ("INVALID_VIN",)
    assert legacy_vin not in str(metadata)


@pytest.mark.parametrize("year", [2015, None])
def test_personal_auto_modern_or_undated_invalid_vin_still_blocks(year):
    profile = get_product_profile("personal_auto")
    payload = _personal_auto_declarations_payload()
    payload["vehicles"] = [{"year": year, "make": "Example", "vin": "1A23B456789"}]
    payload["coverages"] = [
        {
            "coverage_code": "COMP",
            "family": "physical_damage",
            "limit_structure": "deductible_only",
            "limits": {},
            "deductible": 500,
            "vehicle_vin": "1A23B456789",
        }
    ]

    result = profile.validate_result(payload)

    assert {(finding.code, finding.severity) for finding in result} == {
        ("INVALID_VIN", "ERROR"),
        ("BROKEN_VEHICLE_REFERENCE", "ERROR"),
    }
    assert derive_system_review_disposition(True, result).disposition == "BLOCK"
