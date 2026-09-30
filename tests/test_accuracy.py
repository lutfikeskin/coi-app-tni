import json
import os
from pathlib import Path

import pytest
from accuracy_config import (
    CARRIER_FIELD_WEIGHTS,
    VARIABLE_COUNT_TOLERANCE,
)

from core.coverage_ontology import COVERAGE_REGISTRY, validate_coverage
from core.extraction_canonical import canonicalize_extraction_payload
from core.extraction_compare import (
    LIMIT_FIELDS,
    compare_extraction,
    compare_extraction_details,
    get_compare_mode,
)
from core.extraction_contract import EXTRACTION_PROVIDER, PROVIDER_API_KEYS
from modules.extraction import process_pdf

DATA_DIR = Path("tests/data")

# The pytest workflow prints field names and statuses only. Private and
# release corpora are evaluated through the script, whose report serializer
# never carries expected or extracted values.
PYTEST_ACCURACY_TIERS = {"sanitized"}


def get_golden_pairs():
    from modules.extraction.evaluation.live_runner import _live_cases

    tier = os.getenv("ACCURACY_TIER", "sanitized")
    if tier not in PYTEST_ACCURACY_TIERS:
        raise RuntimeError(
            "tests/test_accuracy.py runs the sanitized tier only; evaluate the private or "
            "release tier with scripts/run_extraction_evaluation.py, whose report contains "
            "field names and statuses without values."
        )
    return [(str(case["pdf_path"]), str(case["golden_path"])) for case in _live_cases(tier)]


def get_carrier_config(golden_data):
    carrier = golden_data.get("_meta", {}).get("carrier", "default")
    config = dict(CARRIER_FIELD_WEIGHTS.get(carrier, CARRIER_FIELD_WEIGHTS["default"]))
    config["variable_count_tolerance"] = VARIABLE_COUNT_TOLERANCE
    return config


def _load_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _coverage_by_code(rows):
    return {
        row.get("coverage_code"): row
        for row in (rows or [])
        if isinstance(row, dict) and row.get("coverage_code")
    }


def _limit_value(row, field):
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    return limits.get(field)


API_KEY_ENV = PROVIDER_API_KEYS[EXTRACTION_PROVIDER]


@pytest.mark.skipif(not os.getenv(API_KEY_ENV), reason=f"Requires {API_KEY_ENV} env var")
@pytest.mark.live_accuracy
@pytest.mark.parametrize("pdf_path,json_path", get_golden_pairs())
def test_extraction_accuracy(pdf_path, json_path):
    api_key = os.getenv(API_KEY_ENV)
    force_refresh = os.getenv("ACCURACY_FORCE_REFRESH", "").lower() in ("1", "true")

    golden = _load_json(Path(json_path))

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    result, _, error = process_pdf(
        pdf_bytes,
        api_key=api_key,
        force_refresh=force_refresh,
    )
    assert error is None, f"Extraction failed: {error}"

    extracted = canonicalize_extraction_payload(result)
    golden_canon = canonicalize_extraction_payload(golden)
    comparison = compare_extraction_details(
        extracted,
        golden_canon,
        carrier_config=get_carrier_config(golden),
    )

    # safe_dict() carries field, category and status only: no expected or
    # extracted values reach stdout or the assertion message.
    checks = [check.safe_dict() for check in comparison.checks]
    for check in checks:
        if check["status"] != "correct":
            print(f"{check['status'].upper()} {check['field']}")

    critical = [check for check in checks if check["status"] == "critical"]
    assert not critical, "\n".join(f"{check['field']}: {check['status']}" for check in critical)


def test_ontology_golden_fixture_acord_and_codes():
    """Static JSON: no API calls; exercises compliance, symbols, MI_PPI, trailer interchange, stacked UM."""
    path = DATA_DIR / "generic" / "ontology_golden.json"
    if not path.exists():
        pytest.skip("ontology_golden.json missing")
    golden = _load_json(path)
    from reporting.acord_view import build_acord_view

    v = build_acord_view(golden)
    assert v["compliance"].get("doc_endorsements")
    pol_ont = v.get("policy_ontology") or {}
    assert pol_ont.get("um_stacked_effective_limit") == 300000
    assert v["commercial_flags"].get("symbol1_any_auto_suggested") is True
    assert v["acord_127_vehicles"][0].get("covered_auto_symbols") == "1,7"
    codes = {c.get("coverage_code") for c in (golden.get("coverages") or [])}
    assert "MI_PPI" in codes and "TRAILER_INTERCHANGE" in codes
    coverages = _coverage_by_code(golden.get("coverages") or [])
    um_bi = coverages["UM_BI"]
    assert _limit_value(um_bi, "per_person") == 100000
    assert _limit_value(um_bi, "per_accident") == 300000


