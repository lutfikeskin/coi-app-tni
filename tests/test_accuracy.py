import json
import os
import re
from pathlib import Path

import pytest

from core.coverage_ontology import COVERAGE_REGISTRY, validate_coverage
from modules.extraction import process_pdf
from accuracy_config import (
    CARRIER_FIELD_WEIGHTS,
    VARIABLE_COUNT_TOLERANCE,
)

DATA_DIR = Path("tests/data")
LIMIT_FIELDS = tuple(
    sorted(
        {
            field
            for coverage in COVERAGE_REGISTRY.values()
            for field in coverage.get("allowed_limits", [])
        }
    )
)
COVERAGE_IDENTITY_FIELDS = ("coverage_code", "vehicle_vin", "hnoa_basis", "hnoa_attached_to")


def get_golden_pairs():
    pairs = []
    for json_path in DATA_DIR.rglob("*.json"):
        if json_path.name == "ontology_golden.json":
            continue
        pdf_path = json_path.with_suffix(".pdf")
        if pdf_path.exists():
            pairs.append((str(pdf_path), str(json_path)))
    return pairs


def get_carrier_config(golden_data):
    carrier = golden_data.get("_meta", {}).get("carrier", "default")
    return CARRIER_FIELD_WEIGHTS.get(carrier, CARRIER_FIELD_WEIGHTS["default"])


def normalize(val):
    if val is None:
        return ""
    s = str(val).strip().lower()
    # Strip currency symbols and thousand separators for numeric comparison.
    s = s.replace("$", "").replace(",", "")
    # Collapse multiple spaces.
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _load_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _coverage_by_code(rows):
    return {
        row.get("coverage_code"): row
        for row in (rows or [])
        if isinstance(row, dict) and row.get("coverage_code")
    }


def _coverage_identity(row):
    return tuple(row.get(field) for field in COVERAGE_IDENTITY_FIELDS)


def _has_specific_coverage_identity(row):
    return any(row.get(field) is not None for field in COVERAGE_IDENTITY_FIELDS[1:])


def _find_matching_coverage(extracted_rows, golden_row):
    code = golden_row.get("coverage_code")
    candidates = [
        row
        for row in (extracted_rows or [])
        if isinstance(row, dict) and row.get("coverage_code") == code
    ]
    if not candidates:
        return None, f"missing from extraction"

    golden_identity = _coverage_identity(golden_row)
    exact = [row for row in candidates if _coverage_identity(row) == golden_identity]
    if exact:
        return exact[0], None
    if _has_specific_coverage_identity(golden_row):
        return None, f"identity mismatch for {golden_identity!r}"
    if len(candidates) == 1:
        return candidates[0], None

    return None, f"ambiguous match for identity {golden_identity!r}"


def _limit_value(row, field):
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    return limits.get(field)


def _coverage_limit_fields(row):
    code = row.get("coverage_code")
    if code in COVERAGE_REGISTRY:
        return tuple(COVERAGE_REGISTRY[code].get("allowed_limits", []))
    limits = row.get("limits") if isinstance(row.get("limits"), dict) else {}
    return tuple(field for field in LIMIT_FIELDS if limits.get(field) is not None)


def compare_coverage_limits(extracted, golden):
    errors = []
    golden_coverages = golden.get("coverages") or []
    if not golden_coverages:
        return errors

    extracted_coverages = extracted.get("coverages") or []
    for golden_row in golden_coverages:
        if not isinstance(golden_row, dict):
            continue
        code = golden_row.get("coverage_code")
        if not code:
            continue
        extracted_row, match_error = _find_matching_coverage(extracted_coverages, golden_row)
        if not extracted_row:
            errors.append(f"CRITICAL coverage {code}: {match_error}")
            continue
        for field in _coverage_limit_fields(golden_row):
            expected = _limit_value(golden_row, field)
            if expected is None:
                continue
            actual = _limit_value(extracted_row, field)
            if actual != expected:
                errors.append(
                    f"CRITICAL coverage {code}.{field}: expected {expected!r} got {actual!r}"
                )
        expected_deductible = golden_row.get("deductible")
        if expected_deductible is not None:
            actual_deductible = extracted_row.get("deductible")
            if actual_deductible != expected_deductible:
                errors.append(
                    f"CRITICAL coverage {code}.deductible: expected {expected_deductible!r} got {actual_deductible!r}"
                )
    return errors


