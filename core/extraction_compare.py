"""Compare extraction payloads against golden fixtures for accuracy regression."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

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


@dataclass(frozen=True)
class ComparisonCheck:
    """One source-safe field observation produced by golden comparison."""

    field: str
    category: str
    matched: bool
    critical: bool
    expected: Any = None
    actual: Any = None
    message: str | None = None
    coverage_code: str | None = None
    unexpected: bool = False

    @property
    def status(self) -> str:
        if self.matched:
            return "correct"
        return "critical" if self.critical else "warning"

    def safe_dict(self) -> dict[str, Any]:
        """Serialize metrics without source or extracted values."""
        result = {
            "field": self.field,
            "category": self.category,
            "status": self.status,
            "critical": self.critical,
        }
        if self.coverage_code:
            result["coverage_code"] = self.coverage_code
        if self.unexpected:
            result["unexpected"] = True
        return result


@dataclass(frozen=True)
class ExtractionComparison:
    mode: str
    checks: tuple[ComparisonCheck, ...]

    @property
    def critical_errors(self) -> list[str]:
        return [
            check.message
            for check in self.checks
            if not check.matched and check.critical and check.message
        ]

    @property
    def warnings(self) -> list[str]:
        return [
            check.message
            for check in self.checks
            if not check.matched and not check.critical and check.message
        ]

    def safe_dict(self) -> dict[str, Any]:
        return {
            "compare_mode": self.mode,
            "checks": [check.safe_dict() for check in self.checks],
        }


def normalize(val):
    if val is None:
        return ""
    s = str(val).strip().lower()
    s = s.replace("$", "").replace(",", "")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def normalize_policy_field(field: str, value):
    """Normalize a policy value without treating a CSL display suffix as a value.

    Structured coverage rows carry the liability limit structure. In the
    legacy flat policy display, ``$1,000,000`` and ``$1,000,000 CSL`` express
    the same amount, so the presentation suffix must not create a regression
    on an otherwise equivalent COI fixture.
    """
    if field in {"effective_date", "expiration_date"}:
        from core.application.policy_normalization import normalize_ingestion_dates
        from core.application.errors import ApplicationValidationError
        dates = {field: value}
        try:
            normalize_ingestion_dates(dates)
            value = dates[field]
        except ApplicationValidationError:
            pass  # Malformed dates must still fail comparison.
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


def _coverage_field_prefix(row: dict) -> str:
    code, vehicle_vin, hnoa_basis, hnoa_attached_to = _coverage_identity(row)
    qualifiers = []
    if vehicle_vin is not None:
        qualifiers.append("vehicle")
    if hnoa_basis is not None:
        qualifiers.append("hnoa_basis")
    if hnoa_attached_to is not None:
        qualifiers.append("hnoa_attached")
    suffix = f"[{','.join(qualifiers)}]" if qualifiers else ""
    return f"coverages.{code or 'unknown'}{suffix}"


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


def compare_coverage_details(
    extracted: dict,
    golden: dict,
    *,
    mode: str | None = None,
) -> list[ComparisonCheck]:
    """Return field observations for canonical coverage rows.

    Structured fixtures are treated as exhaustive and therefore report
    unexpected extracted rows for precision metrics. Flat fixtures may carry a
    deliberately partial coverage sample, so they only measure declared rows.
    """
    checks: list[ComparisonCheck] = []
    golden_coverages = golden.get("coverages") or []
    if not golden_coverages:
        return checks

    compare_mode = mode or get_compare_mode(golden)
    meta = golden.get("_meta") or {}
    optional_codes = frozenset(meta.get("optional_coverages") or [])
    required_codes = frozenset(meta.get("required_coverages") or [])
    identity_required = frozenset(meta.get("identity_required") or [])

    extracted_coverages = [
        row for row in (extracted.get("coverages") or []) if isinstance(row, dict)
    ]
    matched_extracted_ids: set[int] = set()
    represented_required_codes: set[str] = set()

    for golden_row in golden_coverages:
        if not isinstance(golden_row, dict):
            continue
        code = golden_row.get("coverage_code")
        if not code:
            continue
        if code in required_codes:
            represented_required_codes.add(code)
        prefix = _coverage_field_prefix(golden_row)
        unmatched_extracted = [
            row for row in extracted_coverages if id(row) not in matched_extracted_ids
        ]
        extracted_row, match_error = _find_matching_coverage(
            unmatched_extracted,
            golden_row,
            identity_required,
        )
        if not extracted_row:
            optional = code in optional_codes
            message = f"coverage {code}: {match_error}"
            checks.append(
                ComparisonCheck(
                    field=f"{prefix}.presence",
                    category="coverage_presence",
                    matched=False,
                    critical=not optional,
                    expected="present",
                    actual=None,
                    message=("WARN " if optional else "CRITICAL ") + message,
                    coverage_code=code,
                )
            )
            continue

        matched_extracted_ids.add(id(extracted_row))
        checks.append(
            ComparisonCheck(
                field=f"{prefix}.presence",
                category="coverage_presence",
                matched=True,
                critical=True,
                expected="present",
                actual="present",
                coverage_code=code,
            )
        )
        for field in _coverage_limit_fields(golden_row):
            expected = _limit_value(golden_row, field)
            if expected is None:
                continue
            actual = _limit_value(extracted_row, field)
            matched = actual == expected
            checks.append(
                ComparisonCheck(
                    field=f"{prefix}.limits.{field}",
                    category="coverage_limit",
                    matched=matched,
                    critical=True,
                    expected=expected,
                    actual=actual,
                    message=(
                        None
                        if matched
                        else f"CRITICAL coverage {code}.{field}: expected {expected!r} got {actual!r}"
                    ),
                    coverage_code=code,
                )
            )
        expected_deductible = golden_row.get("deductible")
        if expected_deductible is not None:
            actual_deductible = extracted_row.get("deductible")
            matched = actual_deductible == expected_deductible
            checks.append(
                ComparisonCheck(
                    field=f"{prefix}.deductible",
                    category="coverage_deductible",
                    matched=matched,
                    critical=True,
                    expected=expected_deductible,
                    actual=actual_deductible,
                    message=(
                        None
                        if matched
                        else f"CRITICAL coverage {code}.deductible: expected {expected_deductible!r} got {actual_deductible!r}"
                    ),
                    coverage_code=code,
                )
            )

    extracted_codes = {
        row.get("coverage_code") for row in extracted_coverages if row.get("coverage_code")
    }
    for code in sorted(required_codes - represented_required_codes - extracted_codes):
        checks.append(
            ComparisonCheck(
                field=f"coverages.{code}.presence",
                category="coverage_presence",
                matched=False,
                critical=True,
                expected="present",
                actual=None,
                message=f"CRITICAL coverage {code}: missing from extraction",
                coverage_code=code,
            )
        )

    if compare_mode == "structured":
        for row in extracted_coverages:
            code = row.get("coverage_code")
            if not code or id(row) in matched_extracted_ids:
                continue
            prefix = _coverage_field_prefix(row)
            checks.append(
                ComparisonCheck(
                    field=f"{prefix}.presence",
                    category="coverage_presence",
                    matched=False,
                    critical=False,
                    expected=None,
                    actual="present",
                    message=f"WARN coverage {code}: unexpected in extraction",
                    coverage_code=code,
                    unexpected=True,
                )
            )

    return checks


def compare_coverage_limits(extracted, golden):
    checks = compare_coverage_details(extracted, golden)
    errors = [
        check.message
        for check in checks
        if not check.matched and check.critical and check.message
    ]
    warnings = [
        check.message
        for check in checks
        if not check.matched and not check.critical and check.message
    ]
    return errors, warnings


def compare_extraction_details(
    extracted: dict,
    golden: dict,
    *,
    carrier_config: dict,
) -> ExtractionComparison:
    """Compare canonical payloads and retain every measured field result."""
    mode = get_compare_mode(golden)
    checks: list[ComparisonCheck] = []

    policy_ext = extracted.get("policy", {})
    policy_gold = golden.get("policy", {})

    for field in carrier_config["critical"]:
        if field in carrier_config["skip"]:
            continue
        ext_val = normalize_policy_field(field, policy_ext.get(field))
        gold_val = normalize_policy_field(field, policy_gold.get(field))
        matched = ext_val == gold_val
        checks.append(
            ComparisonCheck(
                field=f"policy.{field}",
                category="policy",
                matched=matched,
                critical=True,
                expected=gold_val,
                actual=ext_val,
                message=(
                    None
                    if matched
                    else f"CRITICAL {field}: expected '{gold_val}' got '{ext_val}'"
                ),
            )
        )

    for coll in carrier_config["variable"]:
        if mode == "structured" and coll == "coverages":
            continue
        ext_count = len(extracted.get(coll, []) or [])
        gold_count = len(golden.get(coll, []) or [])
        tolerance = carrier_config.get("variable_count_tolerance", 1)
        matched = abs(ext_count - gold_count) <= tolerance
        checks.append(
            ComparisonCheck(
                field=f"collections.{coll}.count",
                category="collection_count",
                matched=matched,
                critical=False,
                expected=gold_count,
                actual=ext_count,
                message=(
                    None
                    if matched
                    else f"WARN {coll} count: expected ~{gold_count} got {ext_count}"
                ),
            )
        )

    checks.extend(compare_coverage_details(extracted, golden, mode=mode))
    return ExtractionComparison(mode=mode, checks=tuple(checks))


def compare_extraction(extracted, golden, *, carrier_config):
    """Compatibility wrapper returning human-readable errors and warnings."""
    comparison = compare_extraction_details(
        extracted,
        golden,
        carrier_config=carrier_config,
    )
    return comparison.critical_errors, comparison.warnings
