"""Compare extraction payloads against golden fixtures for accuracy regression."""

from __future__ import annotations

import re

from core.coverage_ontology import COVERAGE_REGISTRY

COVERAGE_IDENTITY_FIELDS = ("coverage_code", "vehicle_vin", "hnoa_basis", "hnoa_attached_to")
NULLISH_IDENTITY_VALUES = frozenset({"", "null", "none", "n/a", "na"})

LIMIT_FIELDS = tuple(
    sorted(
        {
            field
            for coverage in COVERAGE_REGISTRY.values()
            for field in coverage.get("allowed_limits", [])
        }
    )
)


def normalize(val):
    if val is None:
        return ""
    s = str(val).strip().lower()
    s = s.replace("$", "").replace(",", "")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def normalize_policy_field(field: str, value):
    """Normalize a policy value without treating a CSL display suffix as a value.

    Structured coverage rows carry the liability limit structure.  In the
    legacy flat policy display, ``$1,000,000`` and ``$1,000,000 CSL`` express
    the same amount, so the presentation suffix must not create a regression
    on an otherwise equivalent COI fixture.
    """
    normalized = normalize(value)
    if field == "liability_limit":
        return re.sub(r"\s+csl$", "", normalized)
    return normalized


def get_compare_mode(golden_data: dict) -> str:
    meta = golden_data.get("_meta") or {}
    mode = meta.get("compare_mode")
    if mode in ("structured", "flat"):
        return mode
    if golden_data.get("coverages"):
        return "structured"
    return "flat"


def _identity_value(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in NULLISH_IDENTITY_VALUES:
        return None
    return value


def _coverage_identity(row):
    return tuple(_identity_value(row.get(field)) for field in COVERAGE_IDENTITY_FIELDS)


def _has_specific_coverage_identity(row):
    return any(
        _identity_value(row.get(field)) is not None
        for field in COVERAGE_IDENTITY_FIELDS[1:]
    )


def _nullish_hnoa_identity(identity):
    return identity[2] is None and identity[3] is None


def _requires_identity_match(golden_row, identity_required):
    code = golden_row.get("coverage_code")
    if code not in identity_required:
        return False
    return _has_specific_coverage_identity(golden_row)


def _find_matching_coverage(extracted_rows, golden_row, identity_required):
    code = golden_row.get("coverage_code")
    candidates = [
        row
        for row in (extracted_rows or [])
        if isinstance(row, dict) and row.get("coverage_code") == code
    ]
    if not candidates:
        return None, "missing from extraction"

    if not _requires_identity_match(golden_row, identity_required):
        if len(candidates) == 1:
            return candidates[0], None
        golden_identity = _coverage_identity(golden_row)
        exact = [row for row in candidates if _coverage_identity(row) == golden_identity]
        if exact:
            return exact[0], None
        return candidates[0], None

    golden_identity = _coverage_identity(golden_row)
    exact = [row for row in candidates if _coverage_identity(row) == golden_identity]
    if exact:
        return exact[0], None
    if golden_identity[1] is not None and _nullish_hnoa_identity(golden_identity):
        vin_matches = [
            row
            for row in candidates
            if _coverage_identity(row)[1] == golden_identity[1]
            and _nullish_hnoa_identity(_coverage_identity(row))
        ]
        if vin_matches:
            return vin_matches[0], None
    return None, f"identity mismatch for {golden_identity!r}"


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
    warnings = []
    golden_coverages = golden.get("coverages") or []
    if not golden_coverages:
        return errors, warnings

    meta = golden.get("_meta") or {}
    optional_codes = frozenset(meta.get("optional_coverages") or [])
    required_codes = frozenset(meta.get("required_coverages") or [])
    identity_required = frozenset(meta.get("identity_required") or [])

    extracted_coverages = extracted.get("coverages") or []
    extracted_codes = {
        row.get("coverage_code")
        for row in extracted_coverages
        if isinstance(row, dict) and row.get("coverage_code")
    }

    missing_required_codes = {
        code for code in required_codes if code not in extracted_codes
    }
    for code in missing_required_codes:
        if code not in extracted_codes:
            errors.append(f"CRITICAL coverage {code}: missing from extraction")

    for golden_row in golden_coverages:
        if not isinstance(golden_row, dict):
            continue
        code = golden_row.get("coverage_code")
        if not code:
            continue
        extracted_row, match_error = _find_matching_coverage(
            extracted_coverages,
            golden_row,
            identity_required,
        )
        if not extracted_row:
            if code in missing_required_codes:
                continue
            message = f"coverage {code}: {match_error}"
            if code in optional_codes:
                warnings.append(f"WARN {message}")
            else:
                errors.append(f"CRITICAL {message}")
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
    return errors, warnings


def compare_extraction(extracted, golden, *, carrier_config):
    """Compare canonical extraction output to a golden fixture."""
    critical_errors = []
    warnings = []

    policy_ext = extracted.get("policy", {})
    policy_gold = golden.get("policy", {})

    for field in carrier_config["critical"]:
        if field in carrier_config["skip"]:
            continue
        ext_val = normalize_policy_field(field, policy_ext.get(field))
        gold_val = normalize_policy_field(field, policy_gold.get(field))
        if ext_val != gold_val:
            critical_errors.append(
                f"CRITICAL {field}: expected '{gold_val}' got '{ext_val}'"
            )

    for coll in carrier_config["variable"]:
        ext_count = len(extracted.get(coll, []) or [])
        gold_count = len(golden.get(coll, []) or [])
        if abs(ext_count - gold_count) > carrier_config.get(
            "variable_count_tolerance", 1
        ):
            warnings.append(
                f"WARN {coll} count: expected ~{gold_count} got {ext_count}"
            )

    coverage_errors, coverage_warnings = compare_coverage_limits(extracted, golden)
    critical_errors.extend(coverage_errors)
    warnings.extend(coverage_warnings)

    return critical_errors, warnings
