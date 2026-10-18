"""Source-backed, paired comparison for private extraction evaluations.

This module intentionally does not use one model's output as a reference for
the other model.  Reference files are authored from the source PDFs and may be
only ``ai_source_checked`` until a person reviews them.  The evaluator reports
that provenance and never upgrades it to certified accuracy.

The source reference format is deliberately small and flexible::

    {
      "case_id": "case-001",
      "pdf_sha256": "...",
      "route": {"product_type": "personal_auto",
                "document_type": "declarations_page",
                "extraction_goal": "full_policy"},
      "review": {"status": "ai_source_checked", "human_reviewed": false},
      "expected": {"policy": {"effective_date": "2026-01-01"},
                   "coverages": [{"coverage_code": "AUTO_LIAB_BI",
                                  "limits": {"per_person": 100000}}]},
      "evidence": [{"path": "source/case-001-p1.png", "page": 1,
                    "quote": "..."}],
      "uncertain_fields": ["policy.premium"],
      "exhaustive_collections": ["coverages"]
    }

Only populated expected leaves are scored.  Missing/empty values in the
actual output are missing facts; unknown extra facts are not hallucinations
unless the reference explicitly marks that collection exhaustive.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

REFERENCE_VERSION = 1
MODEL_IDS = ("gemini", "luna")
COLLECTIONS = ("coverages", "vehicles", "drivers")
NULLISH = {"", "null", "none", "n/a", "na", "unknown", "not provided"}
IDENTIFIER_PARTS = {
    "policy_number",
    "parent_policy_number",
    "vin",
    "vehicle_vin",
    "license_number",
    "license_no",
    "insured_zip",
    "zip",
    "naic_number",
    "dot_number",
    "motor_carrier_id",
}
BOOLEAN_PARTS = {"is_excluded", "mcs90_noted", "is_stacked"}
NUMERIC_PARTS = {
    "premium",
    "deductible",
    "per_person",
    "per_accident",
    "per_occurrence",
    "combined_single_limit",
    "aggregate",
    "year",
    "gvw",
}

# A source fact in one of these fields can alter policy issuance or a COI.
CRITICAL_FIELD_PARTS = {
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "insured_address",
    "vin",
    "vehicle_vin",
    "coverage_code",
    "limits",
    "deductible",
}


class ObjectiveEvaluationError(ValueError):
    """The objective protocol or a source reference is invalid."""


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def sha256_json(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256_bytes(encoded.encode("utf-8"))


def _is_nullish(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in NULLISH
    return False


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(float(value)) else None
    if not isinstance(value, str):
        return None
    text = value.strip().replace(",", "").replace("$", "")
    text = re.sub(r"\s+(?:usd|dollars?)$", "", text, flags=re.IGNORECASE)
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text):
        return None
    parsed = float(text)
    if not math.isfinite(parsed):
        return None
    return int(parsed) if parsed.is_integer() else parsed


def _date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not re.search(r"\d", text):
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def normalize_scalar(value: Any) -> Any:
    """Normalize presentation differences without changing the underlying fact."""
    if _is_nullish(value):
        return None
    numeric = _number(value)
    if numeric is not None:
        return numeric
    parsed_date = _date(value)
    if parsed_date is not None:
        return parsed_date
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).casefold().strip()
        text = re.sub(r"\s+", " ", text)
        # A display-only punctuation difference should not be a quality error.
        text = re.sub(r"[\u2010-\u2015]", "-", text)
        return text
    return value


def normalize_field(path: str, value: Any) -> Any:
    """Normalize with field semantics so identifiers keep leading zeroes."""
    if _is_nullish(value):
        return None
    parts = {part.casefold() for part in path.replace("[", ".").replace("]", "").split(".")}
    field = next((part for part in reversed(path.casefold().split(".")) if part), "")
    if field in IDENTIFIER_PARTS or parts & IDENTIFIER_PARTS:
        if isinstance(value, bool):
            return value
        return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value))).strip().casefold()
    if field in BOOLEAN_PARTS:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
        if text in {"true", "yes", "y", "1"}:
            return True
        if text in {"false", "no", "n", "0"}:
            return False
    if field in NUMERIC_PARTS or field.endswith(("_amount", "_limit")):
        numeric = _number(value)
        if numeric is not None:
            return numeric
    if field.endswith("_date") or field == "date":
        parsed_date = _date(value)
        if parsed_date is not None:
            return parsed_date
    if isinstance(value, bool):
        return value
    return normalize_scalar(value)


def normalize_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): normalize_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize_value(item) for item in value]
    return normalize_scalar(value)


def _path_join(prefix: str, key: Any) -> str:
    return f"{prefix}.{key}" if prefix else str(key)


def flatten_leaves(value: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten mappings into scored leaf paths; lists remain collection values."""
    if isinstance(value, Mapping):
        leaves: dict[str, Any] = {}
        for key, child in value.items():
            leaves.update(flatten_leaves(child, _path_join(prefix, key)))
        return leaves
    if isinstance(value, (list, tuple)):
        return {prefix: value} if prefix else {}
    return {prefix: value} if prefix else {}


