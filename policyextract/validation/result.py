"""Small immutable validation result types and privacy-safe summaries."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

# M9 emits only these two severities. Keeping the set fixed makes the summary
# shape stable without allowing a finding to add arbitrary persisted keys.
SEVERITIES = ("ERROR", "WARNING")
_SEVERITY_ORDER = {severity: index for index, severity in enumerate(SEVERITIES)}
MAX_SUMMARY_IDENTIFIERS = 50

# Product validators may register additional structured codes via
# ``register_validation_code`` / ``register_validation_codes``. Core codes keep
# their canonical priority order, and registered extension codes sort
# deterministically after them by their literal code.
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
_VALID_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

# These codes are owned by the system rather than by a product validator. They
# are intentionally short, static, and safe to show in an operator queue.
NON_EXTRACTABLE_REASON_CODE = "NON_EXTRACTABLE"
VALIDATION_METADATA_UNAVAILABLE_REASON_CODE = "VALIDATION_METADATA_UNAVAILABLE"
VALIDATION_METADATA_MALFORMED_REASON_CODE = "VALIDATION_METADATA_MALFORMED"
SYSTEM_REASON_CODE_ORDER = (
    NON_EXTRACTABLE_REASON_CODE,
    VALIDATION_METADATA_UNAVAILABLE_REASON_CODE,
    VALIDATION_METADATA_MALFORMED_REASON_CODE,
)
SYSTEM_REASON_CODE_SET = frozenset(SYSTEM_REASON_CODE_ORDER)
REVIEW_REASON_CODE_ORDER = SYSTEM_REASON_CODE_ORDER + _CODE_ORDER
REVIEW_REASON_CODE_SET = frozenset(REVIEW_REASON_CODE_ORDER)
# Public name for the M9 registry used by downstream disposition callers.
VALIDATION_REASON_CODE_ORDER = _CODE_ORDER
MAX_REVIEW_REASON_CODES = 12

# Explicitly registered product-module validation codes beyond core _CODE_ORDER.
# Requiring explicit registration prevents untrusted artifacts from echoing
# arbitrary uppercase strings into operator queues while letting product modules
# add structured finding codes cleanly.
_REGISTERED_PRODUCT_CODES: set[str] = set()


def is_valid_validation_code_format(code: Any) -> bool:
    """Return True when ``code`` is a non-empty uppercase snake_case token."""
    return isinstance(code, str) and bool(_VALID_CODE_RE.fullmatch(code))


def register_validation_code(code: str) -> str:
    """Register one structured product validation finding code."""
    if not is_valid_validation_code_format(code):
        raise ValueError("Validation code must be an uppercase snake_case identifier")
    if code in SYSTEM_REASON_CODE_SET:
        raise ValueError("System reason codes cannot be registered as product finding codes")
    if code not in _CODE_ORDER_INDEX:
        _REGISTERED_PRODUCT_CODES.add(code)
    return code


def register_validation_codes(codes: Iterable[str]) -> tuple[str, ...]:
    """Validate and register an iterable of product validation finding codes."""
    materialized = tuple(codes)
    for code in materialized:
        if not is_valid_validation_code_format(code):
            raise ValueError("Validation code must be an uppercase snake_case identifier")
        if code in SYSTEM_REASON_CODE_SET:
            raise ValueError("System reason codes cannot be registered as product finding codes")
    for code in materialized:
        if code not in _CODE_ORDER_INDEX:
            _REGISTERED_PRODUCT_CODES.add(code)
    return materialized


def registered_validation_codes() -> tuple[str, ...]:
    """Return core validation codes followed by registered extension codes."""
    extras = sorted(code for code in _REGISTERED_PRODUCT_CODES if code not in _CODE_ORDER_INDEX)
    return _CODE_ORDER + tuple(extras)


def review_reason_code_order() -> tuple[str, ...]:
    """Return deterministic priority order of all system and validation reason codes."""
    return SYSTEM_REASON_CODE_ORDER + registered_validation_codes()


def is_known_validation_code(code: Any) -> bool:
    """Return True when ``code`` is a core or registered product validation code."""
    return isinstance(code, str) and (
        code in _CODE_ORDER_INDEX or code in _REGISTERED_PRODUCT_CODES
    )


def is_known_review_reason_code(code: Any) -> bool:
    """Return True when ``code`` is a valid system or registered validation reason code."""
    return isinstance(code, str) and (
        code in SYSTEM_REASON_CODE_SET or is_known_validation_code(code)
    )


# Shared core-field and pipeline validation codes always recognized when reading
# persisted review summaries and deriving deterministic dispositions.
SHARED_EXTENDED_VALIDATION_CODES = register_validation_codes(
    (
        "VEHICLE_ASSIGNMENT_REQUIRED",
        "MISSING_CARRIER_NAME",
        "MISSING_EFFECTIVE_DATE",
        "MISSING_EXPIRATION_DATE",
        "MISSING_INSURED_NAME",
        "INVALID_DATE_FORMAT",
        "AMBIGUOUS_DOCUMENT_TYPE",
        "OUTPUT_TRUNCATED",
        "PROVIDER_REFUSED",
        "PROVIDER_FINISH_REASON_UNEXPECTED",
        "VERIFICATION_INCOMPLETE",
        "MALFORMED_EXTRACTION_ROW",
        "CONFLICTING_LIABILITY_LIMITS",
        "CLASSIFIER_DISAGREEMENT",
        "MULTIPLE_POLICIES_DETECTED",
        "UNMAPPED_REJECTION_REASON",
        "EMPTY_COVERAGES",
        "VIN_CHECK_DIGIT_MISMATCH",
        "SYNTHETIC_VIN",
        "INVALID_LIMIT_ORDER",
        "UNGROUNDED_CRITICAL_FIELD",
        "COVERAGE_SIGNAL_OMISSION",
        "PREMIUM_ANOMALY",
        "SCANNED_DOCUMENT_UNGROUNDED",
        "TRUNCATED_PACKET_REVIEW",
        # Persisted findings must be readable before any product validator is imported.
        "MISSING_GL_OCCURRENCE",
        "MISSING_GL_AGGREGATE",
        "CLAIMS_MADE_MISSING_RETRO_DATE",
        "INVALID_GL_SUBLIMIT_ORDER",
        "UNEXPECTED_VEHICLE_SCHEDULE",
        "AMBIGUOUS_GL_TRIGGER",
    )
)

# Higher numbers are more urgent.  This gives callers a single deterministic
# sort key while keeping the public disposition spelling human-readable.
SYSTEM_REVIEW_PRIORITIES = {"PASS": 1, "REVIEW": 2, "BLOCK": 3}


class SystemReviewDisposition(str, Enum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class SystemReviewResult:
    """Deterministic, privacy-safe extraction review authority."""

    disposition: str
    priority: int
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        disposition = (
            self.disposition.value
            if isinstance(self.disposition, SystemReviewDisposition)
            else str(self.disposition).upper()
        )
        if disposition not in SYSTEM_REVIEW_PRIORITIES:
            raise ValueError("Unsupported system review disposition")
        object.__setattr__(self, "disposition", disposition)
        expected_priority = SYSTEM_REVIEW_PRIORITIES[disposition]
        if int(self.priority) != expected_priority:
            raise ValueError("System review priority does not match disposition")
        object.__setattr__(
            self,
            "reason_codes",
            _bounded_reason_codes(self.reason_codes),
        )

    @property
    def system_review_disposition(self) -> str:
        return self.disposition

    @property
    def system_review_priority(self) -> int:
        return self.priority

    @property
    def system_reason_codes(self) -> tuple[str, ...]:
        return self.reason_codes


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
    return tuple(sorted(findings, key=_finding_sort_key))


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
            code: reason_code_counts[code] for code in sorted(reason_code_counts)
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


def _bounded_reason_codes(values: Iterable[Any]) -> tuple[str, ...]:
    """Whitelist, deduplicate, and order codes without echoing unknown input."""
    known_order = review_reason_code_order()
    known_set = set(known_order)
    present = {value for value in values if isinstance(value, str) and value in known_set}
    return tuple(code for code in known_order if code in present)[:MAX_REVIEW_REASON_CODES]


def _metadata_reason_code(code: str) -> SystemReviewResult:
    return SystemReviewResult(
        disposition="REVIEW",
        priority=SYSTEM_REVIEW_PRIORITIES["REVIEW"],
        reason_codes=(code,),
    )


def _non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid_validation_metadata(metadata: Any) -> tuple[bool, int, int, tuple[str, ...]]:
    """Read the bounded M9 shape and reject malformed/unknown metadata.

    The durable extraction artifact contains findings and summary, while an
    older extraction run may expose only the summary copied to quality flags.
    Both are safe inputs.  No finding message, path, entity, or source value is
    ever returned from this function.
    """
    if not isinstance(metadata, Mapping):
        return False, 0, 0, ()
    summary = metadata.get("summary")
    if not isinstance(summary, Mapping):
        return False, 0, 0, ()
    total = summary.get("total_count")
    severity_counts = summary.get("severity_counts")
    reason_counts = summary.get("reason_code_counts")
    if (
        not _non_negative_int(total)
        or not isinstance(severity_counts, Mapping)
        or not isinstance(reason_counts, Mapping)
    ):
        return False, 0, 0, ()
    if set(severity_counts) != set(SEVERITIES) or any(
        not _non_negative_int(severity_counts.get(key)) for key in SEVERITIES
    ):
        return False, 0, 0, ()
    if sum(int(severity_counts[key]) for key in SEVERITIES) != int(total):
        return False, 0, 0, ()

    codes: list[str] = []
    counted_total = 0
    for raw_code, raw_count in reason_counts.items():
        if (
            not isinstance(raw_code, str)
            or not is_known_validation_code(raw_code)
            or not _non_negative_int(raw_count)
        ):
            return False, 0, 0, ()
        counted_total += int(raw_count)
        if raw_count:
            codes.append(raw_code)
    if counted_total != int(total):
        return False, 0, 0, ()

    if "findings" in metadata:
        findings = metadata.get("findings")
        if not isinstance(findings, list) or len(findings) != int(total):
            return False, 0, 0, ()
        observed_severity = {severity: 0 for severity in SEVERITIES}
        observed_codes: dict[str, int] = {}
        for finding in findings:
            if not isinstance(finding, Mapping):
                return False, 0, 0, ()
            severity = finding.get("severity")
            code = finding.get("code")
            if (
                not isinstance(severity, str)
                or severity not in SEVERITIES
                or not isinstance(code, str)
                or not is_known_validation_code(code)
            ):
                return False, 0, 0, ()
            observed_severity[severity] += 1
            observed_codes[code] = observed_codes.get(code, 0) + 1
        if (
            any(observed_severity[key] != int(severity_counts[key]) for key in SEVERITIES)
            or any(
                observed_codes.get(code, 0) != int(count) for code, count in reason_counts.items()
            )
            or any(code not in reason_counts for code in observed_codes)
        ):
            return False, 0, 0, ()

    return (
        True,
        int(severity_counts["ERROR"]),
        int(severity_counts["WARNING"]),
        _bounded_reason_codes(codes),
    )


def derive_system_review_disposition(
    extractable: Any = None,
    validation_metadata: Any = None,
    *,
    validation: Any = None,
    validation_result: Any = None,
) -> SystemReviewResult:
    """Derive review authority from extractability and M9 metadata only.

    ``extractable=False`` always blocks.  Otherwise a valid M9 result with an
    error blocks, warnings require review, and a valid zero-finding result
    passes.  Missing or malformed metadata conservatively requires review.
    Model confidence is deliberately not an argument or an input.
    """
    if validation is not None:
        validation_metadata = validation
    if validation_result is not None:
        validation_metadata = validation_result
    # Also accept the metadata/result as the first positional value for small
    # provider-free callers, while retaining the explicit extractable-first
    # signature used by durable job code.
    if validation_metadata is None and isinstance(extractable, ValidationResult):
        validation_metadata = extractable
        extractable = True
    elif validation_metadata is None and isinstance(extractable, Mapping):
        if "summary" in extractable or "findings" in extractable:
            validation_metadata = extractable
            extractable = True
        elif "validation" in extractable or "extractable" in extractable:
            return derive_system_review_from_payload(extractable)
    if isinstance(validation_metadata, ValidationResult):
        validation_metadata = validation_metadata.as_dict()
    if extractable is False:
        return SystemReviewResult(
            "BLOCK",
            SYSTEM_REVIEW_PRIORITIES["BLOCK"],
            (NON_EXTRACTABLE_REASON_CODE,),
        )
    if extractable is not None and extractable is not True:
        return _metadata_reason_code(VALIDATION_METADATA_MALFORMED_REASON_CODE)
    if validation_metadata is None:
        return _metadata_reason_code(VALIDATION_METADATA_UNAVAILABLE_REASON_CODE)

    valid, errors, warnings, reason_codes = _valid_validation_metadata(validation_metadata)
    if not valid:
        return _metadata_reason_code(VALIDATION_METADATA_MALFORMED_REASON_CODE)
    if errors:
        return SystemReviewResult("BLOCK", SYSTEM_REVIEW_PRIORITIES["BLOCK"], reason_codes)
    if warnings:
        return SystemReviewResult("REVIEW", SYSTEM_REVIEW_PRIORITIES["REVIEW"], reason_codes)
    return SystemReviewResult("PASS", SYSTEM_REVIEW_PRIORITIES["PASS"], ())


def derive_system_review_from_payload(payload: Mapping[str, Any] | None) -> SystemReviewResult:
    """Resolve disposition from an artifact payload without inspecting confidence."""
    if not isinstance(payload, Mapping):
        return _metadata_reason_code(VALIDATION_METADATA_UNAVAILABLE_REASON_CODE)
    return derive_system_review_disposition(payload.get("extractable"), payload.get("validation"))


def system_review_from_summary(summary: Mapping[str, Any] | None) -> SystemReviewResult | None:
    """Read only a complete, previously derived job-summary disposition."""
    if not isinstance(summary, Mapping):
        return None
    disposition = summary.get("system_review_disposition")
    priority = summary.get("system_review_priority")
    raw_codes = summary.get("system_reason_codes")
    if (
        not isinstance(disposition, str)
        or disposition not in SYSTEM_REVIEW_PRIORITIES
        or not isinstance(priority, int)
        or isinstance(priority, bool)
        or priority != SYSTEM_REVIEW_PRIORITIES[disposition]
        or not isinstance(raw_codes, (list, tuple))
    ):
        return None
    if any(not isinstance(code, str) for code in raw_codes):
        return None
    codes = tuple(raw_codes)
    known_order = review_reason_code_order()
    known_set = set(known_order)
    if (
        len(codes) > MAX_REVIEW_REASON_CODES
        or any(code not in known_set for code in codes)
        or len(set(codes)) != len(codes)
    ):
        return None
    if tuple(code for code in known_order if code in set(codes)) != codes:
        return None
    if disposition == "PASS" and codes:
        return None
    if disposition != "PASS" and not codes:
        return None
    return SystemReviewResult(disposition, priority, codes)


# Compatibility helpers for callers that use the shorter milestone vocabulary.
def derive_review_disposition(*args, **kwargs) -> SystemReviewResult:
    """Compatibility wrapper accepting metadata-first or extractable-first calls."""
    if args and isinstance(args[0], (Mapping, ValidationResult)):
        metadata = args[0]
        extractable = kwargs.pop("extractable", True)
        if len(args) > 1:
            extractable = args[1]
        if len(args) > 2:
            raise TypeError("too many positional arguments")
        return derive_system_review_disposition(extractable, metadata, **kwargs)
    return derive_system_review_disposition(*args, **kwargs)


derive_system_review = derive_system_review_disposition
system_review_from_payload = derive_system_review_from_payload
ReviewDispositionResult = SystemReviewResult


__all__ = [
    "MAX_REVIEW_REASON_CODES",
    "MAX_SUMMARY_IDENTIFIERS",
    "NON_EXTRACTABLE_REASON_CODE",
    "REVIEW_REASON_CODE_ORDER",
    "SEVERITIES",
    "SHARED_EXTENDED_VALIDATION_CODES",
    "SYSTEM_REASON_CODE_ORDER",
    "SYSTEM_REVIEW_PRIORITIES",
    "VALIDATION_METADATA_MALFORMED_REASON_CODE",
    "VALIDATION_METADATA_UNAVAILABLE_REASON_CODE",
    "VALIDATION_REASON_CODE_ORDER",
    "ReviewDispositionResult",
    "SystemReviewDisposition",
    "SystemReviewResult",
    "ValidationFinding",
    "ValidationResult",
    "build_validation_metadata",
    "derive_review_disposition",
    "derive_system_review",
    "derive_system_review_disposition",
    "derive_system_review_from_payload",
    "is_known_review_reason_code",
    "is_known_validation_code",
    "is_valid_validation_code_format",
    "ordered_findings",
    "register_validation_code",
    "register_validation_codes",
    "registered_validation_codes",
    "review_reason_code_order",
    "serialize_findings",
    "summarize_findings",
    "system_review_from_payload",
    "system_review_from_summary",
]