def test_golden_coverage_limits_are_normalized():
    """Static JSON: coverage limits are canonical integers; flat policy limits are COI-only legacy."""
    for json_path in DATA_DIR.rglob("*.json"):
        golden = _load_json(json_path)
        for index, row in enumerate(golden.get("coverages") or []):
            assert isinstance(row, dict), f"{json_path}: coverages[{index}] must be an object"
            limits = row.get("limits") or {}
            assert isinstance(limits, dict), (
                f"{json_path}: coverages[{index}].limits must be an object"
            )

            has_numeric_contract = False
            for field in LIMIT_FIELDS:
                value = limits.get(field)
                assert value is None or (isinstance(value, int) and not isinstance(value, bool)), (
                    f"{json_path}: {row.get('coverage_code')}.{field} must be int or null"
                )
                has_numeric_contract = has_numeric_contract or value is not None

            if "deductible" in row:
                deductible = row.get("deductible")
                assert deductible is None or (
                    isinstance(deductible, int) and not isinstance(deductible, bool)
                ), f"{json_path}: {row.get('coverage_code')}.deductible must be int or null"
                has_numeric_contract = has_numeric_contract or deductible is not None

            if has_numeric_contract:
                assert row.get("coverage_code"), (
                    f"{json_path}: coverages[{index}] missing coverage_code"
                )
                assert row.get("family"), f"{json_path}: {row.get('coverage_code')} missing family"
                assert row.get("limit_structure"), (
                    f"{json_path}: {row.get('coverage_code')} missing limit_structure"
                )
                if row.get("coverage_code") in COVERAGE_REGISTRY:
                    valid, reason = validate_coverage(row)
                    assert valid, f"{json_path}: {reason}"


def test_get_compare_mode_defaults():
    assert get_compare_mode({"coverages": [{"coverage_code": "COMP"}]}) == "structured"
    assert get_compare_mode({"coverages": [], "_meta": {}}) == "flat"
    assert get_compare_mode({"coverages": [], "_meta": {"compare_mode": "flat"}}) == "flat"


def test_compare_extraction_reports_coverage_limit_mismatches():
    golden = {
        "_meta": {"compare_mode": "structured"},
        "policy": {},
        "coverages": [
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": 100000},
                "deductible": 1000,
            }
        ],
    }
    extracted = {
        "policy": {},
        "coverages": [
            {
                "coverage_code": "CARGO_LEGAL_LIAB",
                "family": "cargo",
                "limit_structure": "per_occurrence",
                "limits": {"per_occurrence": "$100,000"},
                "deductible": "$1,000",
            }
        ],
    }

    critical_errors, warnings = compare_extraction(
        extracted,
        golden,
        carrier_config=CARRIER_FIELD_WEIGHTS["default"],
    )

    assert not warnings
    assert critical_errors == [
        "CRITICAL coverage CARGO_LEGAL_LIAB.per_occurrence: expected 100000 got '$100,000'",
        "CRITICAL coverage CARGO_LEGAL_LIAB.deductible: expected 1000 got '$1,000'",
    ]


def test_compare_extraction_requires_identity_match_when_golden_has_vehicle_vin():
    golden = {
        "_meta": {
            "compare_mode": "structured",
            "identity_required": ["COMP"],
        },
        "policy": {},
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": "VIN-A",
            }
        ],
    }
    extracted = {
        "policy": {},
        "coverages": [
            {
                "coverage_code": "COMP",
                "family": "physical_damage",
                "limit_structure": "deductible_only",
                "limits": {},
                "deductible": 1000,
                "vehicle_vin": "VIN-B",
            }
        ],
    }

    critical_errors, _ = compare_extraction(
        extracted,
        golden,
        carrier_config=CARRIER_FIELD_WEIGHTS["default"],
    )

    assert critical_errors == [
        "CRITICAL coverage COMP: identity mismatch for ('COMP', 'VIN-A', None, None)"
    ]


def test_compare_extraction_optional_coverage_missing_is_warning():
    golden = {
        "_meta": {
            "compare_mode": "structured",
            "optional_coverages": ["PIP"],
        },
        "policy": {},
        "coverages": [
            {
                "coverage_code": "PIP",
                "family": "pip",
                "limit_structure": "csl",
                "limits": {"per_person": 8000},
            }
        ],
    }
    extracted = {"policy": {}, "coverages": []}

    critical_errors, warnings = compare_extraction(
        extracted,
        golden,
        carrier_config=CARRIER_FIELD_WEIGHTS["default"],
    )

    assert not critical_errors
    assert warnings == ["WARN coverage PIP: missing from extraction"]
