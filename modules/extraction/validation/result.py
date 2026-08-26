"""Small immutable validation result types and privacy-safe summaries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

# M9 emits only these two severities. Keeping the set fixed makes the summary
# shape stable without allowing a finding to add arbitrary persisted keys.
SEVERITIES = ("ERROR", "WARNING")
_SEVERITY_ORDER = {severity: index for index, severity in enumerate(SEVERITIES)}
MAX_SUMMARY_IDENTIFIERS = 50

# Product validators may add a code, but its ordering remains deterministic.
# Unknown codes sort after the known runtime codes by their literal code.
_CODE_ORDER = (
    "MISSING_POLICY_NUMBER",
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
)
_CODE_ORDER_INDEX = {code: index for index, code in enumerate(_CODE_ORDER)}


@dataclass(frozen=True)
class ValidationFinding:
    """One deterministic, source-safe validation finding.

    ``entity_key`` is an index-based label (for example ``vehicle[0]``), not
    an identifier or extracted source value.  Validators are responsible for
    supplying static messages and paths.
    """

    severity: str
    code: str
    field_path: str
    entity_key: str | None
    message: str

    def as_dict(self) -> dict[str, str | None]:
        return {
            "severity": self.severity,
            "code": self.code,
            "field_path": self.field_path,
            "entity_key": self.entity_key,
            "message": self.message,
        }

    # Common serialization spelling for callers that treat findings as DTOs.
    to_dict = as_dict


def _finding_sort_key(finding: ValidationFinding) -> tuple:
    # Product rule order is primary so the serialized result follows the
    # validator's fixed rule matrix (errors first, then duplicate/mismatch
    # warnings), while the remaining fields make same-rule output stable.
    return (
        _CODE_ORDER_INDEX.get(finding.code, len(_CODE_ORDER)),
        finding.code,
        _SEVERITY_ORDER.get(finding.severity, len(SEVERITIES)),
        finding.field_path,
        finding.entity_key or "",
        finding.message,
    )


def ordered_findings(
    findings: Iterable[ValidationFinding],
) -> tuple[ValidationFinding, ...]:
    """Return findings in a stable order independent of input iteration order."""
    return tuple(sorted(tuple(findings), key=_finding_sort_key))


def serialize_findings(
    findings: Iterable[ValidationFinding],
) -> list[dict[str, str | None]]:
    """Serialize findings without including any source values."""
    return [finding.as_dict() for finding in ordered_findings(findings)]


def _bounded_unique(values: Iterable[str], cap: int) -> tuple[list[str], bool]:
    unique: set[str] = set()
    bounded: list[str] = []
    truncated = False
    for value in values:
        if not value or value in unique:
            continue
        unique.add(value)
        if len(bounded) < cap:
            bounded.append(value)
        else:
            truncated = True
    return bounded, truncated


def summarize_findings(
    findings: Iterable[ValidationFinding],
    *,
    max_identifiers: int = MAX_SUMMARY_IDENTIFIERS,
) -> dict:
    """Build the bounded shape safe to persist on ``ExtractionRun``.

    Only aggregate counts and bounded schema paths/entity labels are retained;
    finding messages and source values are intentionally not copied here.
    """
    if max_identifiers < 0:
        raise ValueError("max_identifiers must be non-negative")

    ordered = ordered_findings(findings)
    severity_counts = {severity: 0 for severity in SEVERITIES}
    reason_code_counts: dict[str, int] = {}
    field_paths: list[str] = []
    entity_keys: list[str] = []
    for finding in ordered:
        if finding.severity in severity_counts:
            severity_counts[finding.severity] += 1
        reason_code_counts[finding.code] = reason_code_counts.get(finding.code, 0) + 1
        field_paths.append(finding.field_path)
        if finding.entity_key:
            entity_keys.append(finding.entity_key)

    bounded_paths, paths_truncated = _bounded_unique(field_paths, max_identifiers)
    bounded_entities, entities_truncated = _bounded_unique(entity_keys, max_identifiers)
    return {
        "total_count": len(ordered),
        "severity_counts": severity_counts,
        "reason_code_counts": {
            code: reason_code_counts[code]
            for code in sorted(reason_code_counts)
        },
        "field_paths": bounded_paths,
        "entity_keys": bounded_entities,
        "field_paths_truncated": paths_truncated,
        "entity_keys_truncated": entities_truncated,
    }


@dataclass(frozen=True)
class ValidationResult:
    """Immutable findings plus their deterministic serialized/summary forms."""

    findings: tuple[ValidationFinding, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "findings", ordered_findings(self.findings))

    @property
    def summary(self) -> dict:
        return summarize_findings(self.findings)

    def as_dict(self) -> dict:
        return {
            "findings": serialize_findings(self.findings),
            "summary": self.summary,
        }

    to_dict = as_dict

    def __iter__(self):
        return iter(self.findings)

    def __len__(self) -> int:
        return len(self.findings)


def build_validation_metadata(
    findings: Iterable[ValidationFinding] | ValidationResult,
) -> dict:
    """Return the additive result metadata block used by the pipeline."""
    if isinstance(findings, ValidationResult):
        result = findings
    else:
        result = ValidationResult(tuple(findings))
    return result.as_dict()


__all__ = [
    "MAX_SUMMARY_IDENTIFIERS",
    "SEVERITIES",
    "ValidationFinding",
    "ValidationResult",
    "build_validation_metadata",
    "ordered_findings",
    "serialize_findings",
    "summarize_findings",
]
