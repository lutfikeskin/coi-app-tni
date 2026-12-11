import copy
from datetime import datetime

import pytest

from core.application.errors import ApplicationValidationError
from core.application.policy_factory import normalize_policy_data, prepare_extraction_candidate
from core.application.policy_normalization import (
    format_policy_type_label,
    reconcile_flat_limits_into_coverages,
)
from policyextract.ontology.normalization import parse_ingestion_amount


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("$1,000,000", 1000000),
        ("1.5m", 1500000),
        ("1.001k", 1001),
        ("2b", 2000000000),
        ("0", 0),
        (0, 0),
        ("500.00", 500),
        ("", None),
    ],
)
def test_ingestion_amounts_preserve_supported_values(raw, expected):
    assert parse_ingestion_amount(raw) == expected


@pytest.mark.parametrize(
    "raw", ["500-1000", "-500", "1e3", "nan", float("inf"), "12.50", "1,00", "100/200"]
)
def test_ingestion_amounts_reject_ambiguous_or_lossy_values(raw):
    with pytest.raises(ValueError):
        parse_ingestion_amount(raw)


@pytest.mark.parametrize("deductible", [None, "$1,000 Deductible", "$2,000"])
def test_cargo_sentence_adapts_without_losing_other_coverages(deductible):
    from core.application.extraction_review import resolve_review_edits

    payload = {
        "policy": {
            "liability_limit": "$1m",
            "cargo_limit": "$100K Cargo w/ $1,000 Deductible",
            "cargo_deductible": deductible,
        },
        "coverages": [],
    }
    original = copy.deepcopy(payload)
    if deductible == "$2,000":
        with pytest.raises(ApplicationValidationError):
            resolve_review_edits(payload)
    else:
        rows = {row["coverage_code"]: row for row in resolve_review_edits(payload)["coverages"]}
        assert rows["AUTO_LIAB_CSL"]["limits"]["combined_single_limit"] == 1000000
        assert rows["CARGO_LEGAL_LIAB"]["limits"]["per_occurrence"] == 100000
        assert rows["CARGO_LEGAL_LIAB"]["deductible"] == 1000
    assert payload == original


@pytest.mark.parametrize(
    "raw",
    [
        "2026-03-04",
        "03/04/2026",
        "03-04-2026",
        "2026/03/04",
        "03/04/26",
        "2026-03-04T12:30:00",
        datetime(2026, 3, 4),
    ],
)
def test_candidate_normalizes_supported_dates_without_mutating_source(raw):
    payload = {"policy": {"policy_number": "DATE-1", "effective_date": raw}}
    original = copy.deepcopy(payload)
    candidate = prepare_extraction_candidate(payload)
    assert candidate["policy"]["effective_date"] == "2026-03-04"
    assert payload == original


def test_candidate_rejects_invalid_date_and_nonfinite_amount():
    with pytest.raises(ApplicationValidationError):
        prepare_extraction_candidate({"policy": {"effective_date": "02/31/2026"}})
    with pytest.raises(ApplicationValidationError):
        prepare_extraction_candidate({"policy": {}, "coverages": [{"aggregate": "nan"}]})
    for key, value in (("cargo_limit", "100/200"), ("liability_limit", "100/200/300/400")):
        with pytest.raises(ApplicationValidationError):
            prepare_extraction_candidate({"policy": {key: value}})
    split = prepare_extraction_candidate({"policy": {"liability_limit": "100/300/100"}})
    assert {row["coverage_code"] for row in split["coverages"]} == {"AUTO_LIAB_BI", "AUTO_LIAB_PD"}


def test_reconcile_flat_gl_review_fields_into_coverage_rows():
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "gl_occurrence_limit": "$500,000",
            "gl_general_aggregate": "$1,000,000",
            "gl_products_completed_operations_aggregate": "$1,000,000",
        },
        "coverages": [],
    }

    reconcile_flat_limits_into_coverages(payload)

    by_code = {row["coverage_code"]: row for row in payload["coverages"]}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 500000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 1000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 1000000}


def test_reconcile_derives_legacy_general_liability_limit_from_gl_occurrence():
    payload = {
        "classification": {"policy_type": "commercial_auto"},
        "policy": {
            "gl_occurrence_limit": "$500,000",
            "gl_general_aggregate": "$1,000,000",
        },
        "coverages": [],
    }

    reconcile_flat_limits_into_coverages(payload)

    assert payload["policy"]["general_liability_limit"] == "$500,000"
    assert payload["policy"]["general_liability_aggregate"] == "$1,000,000"


def test_normalize_policy_data_overlays_coi_summary_limits_before_reconcile():
    extraction_result = {
        "policy_data_source": "coi_summary",
        "classification": {"policy_type": "commercial_auto"},
        "policy": {"policy_number": "9300217157"},
        "coi_summary": {
            "policies": [
                {
                    "policy_number": "9300217157",
                    "policy_type": "commercial_auto",
                    "limits": {
                        "gl_occurrence_limit": "$1,000,000",
                        "gl_general_aggregate": "$2,000,000",
                        "gl_products_completed_operations_aggregate": "$2,000,000",
                    },
                }
            ]
        },
        "coverages": [],
    }

    normalized = normalize_policy_data(extraction_result)

    by_code = {row["coverage_code"]: row for row in normalized["coverages"]}
    assert by_code["GL_OCCURRENCE"]["limits"] == {"per_occurrence": 1000000}
    assert by_code["GL_AGGREGATE"]["limits"] == {"aggregate": 2000000}
    assert by_code["GL_PRODUCTS_COMP_OPS"]["limits"] == {"aggregate": 2000000}


def test_normalize_policy_data_preserves_explicit_unknown_policy_type():
    normalized = normalize_policy_data(
        {
            "classification": {"policy_type": "unknown"},
            "policy": {"policy_number": "POL-1"},
            "coverages": [],
        }
    )
    assert normalized["policy"]["policy_type"] == "unknown"
    assert normalized["policy"]["account_type"] == "Commercial"


def test_format_policy_type_label_keeps_unknown_and_empty():
    assert format_policy_type_label("unknown") == "Unknown"
    assert format_policy_type_label(None) == "Unclassified"
    assert format_policy_type_label("personal_auto") == "Personal Auto"
