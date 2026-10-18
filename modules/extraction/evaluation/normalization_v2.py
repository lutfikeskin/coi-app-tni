"""Bounded, evaluation-only normalizations for the paired extraction score.

The first objective score treats a collection row as a single identity.  That
is appropriate for most fields, but it is too strict for one carrier layout:
the source can print the same policy-wide coverage once per vehicle while a
model prints the one policy-wide row.  This module handles that representation
only when the source and model vehicle sets prove the expansion unambiguous.

The module is intentionally a pure pre-scoring transform.  It must be applied
to a private copy of a model payload before calling the frozen scorer.  VIN
suffixes and annotations are deliberately left unchanged here: source016 has
an undocumented suffix convention, so VIN association should be handled as a
source uncertainty until that convention is defined.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .objective import normalize_field

_VIN_KEYS = frozenset({"vin", "vehicle_vin", "vehicle_id"})
_CODE_KEYS = frozenset({"coverage_code", "code", "coverage"})


@dataclass(frozen=True)
class V2Normalization:
    """A private, auditable pair prepared for objective scoring."""

    expected: dict[str, Any]
    actual: dict[str, Any] | None
    expansions: tuple[dict[str, Any], ...] = ()

    def metadata(self) -> dict[str, Any]:
        """Return redaction-friendly metadata for a private evaluation report."""
        return {
            "version": 2,
            "coverage_expansions": [dict(item) for item in self.expansions],
        }


def _rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        return [dict(value)]
    if isinstance(value, list):
        return [dict(row) for row in value if isinstance(row, Mapping)]
    return []


def _collection(
    payload: Mapping[str, Any], name: str
) -> tuple[Mapping[str, Any] | None, str | None, list[dict[str, Any]]]:
    value = payload.get(name)
    if isinstance(value, list):
        return payload, name, _rows(value)
    policy = payload.get("policy")
    if isinstance(policy, Mapping) and isinstance(policy.get(name), list):
        return policy, name, _rows(policy[name])
    return None, None, []


def _field_value(row: Mapping[str, Any], keys: frozenset[str]) -> Any:
    for key, value in row.items():
        if str(key).casefold() in keys and value not in (None, ""):
            return value
    return None


def _quality_vin(value: Any) -> str | None:
    """Return a conservative VIN key without rewriting presentation text."""
    if value is None:
        return None
    return normalize_field("vehicle_vin", value)


def _without_vin(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _without_vin(child)
            for key, child in value.items()
            if str(key).casefold() not in _VIN_KEYS
        }
    if isinstance(value, list):
        return [_without_vin(child) for child in value]
    return value


def _fact_signature(row: Mapping[str, Any]) -> str:
    """Canonical non-VIN content used only for strict same-row checks."""
    from .objective import sha256_json

    return sha256_json(_without_vin(dict(row)))


def _coverage_code(row: Mapping[str, Any]) -> Any:
    value = _field_value(row, _CODE_KEYS)
    return normalize_field("coverage_code", value) if value is not None else None


def _row_vin(row: Mapping[str, Any]) -> str | None:
    return _quality_vin(_field_value(row, _VIN_KEYS))


def _vehicle_vins(payload: Mapping[str, Any]) -> tuple[list[Any], set[str]]:
    _, _, rows = _collection(payload, "vehicles")
    values: list[Any] = []
    keys: set[str] = set()
    for row in rows:
        raw = _field_value(row, _VIN_KEYS)
        key = _quality_vin(raw)
        if key is None or key in keys:
            continue
        keys.add(key)
        # Use the model's own vehicle value.  This prevents copying VINs from
        # the source reference into a model payload.
        values.append(raw if raw is not None else key)
    return values, keys


def _set_row_vin(row: dict[str, Any], value: Any) -> None:
    existing = next((key for key in row if str(key).casefold() in _VIN_KEYS), None)
    row[existing or "vehicle_vin"] = value


def expand_unscoped_coverages(
    expected: Mapping[str, Any],
    actual: Mapping[str, Any],
) -> tuple[dict[str, Any], tuple[dict[str, Any], ...]]:
    """Expand only proven full-set policy-wide coverage representations.

    Expansion requires all of the following:

    * source vehicles have a non-empty VIN set;
    * every source row for a coverage code is VIN-scoped and covers exactly
      that source vehicle set;
    * all source rows for that code are identical after removing VIN;
    * the model has exactly one unscoped row for the code and no scoped peer;
    * the model vehicle VIN set exactly equals the source vehicle VIN set.

    The copies take their VIN values from the model vehicles.  A differing
    limit or deductible remains differing on every copy and therefore remains
    wrong in the frozen scorer.
    """
    output = deepcopy(dict(actual))
    _, source_vehicle_vins = _vehicle_vins(expected)
    actual_vehicle_values, actual_vehicle_vins = _vehicle_vins(output)
    if not source_vehicle_vins or source_vehicle_vins != actual_vehicle_vins:
        return output, ()

    expected_parent, _, expected_rows = _collection(expected, "coverages")
    actual_parent, actual_key, actual_rows = _collection(output, "coverages")
    if expected_parent is None or actual_parent is None or actual_key is None:
        return output, ()

    expected_by_code: dict[Any, list[dict[str, Any]]] = {}
    actual_by_code: dict[Any, list[tuple[int, dict[str, Any]]]] = {}
    for row in expected_rows:
        code = _coverage_code(row)
        if code is not None:
            expected_by_code.setdefault(code, []).append(row)
    for index, row in enumerate(actual_rows):
        code = _coverage_code(row)
        if code is not None:
            actual_by_code.setdefault(code, []).append((index, row))

    decisions: list[dict[str, Any]] = []
    replacement: dict[int, list[dict[str, Any]]] = {}
    for code, source_rows in expected_by_code.items():
        # A single source row does not need this representation repair.
        if len(source_rows) < 2:
            continue
        source_scoped_vins = {_row_vin(row) for row in source_rows}
        if None in source_scoped_vins or source_scoped_vins != source_vehicle_vins:
            continue
        if len({_fact_signature(row) for row in source_rows}) != 1:
            continue
        model_rows = actual_by_code.get(code, [])
        if len(model_rows) != 1:
            # This includes any competing scoped row for the same code.
            continue
        model_index, model_row = model_rows[0]
        if _row_vin(model_row) is not None:
            continue
        copies: list[dict[str, Any]] = []
        for raw_vehicle_value in actual_vehicle_values:
            copied = deepcopy(model_row)
            _set_row_vin(copied, raw_vehicle_value)
            copies.append(copied)
        if len(copies) != len(source_rows):
            continue
        replacement[model_index] = copies
        decisions.append(
            {
                "coverage_code": str(code),
                "source_row_count": len(source_rows),
                "expanded_row_count": len(copies),
                "basis": "source_full_vehicle_set_and_identical_non_vin_facts",
            }
        )

    if not replacement:
        return output, ()
    expanded_rows: list[dict[str, Any]] = []
    for index, row in enumerate(actual_rows):
        expanded_rows.extend(replacement.get(index, [row]))
    if actual_parent is output:
        output[actual_key] = expanded_rows
    else:
        # ``actual_parent`` is the copied nested policy mapping.  Locate it in
        # the copied payload rather than mutating the caller's object.
        policy = output.get("policy")
        if isinstance(policy, dict):
            policy[actual_key] = expanded_rows
    return output, tuple(decisions)


def prepare_pair(expected: Mapping[str, Any], actual: Mapping[str, Any] | None) -> V2Normalization:
    """Prepare a source/model pair for the v2 quality score.

    Source facts and model VIN presentation are copied without rewriting.  The
    model copy then gets the bounded coverage expansion.  ``actual`` remains
    ``None`` for provider failures.
    """
    expected_copy = deepcopy(dict(expected))
    if not isinstance(actual, Mapping):
        return V2Normalization(expected=expected_copy, actual=None)
    actual_copy = deepcopy(dict(actual))
    normalized_actual, expansions = expand_unscoped_coverages(expected_copy, actual_copy)
    return V2Normalization(
        expected=expected_copy,
        actual=normalized_actual,
        expansions=expansions,
    )


def normalize(
    reference_or_expected: Mapping[str, Any], actual: Mapping[str, Any] | None
) -> V2Normalization:
    """Convenience entry point for a projected reference and model payload.

    Callers may pass either the projected reference object (with an
    ``expected`` mapping) or the expected mapping itself.  The returned
    ``expected`` is always the copied expected mapping used by the frozen
    scorer; callers retain the reference metadata by replacing only its
    ``expected`` member.
    """
    expected = reference_or_expected.get("expected")
    if isinstance(expected, Mapping):
        return prepare_pair(expected, actual)
    return prepare_pair(reference_or_expected, actual)


__all__ = [
    "V2Normalization",
    "expand_unscoped_coverages",
    "normalize",
    "prepare_pair",
]