def compare_extraction(extracted, golden):
    """Compare flat display policy fields leniently and structured coverage amounts strictly."""
    config = get_carrier_config(golden)
    critical_errors = []
    warnings = []

    policy_ext = extracted.get("policy", {})
    policy_gold = golden.get("policy", {})

    for field in config["critical"]:
        if field in config["skip"]:
            continue
        ext_val = normalize(policy_ext.get(field))
        gold_val = normalize(policy_gold.get(field))
        if ext_val != gold_val:
            critical_errors.append(
                f"CRITICAL {field}: expected '{gold_val}' got '{ext_val}'"
            )

    for coll in config["variable"]:
        ext_count = len(extracted.get(coll, []) or [])
        gold_count = len(golden.get(coll, []) or [])
        if abs(ext_count - gold_count) > VARIABLE_COUNT_TOLERANCE:
            warnings.append(
                f"WARN {coll} count: expected ~{gold_count} got {ext_count}"
            )

    critical_errors.extend(compare_coverage_limits(extracted, golden))

    return critical_errors, warnings


@pytest.mark.skipif(not os.getenv("GEMINI_API_KEY"), reason="Requires GEMINI_API_KEY env var")
@pytest.mark.parametrize("pdf_path,json_path", get_golden_pairs())
def test_extraction_accuracy(pdf_path, json_path):
    api_key = os.getenv("GEMINI_API_KEY")

    golden = _load_json(Path(json_path))

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    result, _, error = process_pdf(pdf_bytes, api_key=api_key)
    assert error is None, f"Extraction failed: {error}"

    critical_errors, warnings = compare_extraction(result, golden)

    for warning in warnings:
        print(f"WARN {warning}")

    assert not critical_errors, "\n".join(critical_errors)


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
    """Static JSON: coverage limits are canonical integers; flat policy fields may be display strings."""
    for json_path in DATA_DIR.rglob("*.json"):
        golden = _load_json(json_path)
        for index, row in enumerate(golden.get("coverages") or []):
            assert isinstance(row, dict), f"{json_path}: coverages[{index}] must be an object"
            limits = row.get("limits") or {}
            assert isinstance(limits, dict), f"{json_path}: coverages[{index}].limits must be an object"

            has_numeric_contract = False
            for field in LIMIT_FIELDS:
                value = limits.get(field)
                assert value is None or (
                    isinstance(value, int) and not isinstance(value, bool)
                ), f"{json_path}: {row.get('coverage_code')}.{field} must be int or null"
                has_numeric_contract = has_numeric_contract or value is not None

            if "deductible" in row:
                deductible = row.get("deductible")
                assert deductible is None or (
                    isinstance(deductible, int) and not isinstance(deductible, bool)
                ), f"{json_path}: {row.get('coverage_code')}.deductible must be int or null"
                has_numeric_contract = has_numeric_contract or deductible is not None

            if has_numeric_contract:
                assert row.get("coverage_code"), f"{json_path}: coverages[{index}] missing coverage_code"
                assert row.get("family"), f"{json_path}: {row.get('coverage_code')} missing family"
                assert row.get("limit_structure"), f"{json_path}: {row.get('coverage_code')} missing limit_structure"
                if row.get("coverage_code") in COVERAGE_REGISTRY:
                    valid, reason = validate_coverage(row)
                    assert valid, f"{json_path}: {reason}"


def test_compare_extraction_reports_coverage_limit_mismatches():
    golden = {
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

    critical_errors, warnings = compare_extraction(extracted, golden)

    assert not warnings
    assert critical_errors == [
        "CRITICAL coverage CARGO_LEGAL_LIAB.per_occurrence: expected 100000 got '$100,000'",
        "CRITICAL coverage CARGO_LEGAL_LIAB.deductible: expected 1000 got '$1,000'",
    ]


def test_compare_extraction_requires_identity_match_when_golden_has_vehicle_vin():
    golden = {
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

    critical_errors, _ = compare_extraction(extracted, golden)

    assert critical_errors == [
        "CRITICAL coverage COMP: identity mismatch for ('COMP', 'VIN-A', None, None)"
    ]
