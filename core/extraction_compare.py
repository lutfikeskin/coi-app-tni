"""Compare extraction payloads against golden fixtures for accuracy regression."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from policyextract._util.vehicle import vin_for_storage
from policyextract.ontology.limits import FLAT_LIMIT_POLICY_KEYS, derive_limit_fields_for_diff
from policyextract.ontology.registry import COVERAGE_REGISTRY
from policyextract.pipeline.canonical import VEHICLE_REQUIRED_CODES

# From this version a golden holds only what a person read in the PDF, section by
# section. ``_meta.sections`` names the sections that were checked; a checked
# section is complete, so a blank value or a missing row means "not on document".
LABELLED_SCHEMA_VERSION = 2

CARRIER_COMPARE_CONFIGS: dict[str, dict[str, Any]] = {
    "default": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "carrier_name",
            "insured_name",
            "liability_limit",
            "underwriter_name",
        ],
        "variable": ["drivers", "vehicles", "coverages"],
        "skip": [],
    },
    "progressive": {
        "critical": [
            "policy_number",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "carrier_name",
            "underwriter_name",
            "insured_name",
        ],
        "variable": ["drivers", "vehicles"],
        "skip": ["um_uim_limit", "pip_limit"],
    },
    "geico": {
        "critical": [
            "policy_number",
            "insured_name",
            "carrier_name",
            "effective_date",
            "expiration_date",
            "liability_limit",
            "cargo_limit",
            "cargo_deductible",
            "reefer_limit",
            "reefer_deductible",
            "gl_occurrence_limit",
            "gl_general_aggregate",
            "gl_products_completed_operations_aggregate",
            "um_uim_limit",
        ],
        "variable": ["vehicles", "drivers"],
        "skip": ["insured_zip"],
    },
}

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
        from core.application.errors import ApplicationValidationError
        from core.application.policy_normalization import normalize_ingestion_dates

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


def carrier_compare_config(carrier: str | None) -> dict[str, Any]:
    key = (carrier or "default").strip().lower()
    return dict(CARRIER_COMPARE_CONFIGS.get(key) or CARRIER_COMPARE_CONFIGS["default"])


def is_labelled_golden(golden_data: dict) -> bool:
    version = (golden_data.get("_meta") or {}).get("schema_version")
    return isinstance(version, int) and version >= LABELLED_SCHEMA_VERSION


def get_compare_mode(golden_data: dict) -> str:
    if is_labelled_golden(golden_data):
        return "structured"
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
        _identity_value(row.get(field)) is not None for field in COVERAGE_IDENTITY_FIELDS[1:]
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


def _amount_check(prefix: str, code: str, name: str, expected, actual) -> ComparisonCheck:
    is_deductible = name == "deductible"
    matched = actual == expected
    return ComparisonCheck(
        field=f"{prefix}.{name}" if is_deductible else f"{prefix}.limits.{name}",
        category="coverage_deductible" if is_deductible else "coverage_limit",
        matched=matched,
        critical=True,
        expected=expected,
        actual=actual,
        message=(
            None
            if matched
            else f"CRITICAL coverage {code}.{name}: expected {expected!r} got {actual!r}"
        ),
        coverage_code=code,
    )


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
            if expected is not None:
                actual = _limit_value(extracted_row, field)
                checks.append(_amount_check(prefix, code, field, expected, actual))
        expected_deductible = golden_row.get("deductible")
        if expected_deductible is not None:
            checks.append(
                _amount_check(
                    prefix,
                    code,
                    "deductible",
                    expected_deductible,
                    extracted_row.get("deductible"),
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
        check.message for check in checks if not check.matched and check.critical and check.message
    ]
    warnings = [
        check.message
        for check in checks
        if not check.matched and not check.critical and check.message
    ]
    return errors, warnings


def _vin(row: dict, field: str) -> str | None:
    return vin_for_storage(row.get(field))


def _pair_labelled_rows(golden_rows: list[dict], extracted_rows: list[dict]):
    """Pair rows on coverage, vehicle and amounts, then with less and less.

    A row paired on coverage alone is the same coverage on another vehicle, which
    is one vehicle error and not a missing row plus an unexpected one.
    """

    def coverage(row):
        return row.get("coverage_code")

    def vehicle(row):
        return coverage(row), _vin(row, "vehicle_vin")

    def amounts(row):
        names = _coverage_limit_fields(row)
        return *vehicle(row), row.get("deductible"), *(_limit_value(row, name) for name in names)

    pairs, unpaired, remaining = [], list(golden_rows), list(extracted_rows)
    for key in (amounts, vehicle, coverage):
        waiting, unpaired = unpaired, []
        for row in waiting:
            index = next((i for i, other in enumerate(remaining) if key(other) == key(row)), None)
            if index is None:
                unpaired.append(row)
            else:
                pairs.append((row, remaining.pop(index)))
    return pairs + [(row, None) for row in unpaired], remaining


def _presence_check(
    field: str, category: str, label: str, *, found: bool, value: str = "present", **extra
) -> ComparisonCheck:
    """A row the document lists (``found`` or not) or, with ``unexpected``, one it does not."""
    unexpected = extra.get("unexpected", False)
    problem = "unexpected in extraction" if unexpected else "missing from extraction"
    matched = found and not unexpected
    return ComparisonCheck(
        field=field,
        category=category,
        matched=matched,
        critical=True,
        expected=None if unexpected else value,
        actual=value if found else None,
        message=None if matched else f"CRITICAL {label}: {problem}",
        **extra,
    )


def _compare_labelled_coverages(extracted: dict, golden: dict) -> list[ComparisonCheck]:
    checks: list[ComparisonCheck] = []
    pairs, unexpected = _pair_labelled_rows(
        [row for row in golden.get("coverages") or [] if row.get("coverage_code")],
        [row for row in extracted.get("coverages") or [] if isinstance(row, dict)],
    )
    for golden_row, extracted_row in pairs:
        code = golden_row["coverage_code"]
        prefix = f"coverages.{code}"
        checks.append(
            _presence_check(
                f"{prefix}.presence",
                "coverage_presence",
                f"coverage {code}",
                found=extracted_row is not None,
                coverage_code=code,
            )
        )
        if extracted_row is None:
            continue
        expected_vin, actual_vin = (
            _vin(golden_row, "vehicle_vin"),
            _vin(extracted_row, "vehicle_vin"),
        )
        vehicle_specific = code in VEHICLE_REQUIRED_CODES
        if vehicle_specific or expected_vin or actual_vin:
            matched = expected_vin == actual_vin
            level = "CRITICAL" if vehicle_specific else "WARN"
            checks.append(
                ComparisonCheck(
                    field=f"{prefix}.vehicle",
                    category="coverage_vehicle",
                    matched=matched,
                    critical=vehicle_specific,
                    expected=expected_vin,
                    actual=actual_vin,
                    message=None if matched else f"{level} coverage {code}: wrong vehicle",
                    coverage_code=code,
                )
            )
        for name in (*_coverage_limit_fields(golden_row), "deductible"):
            if name == "deductible":
                expected, actual = golden_row.get(name), extracted_row.get(name)
            else:
                expected, actual = _limit_value(golden_row, name), _limit_value(extracted_row, name)
            if expected is not None or actual is not None:
                checks.append(_amount_check(prefix, code, name, expected, actual))
    for row in unexpected:
        code = str(row.get("coverage_code") or "unknown")
        checks.append(
            _presence_check(
                f"coverages.{code}.presence",
                "coverage_presence",
                f"coverage {code}",
                found=True,
                coverage_code=code,
                unexpected=True,
            )
        )
    return checks


def _compare_labelled_vehicles(extracted: dict, golden: dict) -> list[ComparisonCheck]:
    """Compare vehicles by VIN, then describe each pair. Field names never carry a VIN."""
    golden_rows = golden.get("vehicles") or []
    extracted_rows = [row for row in extracted.get("vehicles") or [] if isinstance(row, dict)]
    expected = [_vin(row, "vin") for row in golden_rows]
    actual = [_vin(row, "vin") for row in extracted_rows]
    remaining = [row for row in extracted_rows if _vin(row, "vin")]
    checks = []
    for golden_row, vin in zip(golden_rows, expected, strict=True):
        if vin is None:
            continue
        match = next((row for row in remaining if _vin(row, "vin") == vin), None)
        checks.append(
            _presence_check(
                "vehicles.vin", "vehicle", "vehicle", found=match is not None, value=vin
            )
        )
        if match is None:
            continue
        remaining.remove(match)
        for name in ("year", "make", "model"):
            # Documents abbreviate makes and models, so a difference is a warning.
            wanted, got = normalize(golden_row.get(name)), normalize(match.get(name))
            if wanted or got:
                checks.append(
                    ComparisonCheck(
                        field=f"vehicles.{name}",
                        category="vehicle",
                        matched=wanted == got,
                        critical=False,
                        expected=wanted,
                        actual=got,
                        message=None if wanted == got else f"WARN vehicle {name} differs",
                    )
                )
    checks.extend(
        _presence_check(
            "vehicles.vin",
            "vehicle",
            "vehicle",
            found=True,
            value=_vin(row, "vin"),
            unexpected=True,
        )
        for row in remaining
    )
    without_vin = (expected.count(None), actual.count(None))
    if any(without_vin):
        matched = without_vin[0] == without_vin[1]
        checks.append(
            ComparisonCheck(
                field="vehicles.without_vin",
                category="vehicle",
                matched=matched,
                critical=True,
                expected=without_vin[0],
                actual=without_vin[1],
                message=None if matched else "CRITICAL vehicles without a VIN: different count",
            )
        )
    return checks


def _policy_check(field: str, expected, actual) -> ComparisonCheck:
    gold_val, ext_val = (
        normalize_policy_field(field, expected),
        normalize_policy_field(field, actual),
    )
    matched = ext_val == gold_val
    return ComparisonCheck(
        field=f"policy.{field}",
        category="policy",
        matched=matched,
        critical=True,
        expected=gold_val,
        actual=ext_val,
        message=None if matched else f"CRITICAL {field}: expected '{gold_val}' got '{ext_val}'",
    )


def _compare_labelled(extracted: dict, golden: dict, carrier_config: dict) -> list[ComparisonCheck]:
    sections = (golden.get("_meta") or {}).get("sections") or {}
    policy_ext, policy_gold = extracted.get("policy") or {}, golden.get("policy") or {}
    # A golden has no summary limits of its own: they follow from its coverage rows.
    summary_limits = derive_limit_fields_for_diff(
        [
            {**COVERAGE_REGISTRY.get(row.get("coverage_code"), {}), **row}
            for row in golden.get("coverages") or []
        ]
    )
    checks = []
    for field in carrier_config["critical"]:
        if field in carrier_config["skip"]:
            continue
        section = "coverages" if field in FLAT_LIMIT_POLICY_KEYS else "policy"
        if section in sections:
            expected = summary_limits.get(field, policy_gold.get(field))
            checks.append(_policy_check(field, expected, policy_ext.get(field)))
    if "vehicles" in sections:
        checks.extend(_compare_labelled_vehicles(extracted, golden))
    if "coverages" in sections:
        checks.extend(_compare_labelled_coverages(extracted, golden))
    return checks


def compare_extraction_details(
    extracted: dict,
    golden: dict,
    *,
    carrier_config: dict,
) -> ExtractionComparison:
    """Compare canonical payloads and retain every measured field result."""
    mode = get_compare_mode(golden)
    if is_labelled_golden(golden):
        return ExtractionComparison(
            mode=mode, checks=tuple(_compare_labelled(extracted, golden, carrier_config))
        )
    checks: list[ComparisonCheck] = []

    policy_ext = extracted.get("policy", {})
    policy_gold = golden.get("policy", {})

    for field in carrier_config["critical"]:
        if field in carrier_config["skip"]:
            continue
        checks.append(_policy_check(field, policy_gold.get(field), policy_ext.get(field)))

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