def _field_is_critical(path: str) -> bool:
    parts = set(path.casefold().split("."))
    return bool(parts & CRITICAL_FIELD_PARTS)


def _identity_value(row: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in row and not _is_nullish(row[name]):
            return normalize_scalar(row[name])
    return None


def collection_identity(collection: str, row: Mapping[str, Any]) -> tuple[Any, ...] | None:
    """Return semantic identity; retain vehicle association for coverages."""
    if collection == "coverages":
        code = _identity_value(row, "coverage_code", "code", "coverage")
        vin = _identity_value(row, "vehicle_vin", "vin", "vehicle_id")
        basis = _identity_value(row, "hnoa_basis")
        attached = _identity_value(row, "hnoa_attached_to")
        return (code, vin, basis, attached) if code is not None else None
    if collection == "vehicles":
        vin = _identity_value(row, "vin", "vehicle_vin", "vehicle_id")
        if vin is not None:
            return ("vin", vin)
        return (
            "vehicle",
            _identity_value(row, "year"),
            _identity_value(row, "make"),
            _identity_value(row, "model"),
        )
    if collection == "drivers":
        key = _identity_value(row, "driver_id", "license_number", "license_no")
        if key is not None:
            return ("id", key)
        return (
            "driver",
            _identity_value(row, "name", "full_name", "driver_name"),
            _identity_value(row, "dob"),
        )
    if collection == "compliance":
        return ("compliance",)
    return None


def _rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        # Some model payloads wrap a collection under its plural key.
        for key in COLLECTIONS:
            if isinstance(value.get(key), list):
                return [row for row in value[key] if isinstance(row, Mapping)]
        return [dict(value)]
    return [row for row in (value or []) if isinstance(row, Mapping)]


def _actual_collection(payload: Mapping[str, Any], collection: str) -> list[dict[str, Any]]:
    value = payload.get(collection)
    if value is None and isinstance(payload.get("policy"), Mapping):
        value = payload["policy"].get(collection)
    return _rows(value)


def _expected_sections(reference: Mapping[str, Any]) -> Mapping[str, Any]:
    expected = reference.get("expected")
    if not isinstance(expected, Mapping):
        raise ObjectiveEvaluationError("reference expected must be an object")
    return expected


def project_reference(reference: Mapping[str, Any], *, mode: str) -> dict:
    """Project source facts onto the contract being evaluated.

    ``controlled`` evaluates the common extraction contract. ``application``
    additionally evaluates COI-summary roots when the final application
    payload exposes them. Unsupported source roots remain auditable exclusions
    and never become missing model facts.
    """
    if mode not in {"controlled", "application"}:
        raise ObjectiveEvaluationError(f"unknown evaluation projection: {mode}")
    projected = deepcopy(dict(reference))
    expected = dict(_expected_sections(reference))
    route = reference.get("route") or {}
    if mode == "controlled" and route.get("extraction_goal") == "endorsement_summary":
        allowed = {"endorsement"}
    elif mode == "controlled":
        allowed = {"policy", "coverages", "vehicles", "drivers", "compliance"}
    else:
        allowed = {
            "policy",
            "coverages",
            "vehicles",
            "drivers",
            "compliance",
            "endorsement",
            "insured",
            "certificate_holder",
            "producer",
        }
        # ``policies`` is the COI-specific representation of the same policy
        # identity/terms. The canonical policy projection is the authority;
        # retaining both would double-count the same source facts.
        if expected.get("policy"):
            allowed.discard("policies")
    excluded: list[str] = []
    for root, value in expected.items():
        if root in allowed:
            continue
        if isinstance(value, list):
            excluded.append(root)
            continue
        excluded.extend(flatten_leaves(value, root))
    projected["expected"] = {root: value for root, value in expected.items() if root in allowed}
    projected["_contract_excluded_paths"] = sorted(excluded)
    return projected


def _exhaustive(reference: Mapping[str, Any], collection: str) -> bool:
    value = reference.get("exhaustive_collections", ())
    if isinstance(value, Mapping):
        return bool(value.get(collection))
    return (
        collection in value if isinstance(value, Iterable) and not isinstance(value, str) else False
    )


def _uncertain_matches(check: Mapping[str, Any], pattern: str) -> bool:
    if str(check.get("field") or "").casefold() == pattern.casefold():
        return True
    identity = check.get("identity")
    if not isinstance(identity, tuple) or not identity or identity[0] is None:
        return False
    coverage_pattern = pattern.casefold()
    if (
        not coverage_pattern.startswith("coverages.")
        or identity[0] != coverage_pattern.split(".", 2)[1]
    ):
        return False
    suffix = coverage_pattern.split(".", 2)[2:]
    if not suffix:
        return True
    field = str(check.get("field") or "")
    marker = field.find("].")
    return marker >= 0 and field[marker + 2 :].startswith(".".join(suffix))


def _uncertain_identity_scope(
    collection: str,
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
    patterns: set[str],
) -> bool:
    """Allow a row match when only an explicitly uncertain identity differs."""
    if collection == "coverages":
        expected_code = _identity_value(expected, "coverage_code", "code", "coverage")
        actual_code = _identity_value(actual, "coverage_code", "code", "coverage")
        if expected_code is None or expected_code != actual_code:
            return False
        for pattern in patterns:
            lowered = pattern.casefold()
            if lowered.startswith(f"coverages.{str(expected_code).casefold()}") and any(
                token in lowered for token in ("vehicle_vin", ".vin", "vehicle_id")
            ):
                return True
    if collection == "vehicles":
        expected_vin = _identity_value(expected, "vin", "vehicle_vin", "vehicle_id")
        actual_vin = _identity_value(actual, "vin", "vehicle_vin", "vehicle_id")
        if expected_vin == actual_vin:
            return False
        if any(
            "vehicles" in pattern.casefold()
            and any(token in pattern.casefold() for token in (".vin", "vehicle_vin", "vehicle_id"))
            for pattern in patterns
        ):
            stable_fields = ("year", "make", "model")
            return all(
                _compare_scalar(expected.get(field), actual.get(field), f"vehicles.{field}")
                for field in stable_fields
                if not _is_nullish(expected.get(field))
            )
    return False


def _compare_scalar(expected: Any, actual: Any, path: str = "") -> bool:
    left = normalize_field(path, expected)
    right = normalize_field(path, actual)
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    return left == right


def _compare_mapping(
    expected: Mapping[str, Any], actual: Mapping[str, Any], prefix: str
) -> list[dict]:
    checks: list[dict] = []
    for path, expected_value in flatten_leaves(expected, prefix).items():
        if _is_nullish(expected_value):
            continue
        # ``actual`` is looked up by path so missing vs empty is observable.
        current: Any = actual
        found = True
        for part in path.split(".")[len(prefix.split(".")) if prefix else 0 :]:
            if not isinstance(current, Mapping) or part not in current:
                found = False
                break
            current = current[part]
        matched = found and _compare_scalar(expected_value, current, path)
        checks.append(
            {
                "field": path,
                "category": "fact",
                "status": "correct"
                if matched
                else "missing"
                if not found or _is_nullish(current)
                else "wrong",
                "critical": _field_is_critical(path),
            }
        )
    return checks


def _coverage_scope_compatible(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
    *,
    expected_rows: list[Mapping[str, Any]],
    actual_rows: list[Mapping[str, Any]],
    expected_payload: Mapping[str, Any] | None,
    actual_payload: Mapping[str, Any] | None,
) -> bool:
    """Allow policy-wide vs sole-vehicle scope when it is unambiguous.

    Several carrier documents print a coverage once for the policy while the
    extraction schema permits a VIN on every row. A one-vehicle policy-wide
    row and a sole VIN row carry the same source fact. With multiple vehicles,
    the scope remains material and must be represented explicitly.
    """
    expected_code = _identity_value(expected, "coverage_code", "code", "coverage")
    actual_code = _identity_value(actual, "coverage_code", "code", "coverage")
    if expected_code != actual_code:
        return False
    expected_vin = _identity_value(expected, "vehicle_vin", "vin", "vehicle_id")
    actual_vin = _identity_value(actual, "vehicle_vin", "vin", "vehicle_id")
    if expected_vin == actual_vin:
        return True
    if expected_vin is None and actual_vin is not None:
        code_rows = [
            row
            for row in actual_rows
            if _identity_value(row, "coverage_code", "code", "coverage") == expected_code
        ]
        if len(code_rows) != 1:
            return False
        source_vehicles = _rows((expected_payload or {}).get("vehicles"))
        if not source_vehicles and isinstance((expected_payload or {}).get("policy"), Mapping):
            source_vehicles = _rows((expected_payload or {})["policy"].get("vehicles"))
        source_vins = {
            value
            for row in source_vehicles
            if (value := _identity_value(row, "vin", "vehicle_vin", "vehicle_id")) is not None
        }
        actual_vehicles = _rows((actual_payload or {}).get("vehicles"))
        if not actual_vehicles and isinstance((actual_payload or {}).get("policy"), Mapping):
            actual_vehicles = _rows((actual_payload or {})["policy"].get("vehicles"))
        actual_vins = {
            value
            for row in actual_vehicles
            if (value := _identity_value(row, "vin", "vehicle_vin", "vehicle_id")) is not None
        }
        return len(source_vins) == len(actual_vins) == 1 and source_vins == actual_vins == {
            actual_vin
        }
    if expected_vin is not None and actual_vin is None:
        expected_vins = {
            value
            for row in expected_rows
            if (value := _identity_value(row, "vehicle_vin", "vin", "vehicle_id")) is not None
        }
        vehicles = _rows((actual_payload or {}).get("vehicles"))
        known_vins = {
            value
            for row in vehicles
            if (value := _identity_value(row, "vin", "vehicle_vin", "vehicle_id")) is not None
        }
        if not known_vins:
            known_vins = {
                value
                for row in expected_rows
                if (value := _identity_value(row, "vehicle_vin", "vin", "vehicle_id")) is not None
            }
        return len(expected_vins) == len(known_vins) == 1 and expected_vins == known_vins
    return False


def _compare_collection(
    collection: str,
    expected: Any,
    actual: Any,
    exhaustive: bool,
    *,
    expected_payload: Mapping[str, Any] | None = None,
    actual_payload: Mapping[str, Any] | None = None,
    uncertain_patterns: set[str] | None = None,
) -> list[dict]:
    expected_rows = _rows(expected)
    actual_rows = _rows(actual)
    checks: list[dict] = []
    used: set[int] = set()
    uncertain_patterns = uncertain_patterns or set()
    for index, expected_row in enumerate(expected_rows):
        identity = collection_identity(collection, expected_row)
        match_index = None
        for candidate_index, actual_row in enumerate(actual_rows):
            if candidate_index in used:
                continue
            if identity is not None and collection_identity(collection, actual_row) == identity:
                match_index = candidate_index
                break
            if collection == "coverages" and _coverage_scope_compatible(
                expected_row,
                actual_row,
                expected_rows=expected_rows,
                actual_rows=actual_rows,
                expected_payload=expected_payload,
                actual_payload=actual_payload,
            ):
                match_index = candidate_index
                break
            if _uncertain_identity_scope(collection, expected_row, actual_row, uncertain_patterns):
                match_index = candidate_index
                break
        label = f"{collection}[{index}]"
        if match_index is None:
            checks.append(
                {
                    "field": f"{label}.presence",
                    "category": "collection_presence",
                    "status": "missing",
                    "critical": collection == "coverages",
                    "identity": identity,
                }
            )
            for field, expected_value in flatten_leaves(expected_row, label).items():
                if _is_nullish(expected_value):
                    continue
                checks.append(
                    {
                        "field": field,
                        "category": "collection_fact",
                        "status": "missing",
                        "critical": _field_is_critical(field),
                        "identity": identity,
                    }
                )
            continue
        used.add(match_index)
        actual_row = actual_rows[match_index]
        checks.append(
            {
                "field": f"{label}.presence",
                "category": "collection_presence",
                "status": "correct",
                "critical": collection == "coverages",
                "identity": identity,
            }
        )
        for field, expected_value in flatten_leaves(expected_row, label).items():
            if _is_nullish(expected_value):
                continue
            relative = field[len(label) + 1 :]
            current: Any = actual_row
            found = True
            for part in relative.split("."):
                if not isinstance(current, Mapping) or part not in current:
                    found = False
                    break
                current = current[part]
            matched = found and _compare_scalar(expected_value, current, field)
            scope_equivalent = (
                collection == "coverages"
                and relative in {"vehicle_vin", "vin", "vehicle_id"}
                and _coverage_scope_compatible(
                    expected_row,
                    actual_row,
                    expected_rows=expected_rows,
                    actual_rows=actual_rows,
                    expected_payload=expected_payload,
                    actual_payload=actual_payload,
                )
            )
            if scope_equivalent:
                matched = True
            checks.append(
                {
                    "field": field,
                    "category": "collection_fact",
                    "status": "correct"
                    if matched
                    else "missing"
                    if not found or _is_nullish(current)
                    else "wrong",
                    "critical": _field_is_critical(field),
                    "identity": identity,
                }
            )
    if exhaustive:
        for index, row in enumerate(actual_rows):
            if index not in used:
                equivalent_duplicate = False
                if collection == "coverages":
                    for expected_row in expected_rows:
                        expected_code = _identity_value(
                            expected_row, "coverage_code", "code", "coverage"
                        )
                        actual_code = _identity_value(row, "coverage_code", "code", "coverage")
                        if expected_code is None or expected_code != actual_code:
                            continue
                        expected_vin = _identity_value(
                            expected_row, "vehicle_vin", "vin", "vehicle_id"
                        )
                        actual_vin = _identity_value(row, "vehicle_vin", "vin", "vehicle_id")
                        if expected_vin is not None or actual_vin is None:
                            continue
                        equivalent_duplicate = all(
                            _compare_scalar(value, row.get(field), f"{collection}.{field}")
                            for field, value in flatten_leaves(expected_row).items()
                            if field not in {"vehicle_vin", "vin", "vehicle_id"}
                            and not _is_nullish(value)
                        )
                        if equivalent_duplicate:
                            break
                if equivalent_duplicate:
                    continue
                checks.append(
                    {
                        "field": f"{collection}[{index}].presence",
                        "category": "unsupported_extra",
                        "status": "unsupported_extra",
                        "critical": collection in {"coverages", "vehicles", "drivers"},
                        "identity": collection_identity(collection, row),
                    }
                )
    return checks


def validate_reference(reference: Mapping[str, Any], *, pdf_path: Path | None = None) -> None:
    if reference.get("case_id") is None:
        raise ObjectiveEvaluationError("reference case_id is required")
    if reference.get("pdf_sha256") and pdf_path is not None:
        actual = sha256_bytes(pdf_path.read_bytes())
        if actual != reference["pdf_sha256"]:
            raise ObjectiveEvaluationError(f"{reference['case_id']}: PDF hash mismatch")
    review = reference.get("review") or {}
    if review.get("status") != "ai_source_checked":
        raise ObjectiveEvaluationError(f"{reference['case_id']}: source review status is required")
    if not isinstance(reference.get("evidence"), list) or not reference["evidence"]:
        raise ObjectiveEvaluationError(f"{reference['case_id']}: evidence is required")
    _expected_sections(reference)


def load_references(root: Path, cohort_root: Path | None = None) -> dict[str, dict]:
    """Load and validate one JSON source reference per opaque case id."""
    paths = sorted(root.glob("case-*.json")) + sorted((root / "references").glob("case-*.json"))
    references: dict[str, dict] = {}
    for path in paths:
        reference = json.loads(path.read_text(encoding="utf-8"))
        validate_reference(reference)
        case_id = str(reference["case_id"])
        if case_id in references:
            raise ObjectiveEvaluationError(f"duplicate source reference: {case_id}")
        pdf_path = None
        if cohort_root is not None:
            manifest = json.loads((cohort_root / "manifest.json").read_text(encoding="utf-8"))
            entry = next((item for item in manifest["cases"] if item["id"] == case_id), None)
            if entry is None:
                raise ObjectiveEvaluationError(f"{case_id}: missing from cohort")
            pdf_path = (cohort_root / entry["pdf_path"]).resolve()
            validate_reference(reference, pdf_path=pdf_path)
        references[case_id] = reference
    if not references:
        raise ObjectiveEvaluationError(f"no source reference JSON found under {root}")
    return references


def evaluate_case(reference: Mapping[str, Any], actual: Mapping[str, Any] | None) -> dict:
    """Evaluate one model output against source facts, preserving failure state."""
    provider_failure = not isinstance(actual, Mapping)
    actual = actual if isinstance(actual, Mapping) else {}
    expected = _expected_sections(reference)
    excluded: set[str] = set()
    for item in reference.get("uncertain_fields") or ():
        if isinstance(item, str):
            excluded.add(item)
        elif isinstance(item, Mapping) and isinstance(item.get("path"), str):
            excluded.add(item["path"])
    checks: list[dict] = []
    for section, expected_value in expected.items():
        if section in COLLECTIONS:
            checks.extend(
                _compare_collection(
                    section,
                    expected_value,
                    _actual_collection(actual, section),
                    _exhaustive(reference, section),
                    expected_payload=expected,
                    actual_payload=actual,
                    uncertain_patterns=excluded,
                )
            )
        elif isinstance(expected_value, Mapping):
            actual_value = actual.get(section)
            if not isinstance(actual_value, Mapping):
                actual_value = {}
            checks.extend(_compare_mapping(expected_value, actual_value, section))
        elif not _is_nullish(expected_value):
            value = actual.get(section)
            matched = _compare_scalar(expected_value, value, section)
            checks.append(
                {
                    "field": section,
                    "category": "fact",
                    "status": "correct"
                    if matched
                    else "missing"
                    if _is_nullish(value)
                    else "wrong",
                    "critical": _field_is_critical(section),
                }
            )
    for check in checks:
        if any(_uncertain_matches(check, pattern) for pattern in excluded):
            check["status"] = "excluded_uncertain"
            check["excluded"] = True
    measured = [
        check
        for check in checks
        if not check.get("excluded") and check["status"] != "unsupported_extra"
    ]
    correct = sum(check["status"] == "correct" for check in measured)
    missing = sum(check["status"] == "missing" for check in measured)
    wrong = sum(check["status"] == "wrong" for check in measured)
    critical = sum(
        check["status"] in {"missing", "wrong", "unsupported_extra"} and check["critical"]
        for check in measured
        + [check for check in checks if check["status"] == "unsupported_extra"]
    )
    extras = sum(check["status"] == "unsupported_extra" for check in checks)
    if provider_failure:
        checks.insert(
            0,
            {
                "field": "pipeline",
                "category": "pipeline",
                "status": "provider_failure",
                "critical": True,
            },
        )
    return {
        "case_id": reference["case_id"],
        "status": "provider_failure" if provider_failure else "success",
        "review_provenance": reference["review"],
        "pipeline_failure": provider_failure,
        "checks": checks,
        "metrics": {
            "compared_facts": len(measured),
            "correct_facts": correct,
            "missing_facts": missing,
            "wrong_facts": wrong,
            "critical_errors": critical,
            "unsupported_extras": extras,
            "recall": correct / len(measured) if measured else None,
            "precision_on_declared_facts": correct / (correct + wrong) if correct + wrong else None,
        },
    }


def summarize_model(case_results: list[Mapping[str, Any]], *, model: str) -> dict:
    scored_cases = [
        item for item in case_results if item.get("status") in {"success", "provider_failure"}
    ]
    successes = [item for item in scored_cases if item.get("status") == "success"]
    metric_keys = (
        "compared_facts",
        "correct_facts",
        "missing_facts",
        "wrong_facts",
        "critical_errors",
        "unsupported_extras",
    )
    totals = {
        key: sum(int((item.get("metrics") or {}).get(key, 0)) for item in scored_cases)
        for key in metric_keys
    }
    recalls = [
        item["metrics"]["recall"]
        for item in scored_cases
        if item.get("metrics", {}).get("recall") is not None
    ]
    precisions = [
        item["metrics"]["precision_on_declared_facts"]
        for item in scored_cases
        if item.get("metrics", {}).get("precision_on_declared_facts") is not None
    ]
    return {
        "model": model,
        "case_count": len(case_results),
        "successful_cases": len(successes),
        "provider_failures": sum(item.get("status") == "provider_failure" for item in case_results),
        **totals,
        "recall": totals["correct_facts"] / totals["compared_facts"]
        if totals["compared_facts"]
        else None,
        "precision_on_declared_facts": totals["correct_facts"]
        / (totals["correct_facts"] + totals["wrong_facts"])
        if totals["correct_facts"] + totals["wrong_facts"]
        else None,
        "mean_case_recall": sum(recalls) / len(recalls) if recalls else None,
        "mean_case_precision_on_declared_facts": sum(precisions) / len(precisions)
        if precisions
        else None,
        "accuracy_claim": "source references are ai_source_checked and are not human-certified",
    }


def compare_paired(
    references: Mapping[str, Mapping[str, Any]],
    outputs: Mapping[str, Mapping[str, Mapping[str, Any] | None]],
) -> dict:
    """Build a redaction-friendly paired report from already captured outputs."""
    # Keep the v2 representation repair evaluation-only and lazy so the
    # source scorer remains importable without a circular module import.
    from .normalization_v2 import normalize

    def score_case(model: str, case_id: str) -> dict:
        reference = references[case_id]
        actual = (outputs.get(model) or {}).get(case_id)
        expected_digest = sha256_json(reference.get("expected"))
        prepared = normalize(reference, actual)
        if sha256_json(reference.get("expected")) != expected_digest:
            raise ObjectiveEvaluationError(f"{case_id}: source expected facts were mutated")
        scoring_reference = dict(reference)
        scoring_reference["expected"] = prepared.expected
        result = evaluate_case(scoring_reference, prepared.actual)
        result["scoring_version"] = 2
        result["normalization"] = prepared.metadata()
        return result

    model_results: dict[str, list[dict]] = {}
    for model in MODEL_IDS:
        model_results[model] = [score_case(model, case_id) for case_id in sorted(references)]
    paired = []
    for case_id in sorted(references):
        left = next(item for item in model_results["gemini"] if item["case_id"] == case_id)
        right = next(item for item in model_results["luna"] if item["case_id"] == case_id)
        paired.append(
            {
                "case_id": case_id,
                "gemini_critical_errors": (left.get("metrics") or {}).get("critical_errors", 1),
                "luna_critical_errors": (right.get("metrics") or {}).get("critical_errors", 1),
                "gemini_recall": (left.get("metrics") or {}).get("recall"),
                "luna_recall": (right.get("metrics") or {}).get("recall"),
            }
        )
    normalization_metadata = {
        model: {item["case_id"]: item.get("normalization", {}) for item in results}
        for model, results in model_results.items()
    }
    return {
        "schema_version": REFERENCE_VERSION,
        "scoring_version": 2,
        "source_review_status": "ai_source_checked; human_reviewed status retained per case",
        "normalization": {
            "version": 2,
            "per_model_case": normalization_metadata,
        },
        "contract_exclusions": {
            case_id: list(reference.get("_contract_excluded_paths") or [])
            for case_id, reference in references.items()
            if reference.get("_contract_excluded_paths")
        },
        "models": {
            model: summarize_model(results, model=model) for model, results in model_results.items()
        },
        "cases": paired,
        "detailed_results": model_results,
    }


__all__ = [
    "COLLECTIONS",
    "MODEL_IDS",
    "ObjectiveEvaluationError",
    "collection_identity",
    "compare_paired",
    "evaluate_case",
    "flatten_leaves",
    "load_references",
    "normalize_scalar",
    "normalize_value",
    "project_reference",
    "sha256_bytes",
    "sha256_json",
    "summarize_model",
    "validate_reference",
]
