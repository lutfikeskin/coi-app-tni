"""Product-neutral validation rules that the product validators compose.

Each rule reads an assembled result and appends ``ValidationFinding`` objects; none
changes the result or reads a provider, document text or persistence. A product
validator passes a ``ProductRules`` that says how the product differs (Milestone 3d
Phase 3, design note step 6). The differences are kept as parameters, not unified:
Personal Auto's from PR #164 (more required fields, date-format findings, the
pre-1981 VIN rule, the family and limit-structure checks only when present, the
narrower coverage identity) stay exactly as they were.

The messages are static. A finding explains a rule without echoing policy values,
document text or provider responses.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from policyextract._util.naic import normalize_naic
from policyextract._util.vehicle import (
    is_synthetic_repeating_vin,
    is_valid_vin_check_digit,
    normalize_vin,
    parse_vehicle_year,
)
from policyextract.ontology.registry import (
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED,
    COVERAGE_REASON_FAMILY_MISMATCH,
    COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS,
    COVERAGE_REASON_MISSING_CODE,
    COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE,
    COVERAGE_REASON_STRUCTURE_MISMATCH,
    COVERAGE_REASON_UNKNOWN_CODE,
    COVERAGE_REGISTRY,
    NON_TRUCKING_CODES,
    coverage_rejection_reason_code,
    is_coverage_allowed_for_policy_type,
)
from policyextract.pipeline.canonical import VEHICLE_REQUIRED_CODES
from policyextract.pipeline.coverage_signal_audit import signal_omission_still_unresolved
from policyextract.providers.base import (
    PROVIDER_FINISH_REASON_UNEXPECTED_CODE,
    VERIFICATION_INCOMPLETE_CODE,
)

from .result import ValidationFinding, ValidationResult

MISSING_POLICY_NUMBER = "Required policy identifier is missing."
MISSING_EFFECTIVE_DATE = "Required policy effective date is missing."
MISSING_EXPIRATION_DATE = "Required policy expiration date is missing."
MISSING_INSURED_NAME = "Required named insured is missing."
MISSING_CARRIER_NAME = "Required carrier name is missing."
INVALID_DATE_RANGE = "Effective date must precede expiration date."
INVALID_DATE_FORMAT = "Policy date must be a valid calendar date."
INVALID_VIN = (
    "Check this VIN against the document. Enter 17 letters and numbers; "
    "VINs cannot contain I, O, or Q."
)
INVALID_NAIC = "NAIC number must be a five-digit code."
INVALID_COVERAGE_CODE = "Coverage code is unknown to the coverage registry."
COVERAGE_FAMILY_MISMATCH = "Coverage family does not match the coverage registry."
LIMIT_STRUCTURE_MISMATCH = "Coverage limit structure does not match the coverage registry."
DISALLOWED_LIMIT_KEY = "Coverage contains a limit field disallowed by the registry."
INVALID_LIMIT = "Coverage limit must be a non-negative integer."
INVALID_DEDUCTIBLE = "Coverage deductible must be a non-negative integer."
REQUIRED_DEDUCTIBLE = "A deductible is required for this coverage."
BROKEN_VEHICLE_REFERENCE = (
    "Coverage vehicle reference does not resolve to a valid extracted vehicle VIN."
)
DUPLICATE_VIN = "Vehicle VIN is duplicated in the extracted schedule."
DUPLICATE_COVERAGE = "Coverage identity is duplicated in the extracted coverages."
PRODUCT_MISMATCH = "User-selected and model-classified policy products disagree."
AMBIGUOUS_DOCUMENT_TYPE = "Document type is ambiguous or non-bound and requires operator review."
MALFORMED_EXTRACTION_ROW = (
    "One or more extracted rows had an invalid structure and were isolated for review."
)
CONFLICTING_LIABILITY_LIMITS = "Conflicting auto liability limit structures (CSL and split BI/PD) were extracted and require review."
CLASSIFIER_DISAGREEMENT = (
    "Classifier or document-type hints disagreed with the selected document classification."
)
MULTIPLE_POLICIES_DETECTED = (
    "Full-policy extraction detected evidence of multiple distinct policies and requires review."
)
UNMAPPED_REJECTION_REASON = (
    "A rejected coverage entry carried an unrecognized rejection reason and requires review."
)
PROVIDER_FINISH_REASON_UNEXPECTED = (
    "The provider finished with an unexpected status; review the extracted fields."
)
VERIFICATION_INCOMPLETE = (
    "Targeted verification did not complete for all eligible fields; review required."
)
EMPTY_COVERAGES = (
    "Declarations extraction produced no coverages; verify coverages against the document."
)
VIN_CHECK_DIGIT_MISMATCH = (
    "Vehicle VIN failed the ISO 3779 check-digit check; verify against the document."
)
SYNTHETIC_VIN = (
    "Vehicle VIN appears to be a synthetic repeating placeholder; verify against the document."
)
INVALID_LIMIT_ORDER = "Coverage limits are inverted (per-person exceeds per-accident or aggregate is below occurrence)."
UNGROUNDED_CRITICAL_FIELD = "A critical extracted policy field could not be matched in the document text; verify against the document."
COVERAGE_SIGNAL_OMISSION = (
    "Document text indicates a coverage or limit that is missing from extracted coverages."
)
PREMIUM_ANOMALY = "Extracted policy premium falls outside expected per-vehicle bounds; verify against the document."
SCANNED_DOCUMENT_UNGROUNDED = "Document lacks usable native text for automatic field grounding; review extracted values against the PDF."
TRUNCATED_PACKET_REVIEW = "PDF exceeded the automatic extraction page budget; omitted pages require review against the full document."

NULLISH_TEXT = frozenset({"", "NULL", "NONE", "N/A", "NA", "NAN", "-"})
_DECLARATIONS_DOCUMENT_TYPES = frozenset({"declarations_page", "renewal_declarations"})
_GROUNDED_CRITICAL_FIELD_PATHS = {
    "policy_number": ("policy.policy_number", "policy[0]"),
    "insured_name": ("policy.insured_name", "policy[0]"),
    "endorsement.parent_policy_number": ("endorsement.parent_policy_number", "endorsement[0]"),
}
_PREMIUM_ANOMALY_FLAGS = frozenset({"POSSIBLE_INSTALLMENT", "UNUSUALLY_HIGH"})
_HNOA_AUTO_LIABILITY_CODES = frozenset({"HIRED_AUTO", "NON_OWNED_AUTO"})
LIMIT_KEYS = frozenset(
    {"per_person", "per_accident", "per_occurrence", "combined_single_limit", "aggregate"}
)
REQUIRED_POLICY_DOCUMENTS = frozenset(
    {
        "declarations_page",
        "renewal_declarations",
        "certificate_of_insurance",
        "memorandum",
        "endorsement",
    }
)
AMBIGUOUS_DOCUMENT_TYPES = frozenset({"unknown", "application", "quote"})
_MALFORMED_ROW_SECTIONS = frozenset({"vehicles", "coverages", "drivers", "coi_summary.policies"})
COI_DOCUMENT_TYPES = frozenset({"certificate_of_insurance", "memorandum"})
DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d")
# Model years before 1981 predate the 17-character VIN standard (49 CFR 565),
# so their printed identifiers are irregular and cannot be corrected.
FIRST_STANDARD_VIN_MODEL_YEAR = 1981

# How a stored rejection reason becomes a finding: (finding code, message, whether
# the path names the coverage_code field). NOT_ALLOWED_FOR_POLICY_TYPE is resolved
# in rejected_coverage_findings, because it depends on the rejected code.
_REJECTION_FINDINGS: dict[str, tuple[str, str, bool]] = {
    COVERAGE_REASON_MISSING_CODE: ("INVALID_COVERAGE_CODE", INVALID_COVERAGE_CODE, True),
    COVERAGE_REASON_UNKNOWN_CODE: ("INVALID_COVERAGE_CODE", INVALID_COVERAGE_CODE, True),
    COVERAGE_REASON_FAMILY_MISMATCH: (
        "COVERAGE_FAMILY_MISMATCH",
        COVERAGE_FAMILY_MISMATCH,
        False,
    ),
    COVERAGE_REASON_STRUCTURE_MISMATCH: (
        "LIMIT_STRUCTURE_MISMATCH",
        LIMIT_STRUCTURE_MISMATCH,
        False,
    ),
    COVERAGE_REASON_FORBIDDEN_LIMIT_KEYS: ("DISALLOWED_LIMIT_KEY", DISALLOWED_LIMIT_KEY, False),
    COVERAGE_REASON_DEDUCTIBLE_REQUIRED: ("INVALID_DEDUCTIBLE", REQUIRED_DEDUCTIBLE, False),
}


# --- small readers ---------------------------------------------------------------------


def is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().upper() not in NULLISH_TEXT
    return True


def as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def finding(
    code: str,
    field_path: str,
    entity_key: str,
    message: str,
    *,
    severity: str = "ERROR",
) -> ValidationFinding:
    return ValidationFinding(
        severity=severity,
        code=code,
        field_path=field_path,
        entity_key=entity_key,
        message=message,
    )


def coi_fallback_insured_name(result: Mapping[str, Any]) -> Any:
    """The insured name of a COI: the policy's, else the summary's insured."""
    policy = as_dict(result.get("policy"))
    if is_present(policy.get("insured_name")):
        return policy.get("insured_name")
    coi_insured = as_dict(as_dict(result.get("coi_summary")).get("insured"))
    return coi_insured.get("name")


# --- what a product says --------------------------------------------------------------


@dataclass(frozen=True)
class RequiredField:
    """A policy-section field that must be present, and the finding if it is not."""

    key: str
    code: str
    message: str
    severity: str = "ERROR"
    # Where a certificate's section without the field takes it from instead.
    coi_fallback: Callable[[Mapping[str, Any]], Any] | None = None


@dataclass(frozen=True)
class ProductRules:
    """How one product's validator applies the shared rules."""

    # The policy type the coverage gate checks codes against.
    policy_type: str
    # The DISALLOWED_COVERAGE_CODE message, which names the product.
    disallowed_coverage_message: str
    # Required fields of each policy section, and of an endorsement section.
    policy_required_fields: tuple[RequiredField, ...]
    endorsement_required_fields: tuple[RequiredField, ...]
    # Date formats a policy date may have (then ISO 8601).
    date_formats: tuple[str, ...] = DATE_FORMATS
    # Without a classified document type, read policy.document_type, then treat a
    # result with a policy mapping as a declarations page.
    policy_document_type_fallback: bool = False
    # Report a present date that does not parse.
    check_date_formats: bool = False
    # Finding code and severity for an unparseable date when check_date_formats is True.
    date_format_code: str = "INVALID_DATE_RANGE"
    date_format_severity: str = "ERROR"
    # A pre-1981 vehicle's non-standard VIN is a WARNING and stays referenceable.
    pre_standard_vins: bool = False
    # Compare a coverage's family and limit structure with the registry only when
    # the row has one; the structure then against the registry's primary structure
    # only, not its allowed alternatives.
    coverage_shape_checks_when_present: bool = False
    # Fields after (code, vehicle VIN) that make a coverage's identity.
    coverage_identity_fields: tuple[str, ...] = ()


# --- document and policy sections -----------------------------------------------------


def classification(result: Mapping[str, Any], context: Any) -> dict:
    value = result.get("classification")
    if isinstance(value, dict):
        return value
    context_value = getattr(context, "classification", None)
    return context_value if isinstance(context_value, dict) else {}


def document_type(result: Mapping[str, Any], context: Any, rules: ProductRules) -> str:
    value = classification(result, context).get("document_type")
    if is_present(value):
        return str(value)
    if rules.policy_document_type_fallback:
        policy = as_dict(result.get("policy"))
        if is_present(policy.get("document_type")):
            return str(policy.get("document_type"))
    source = result.get("policy_data_source")
    if source == "endorsement_summary":
        return "endorsement"
    if source == "coi_summary":
        return "certificate_of_insurance"
    if rules.policy_document_type_fallback and isinstance(result.get("policy"), Mapping):
        return "declarations_page"
    return "unknown"


def is_coi(result: Mapping[str, Any], document_type_value: str) -> bool:
    return (
        document_type_value in COI_DOCUMENT_TYPES
        or result.get("policy_data_source") == "coi_summary"
    )


def policy_views(
    result: Mapping[str, Any], document_type_value: str
) -> list[tuple[str, str, dict]]:
    """Return policy-like sections as (field path, entity key, mapping)."""
    if is_coi(result, document_type_value):
        summary = as_dict(result.get("coi_summary"))
        rows = summary.get("policies")
        if isinstance(rows, list) and rows:
            return [
                (
                    f"coi_summary.policies[{index}]",
                    f"policy[{index}]",
                    row if isinstance(row, dict) else {},
                )
                for index, row in enumerate(rows)
            ]
        # A normalized COI with no policy rows still has one policy-shaped
        # section.  The finding remains index-based and contains no value.
        return [("policy", "policy[0]", as_dict(result.get("policy")))]

    if (
        document_type_value == "endorsement"
        or result.get("policy_data_source") == "endorsement_summary"
    ):
        return [("endorsement", "endorsement[0]", as_dict(result.get("endorsement")))]

    return [("policy", "policy[0]", as_dict(result.get("policy")))]


def parse_supported_date(value: Any, formats: Iterable[str] = DATE_FORMATS) -> date | None:
    """Match the date formats already supported by the extraction workflow."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.upper() in NULLISH_TEXT:
        return None
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


# --- the rules ------------------------------------------------------------------------


def _is_endorsement(result: Mapping[str, Any], document: str) -> bool:
    return document == "endorsement" or result.get("policy_data_source") == "endorsement_summary"


def validate_required_fields(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    document = document_type(result, context, rules)
    fields = (
        rules.endorsement_required_fields
        if _is_endorsement(result, document)
        else rules.policy_required_fields
    )
    coi = is_coi(result, document)
    for section_path, entity_key, section in policy_views(result, document):
        for field in fields:
            value = section.get(field.key)
            if not is_present(value) and field.coi_fallback is not None and coi:
                value = field.coi_fallback(result)
            if not is_present(value):
                findings.append(
                    finding(
                        field.code,
                        f"{section_path}.{field.key}",
                        entity_key,
                        field.message,
                        severity=field.severity,
                    )
                )


def _observed_document_types(result: Mapping[str, Any], context: Any) -> set[str]:
    """Collect document-type evidence preserved from routing, text hints, or model output."""
    observed: set[str] = set()
    cls = classification(result, context)
    for key in ("model_document_type", "routing_document_type"):
        value = cls.get(key)
        if isinstance(value, str) and value.strip():
            observed.add(value.strip().lower())
    for signal in as_list(cls.get("signals")):
        if not isinstance(signal, str):
            continue
        if signal.startswith("document_type_disagreement:"):
            suffix = signal.split(":", 1)[1].strip().lower()
            if suffix:
                observed.add(suffix)
        elif signal.startswith("text_hint:"):
            suffix = signal.split(":", 1)[1].strip().lower()
            if suffix in AMBIGUOUS_DOCUMENT_TYPES:
                observed.add(suffix)
    audit = as_dict(result.get("extraction_audit"))
    for entry in as_list(audit.get("classifier_disagreements")):
        if isinstance(entry, Mapping) and entry.get("field") == "document_type":
            value = entry.get("observed")
            if isinstance(value, str) and value.strip():
                observed.add(value.strip().lower())
    return observed


def validate_document_type(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    """Flag ambiguous or non-bound document types so they cannot silently pass."""
    document = document_type(result, context, rules).strip().lower()
    if document in AMBIGUOUS_DOCUMENT_TYPES or bool(
        _observed_document_types(result, context) & AMBIGUOUS_DOCUMENT_TYPES
    ):
        findings.append(
            finding(
                "AMBIGUOUS_DOCUMENT_TYPE",
                "classification.document_type",
                "classification[0]",
                AMBIGUOUS_DOCUMENT_TYPE,
                severity="WARNING",
            )
        )


def _invalid_date_format(
    section: Mapping[str, Any],
    key: str,
    section_path: str,
    entity_key: str,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> date | None:
    raw = section.get(key)
    parsed = parse_supported_date(raw, rules.date_formats)
    if rules.check_date_formats and is_present(raw) and parsed is None:
        findings.append(
            finding(
                rules.date_format_code,
                f"{section_path}.{key}",
                entity_key,
                INVALID_DATE_FORMAT,
                severity=rules.date_format_severity,
            )
        )
    return parsed


def validate_date_ranges(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    document = document_type(result, context, rules)
    if _is_endorsement(result, document):
        if rules.check_date_formats:
            for section_path, entity_key, section in policy_views(result, document):
                _invalid_date_format(
                    section, "effective_date", section_path, entity_key, rules, findings
                )
        return
    for section_path, entity_key, section in policy_views(result, document):
        effective = _invalid_date_format(
            section, "effective_date", section_path, entity_key, rules, findings
        )
        expiration = _invalid_date_format(
            section, "expiration_date", section_path, entity_key, rules, findings
        )
        if effective is not None and expiration is not None and effective >= expiration:
            findings.append(
                finding(
                    "INVALID_DATE_RANGE",
                    f"{section_path}.effective_date",
                    entity_key,
                    INVALID_DATE_RANGE,
                )
            )


def legacy_vin_key(value: Any) -> str:
    return str(value).strip().upper()


def is_pre_standard_vin_vehicle(row: Mapping[str, Any]) -> bool:
    year = parse_vehicle_year(row.get("year"))
    return year is not None and year < FIRST_STANDARD_VIN_MODEL_YEAR


def validate_vehicles(
    result: Mapping[str, Any], rules: ProductRules, findings: list[ValidationFinding]
) -> set[str]:
    """Flag invalid VINs and return the identifiers coverages may reference.

    With ``pre_standard_vins``, a pre-1981 vehicle's non-standard VIN is a WARNING
    (REVIEW), not an ERROR, and stays referenceable by its coverages; every other
    invalid VIN is an ERROR.
    """
    valid_vins: set[str] = set()
    for index, vehicle in enumerate(as_list(result.get("vehicles"))):
        row = vehicle if isinstance(vehicle, dict) else {}
        raw_vin = row.get("vin")
        normalized = normalize_vin(raw_vin) if is_present(raw_vin) else None
        if is_present(raw_vin) and normalized is None:
            pre_standard = rules.pre_standard_vins and is_pre_standard_vin_vehicle(row)
            findings.append(
                finding(
                    "INVALID_VIN",
                    f"vehicles[{index}].vin",
                    f"vehicle[{index}]",
                    INVALID_VIN,
                    severity="WARNING" if pre_standard else "ERROR",
                )
            )
            if pre_standard:
                valid_vins.add(legacy_vin_key(raw_vin))
        if normalized is not None:
            valid_vins.add(normalized)
            if is_synthetic_repeating_vin(normalized):
                findings.append(
                    finding(
                        "SYNTHETIC_VIN",
                        f"vehicles[{index}].vin",
                        f"vehicle[{index}]",
                        SYNTHETIC_VIN,
                        severity="WARNING",
                    )
                )
            if not is_pre_standard_vin_vehicle(row) and not is_valid_vin_check_digit(normalized):
                findings.append(
                    finding(
                        "VIN_CHECK_DIGIT_MISMATCH",
                        f"vehicles[{index}].vin",
                        f"vehicle[{index}]",
                        VIN_CHECK_DIGIT_MISMATCH,
                        severity="WARNING",
                    )
                )
    return valid_vins


def validate_naic(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    document = document_type(result, context, rules)
    if document == "endorsement":
        return
    for section_path, entity_key, section in policy_views(result, document):
        value = section.get("naic_number")
        if is_present(value) and normalize_naic(value) is None:
            findings.append(
                finding(
                    "INVALID_NAIC",
                    f"{section_path}.naic_number",
                    entity_key,
                    INVALID_NAIC,
                )
            )


def validate_limit_value(
    value: Any,
    field_path: str,
    entity_key: str,
    findings: list[ValidationFinding],
    *,
    deductible: bool = False,
) -> None:
    if not is_present(value):
        return
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        findings.append(
            finding(
                "INVALID_DEDUCTIBLE" if deductible else "INVALID_LIMIT",
                field_path,
                entity_key,
                INVALID_DEDUCTIBLE if deductible else INVALID_LIMIT,
            )
        )


def rejected_coverage_findings(
    index: int, entry: Any, rules: ProductRules, findings: list[ValidationFinding]
) -> None:
    """The finding for one ``extraction_audit.rejected_coverages`` entry, if any.

    The entry stores only the reason text; the ontology reads its reason code.
    """
    row = entry if isinstance(entry, dict) else {}
    if row.get("resolved_by_verification") is True:
        return
    reason_code = coverage_rejection_reason_code(row.get("reason"))
    field_path = f"extraction_audit.rejected_coverages[{index}]"
    entity_key = f"rejected_coverage[{index}]"
    if reason_code == COVERAGE_REASON_NOT_ALLOWED_FOR_POLICY_TYPE:
        code = row.get("coverage_code")
        if not isinstance(code, str) or code not in COVERAGE_REGISTRY:
            findings.append(
                finding(
                    "INVALID_COVERAGE_CODE",
                    f"{field_path}.coverage_code",
                    entity_key,
                    INVALID_COVERAGE_CODE,
                )
            )
        else:
            findings.append(
                finding(
                    "DISALLOWED_COVERAGE_CODE",
                    f"{field_path}.coverage_code",
                    entity_key,
                    rules.disallowed_coverage_message,
                )
            )
        return
    if reason_code not in _REJECTION_FINDINGS:
        findings.append(
            finding(
                "UNMAPPED_REJECTION_REASON",
                field_path,
                entity_key,
                UNMAPPED_REJECTION_REASON,
                severity="WARNING",
            )
        )
        return
    code, message, names_code_field = _REJECTION_FINDINGS[reason_code]
    findings.append(
        finding(
            code,
            f"{field_path}.coverage_code" if names_code_field else field_path,
            entity_key,
            message,
        )
    )


def _unknown_coverage_findings(
    row: Mapping[str, Any], base_path: str, entity_key: str, findings: list[ValidationFinding]
) -> None:
    findings.append(
        finding(
            "INVALID_COVERAGE_CODE",
            f"{base_path}.coverage_code",
            entity_key,
            INVALID_COVERAGE_CODE,
        )
    )
    # Numeric violations remain observable even when the code itself
    # is unknown; neither finding requires copying the source value.
    limits = row.get("limits")
    if isinstance(limits, dict):
        for key in sorted(limits, key=str):
            if key in LIMIT_KEYS:
                validate_limit_value(
                    limits.get(key),
                    f"{base_path}.limits.{key}",
                    entity_key,
                    findings,
                )
    elif limits is not None:
        findings.append(
            finding(
                "INVALID_LIMIT",
                f"{base_path}.limits",
                entity_key,
                INVALID_LIMIT,
            )
        )
    validate_limit_value(
        row.get("deductible"),
        f"{base_path}.deductible",
        entity_key,
        findings,
        deductible=True,
    )


def _shape_mismatches(
    row: Mapping[str, Any], registry: Mapping[str, Any], rules: ProductRules
) -> tuple[bool, bool]:
    """(family mismatch, limit structure mismatch) of a known coverage row."""
    if rules.coverage_shape_checks_when_present:
        family = is_present(row.get("family")) and row.get("family") != registry.get("family")
        structure = is_present(row.get("limit_structure")) and row.get(
            "limit_structure"
        ) != registry.get("limit_structure")
        return family, structure
    allowed_structures = set(
        registry.get("allowed_limit_structures") or [registry.get("limit_structure")]
    )
    return (
        row.get("family") != registry.get("family"),
        row.get("limit_structure") not in allowed_structures,
    )


def _non_negative_int_limit(limits: Mapping[str, Any], key: str) -> int | None:
    value = limits.get(key)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def validate_coverages(
    result: Mapping[str, Any], rules: ProductRules, findings: list[ValidationFinding]
) -> None:
    audit = as_dict(result.get("extraction_audit"))
    for index, entry in enumerate(as_list(audit.get("rejected_coverages"))):
        rejected_coverage_findings(index, entry, rules, findings)

    gl_occurrence_values: list[int] = []
    gl_aggregate_rows: list[tuple[int, int]] = []
    for index, coverage in enumerate(as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        base_path = f"coverages[{index}]"
        entity_key = f"coverage[{index}]"
        code = row.get("coverage_code")
        registry = COVERAGE_REGISTRY.get(code) if isinstance(code, str) else None
        if registry is None:
            _unknown_coverage_findings(row, base_path, entity_key, findings)
            continue

        if not is_coverage_allowed_for_policy_type(code, rules.policy_type):
            findings.append(
                finding(
                    "DISALLOWED_COVERAGE_CODE",
                    f"{base_path}.coverage_code",
                    entity_key,
                    rules.disallowed_coverage_message,
                )
            )
        family_mismatch, structure_mismatch = _shape_mismatches(row, registry, rules)
        if family_mismatch:
            findings.append(
                finding(
                    "COVERAGE_FAMILY_MISMATCH",
                    f"{base_path}.family",
                    entity_key,
                    COVERAGE_FAMILY_MISMATCH,
                )
            )
        if structure_mismatch:
            findings.append(
                finding(
                    "LIMIT_STRUCTURE_MISMATCH",
                    f"{base_path}.limit_structure",
                    entity_key,
                    LIMIT_STRUCTURE_MISMATCH,
                )
            )

        limits = row.get("limits")
        if limits is not None and not isinstance(limits, dict):
            findings.append(
                finding(
                    "INVALID_LIMIT",
                    f"{base_path}.limits",
                    entity_key,
                    INVALID_LIMIT,
                )
            )
            limits = {}
        limits = limits or {}
        allowed_limits = set(registry.get("allowed_limits") or ())
        for key in sorted(limits, key=str):
            value = limits.get(key)
            if not is_present(value):
                continue
            if key not in LIMIT_KEYS or key not in allowed_limits:
                # Unknown source keys are represented only by the stable
                # object path, never by copying the key into persisted output.
                path = f"{base_path}.limits.{key}" if key in LIMIT_KEYS else f"{base_path}.limits"
                findings.append(
                    finding(
                        "DISALLOWED_LIMIT_KEY",
                        path,
                        entity_key,
                        DISALLOWED_LIMIT_KEY,
                    )
                )
            if key in LIMIT_KEYS:
                validate_limit_value(
                    value,
                    f"{base_path}.limits.{key}",
                    entity_key,
                    findings,
                )

        per_person = _non_negative_int_limit(limits, "per_person")
        per_accident = _non_negative_int_limit(limits, "per_accident")
        per_occurrence = _non_negative_int_limit(limits, "per_occurrence")
        aggregate = _non_negative_int_limit(limits, "aggregate")
        if per_person is not None and per_accident is not None and per_person > per_accident:
            findings.append(
                finding(
                    "INVALID_LIMIT_ORDER",
                    f"{base_path}.limits",
                    entity_key,
                    INVALID_LIMIT_ORDER,
                    severity="WARNING",
                )
            )
        if per_occurrence is not None and aggregate is not None and aggregate < per_occurrence:
            findings.append(
                finding(
                    "INVALID_LIMIT_ORDER",
                    f"{base_path}.limits",
                    entity_key,
                    INVALID_LIMIT_ORDER,
                    severity="WARNING",
                )
            )
        if code == "GL_OCCURRENCE" and per_occurrence is not None:
            gl_occurrence_values.append(per_occurrence)
        elif code == "GL_AGGREGATE" and aggregate is not None:
            gl_aggregate_rows.append((index, aggregate))

        deductible = row.get("deductible")
        if registry.get("limit_structure") == "deductible_only" and not is_present(deductible):
            findings.append(
                finding(
                    "INVALID_DEDUCTIBLE",
                    f"{base_path}.deductible",
                    entity_key,
                    REQUIRED_DEDUCTIBLE,
                )
            )
        validate_limit_value(
            deductible,
            f"{base_path}.deductible",
            entity_key,
            findings,
            deductible=True,
        )

    if gl_occurrence_values and gl_aggregate_rows:
        max_gl_occurrence = max(gl_occurrence_values)
        for agg_index, agg_value in gl_aggregate_rows:
            if agg_value < max_gl_occurrence:
                findings.append(
                    finding(
                        "INVALID_LIMIT_ORDER",
                        f"coverages[{agg_index}].limits.aggregate",
                        f"coverage[{agg_index}]",
                        INVALID_LIMIT_ORDER,
                        severity="WARNING",
                    )
                )


def validate_vehicle_references(
    result: Mapping[str, Any],
    valid_vins: set[str],
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    # With one vehicle there is nothing to choose; a bad VIN has its own finding.
    one_vehicle = len(as_list(result.get("vehicles"))) == 1
    for index, coverage in enumerate(as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        raw_vin = row.get("vehicle_vin")
        if not is_present(raw_vin):
            code = row.get("coverage_code")
            if not one_vehicle and isinstance(code, str) and code in VEHICLE_REQUIRED_CODES:
                findings.append(
                    finding(
                        "VEHICLE_ASSIGNMENT_REQUIRED",
                        f"coverages[{index}].vehicle_vin",
                        f"coverage[{index}]",
                        "Choose the vehicle covered by this row. Check the document before assigning it.",
                        severity="WARNING",
                    )
                )
            continue
        reference = normalize_vin(raw_vin)
        if rules.pre_standard_vins:
            reference = reference or legacy_vin_key(raw_vin)
        if reference is None or reference not in valid_vins:
            findings.append(
                finding(
                    "BROKEN_VEHICLE_REFERENCE",
                    f"coverages[{index}].vehicle_vin",
                    f"coverage[{index}]",
                    BROKEN_VEHICLE_REFERENCE,
                )
            )


def validate_duplicate_vins(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    seen: dict[str, int] = {}
    for index, vehicle in enumerate(as_list(result.get("vehicles"))):
        row = vehicle if isinstance(vehicle, dict) else {}
        normalized = normalize_vin(row.get("vin")) if is_present(row.get("vin")) else None
        if normalized is None:
            continue
        if normalized in seen:
            findings.append(
                finding(
                    "DUPLICATE_VIN",
                    f"vehicles[{index}].vin",
                    f"vehicle[{index}]",
                    DUPLICATE_VIN,
                    severity="WARNING",
                )
            )
        else:
            seen[normalized] = index


def identity_component(value: Any, *, vin: bool = False) -> str:
    if not is_present(value):
        return ""
    if vin:
        normalized = normalize_vin(value)
        if normalized is not None:
            return normalized
    return str(value).strip()


def validate_duplicate_coverages(
    result: Mapping[str, Any], rules: ProductRules, findings: list[ValidationFinding]
) -> None:
    seen: dict[tuple[str, ...], int] = {}
    for index, coverage in enumerate(as_list(result.get("coverages"))):
        row = coverage if isinstance(coverage, dict) else {}
        code = identity_component(row.get("coverage_code"))
        if not code:
            continue
        identity = (
            code,
            identity_component(row.get("vehicle_vin"), vin=True),
            *(identity_component(row.get(field)) for field in rules.coverage_identity_fields),
        )
        if identity in seen:
            findings.append(
                finding(
                    "DUPLICATE_COVERAGE_IDENTITY",
                    f"coverages[{index}]",
                    f"coverage[{index}]",
                    DUPLICATE_COVERAGE,
                    severity="WARNING",
                )
            )
        else:
            seen[identity] = index


def validate_product_disagreement(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    audit = as_dict(result.get("extraction_audit"))
    warnings = audit.get("classification_warnings")
    context_warnings = getattr(context, "classification_warnings", None)
    has_warning = any(is_present(item) for item in as_list(warnings)) or any(
        is_present(item) for item in as_list(context_warnings)
    )
    selected = audit.get("user_selected_policy_type") or getattr(
        context, "user_selected_policy_type", None
    )
    result_classification = classification(result, context)
    model_policy = result_classification.get("model_policy_type") or result_classification.get(
        "detected_policy_type"
    )
    context_classification = getattr(context, "classification", None)
    context_policy = (
        context_classification.get("policy_type")
        if isinstance(context_classification, dict)
        else None
    )
    observed_policies = (
        model_policy,
        context_policy,
        result_classification.get("policy_type"),
    )
    if is_present(selected) and any(
        is_present(candidate) and str(selected) != str(candidate) for candidate in observed_policies
    ):
        has_warning = True
    if has_warning:
        findings.append(
            finding(
                "PRODUCT_MISMATCH",
                "classification.policy_type",
                "classification[0]",
                PRODUCT_MISMATCH,
                severity="WARNING",
            )
        )


def validate_classifier_disagreement(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    """Flag persisted classifier or text-hint disagreement with selected document classification."""
    audit = as_dict(result.get("extraction_audit"))
    cls = classification(result, context)
    current_doc = cls.get("document_type")
    has_disagreement = any(
        isinstance(entry, Mapping) for entry in as_list(audit.get("classifier_disagreements"))
    )
    if not has_disagreement:
        for signal in as_list(cls.get("signals")):
            if isinstance(signal, str) and signal.startswith("document_type_disagreement:"):
                if signal.split(":", 1)[1].strip():
                    has_disagreement = True
                    break
            elif isinstance(signal, str) and signal.startswith("text_hint:"):
                hint = signal.split(":", 1)[1].strip().lower()
                if (
                    hint in AMBIGUOUS_DOCUMENT_TYPES
                    and str(current_doc or "").strip().lower() != hint
                ):
                    has_disagreement = True
                    break
    if not has_disagreement:
        for key in ("model_document_type", "routing_document_type"):
            observed = cls.get(key)
            if (
                is_present(observed)
                and str(observed).strip().lower() != str(current_doc or "").strip().lower()
            ):
                has_disagreement = True
                break
    if has_disagreement:
        findings.append(
            finding(
                "CLASSIFIER_DISAGREEMENT",
                "classification.document_type",
                "classification[0]",
                CLASSIFIER_DISAGREEMENT,
                severity="WARNING",
            )
        )


def validate_liability_conflicts(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    """Flag contradictory primary auto liability limits (CSL alongside split BI/PD)."""
    audit = as_dict(result.get("extraction_audit"))
    has_audit_conflict = any(
        isinstance(entry, Mapping) for entry in as_list(audit.get("liability_conflicts"))
    )
    has_primary_csl = False
    has_primary_split_or_pd = False
    for coverage in as_list(result.get("coverages")):
        if not isinstance(coverage, Mapping):
            continue
        code = coverage.get("coverage_code")
        if code in _HNOA_AUTO_LIABILITY_CODES or code in NON_TRUCKING_CODES:
            continue
        if code == "AUTO_LIAB_CSL" or (
            coverage.get("family") == "auto_liability"
            and not code
            and coverage.get("limit_structure") == "csl"
        ):
            has_primary_csl = True
        elif code in {"AUTO_LIAB_BI", "AUTO_LIAB_PD"} or (
            coverage.get("family") == "auto_liability"
            and coverage.get("limit_structure") == "split"
        ):
            has_primary_split_or_pd = True
    if has_audit_conflict or (has_primary_csl and has_primary_split_or_pd):
        findings.append(
            finding(
                "CONFLICTING_LIABILITY_LIMITS",
                "extraction_audit.liability_conflicts",
                "policy[0]",
                CONFLICTING_LIABILITY_LIMITS,
                severity="WARNING",
            )
        )


def validate_empty_coverages(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    """Flag full-policy declarations extractions that returned no coverages."""
    document = document_type(result, context, rules)
    if (
        document not in _DECLARATIONS_DOCUMENT_TYPES
        or is_coi(result, document)
        or _is_endorsement(result, document)
    ):
        return
    if not as_list(result.get("coverages")):
        findings.append(
            finding(
                "EMPTY_COVERAGES",
                "coverages",
                "policy[0]",
                EMPTY_COVERAGES,
                severity="WARNING",
            )
        )


def validate_ungrounded_critical_fields(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    """Flag high-precision critical fields not found in available native PDF text."""
    grounding = as_dict(as_dict(result.get("extraction_audit")).get("field_grounding"))
    if grounding.get("text_available") is not True:
        return
    for entry in as_list(grounding.get("fields")):
        if not isinstance(entry, Mapping) or entry.get("status") != "not_found":
            continue
        field = entry.get("field")
        if field in _GROUNDED_CRITICAL_FIELD_PATHS:
            field_path, entity_key = _GROUNDED_CRITICAL_FIELD_PATHS[field]
            findings.append(
                finding(
                    "UNGROUNDED_CRITICAL_FIELD",
                    field_path,
                    entity_key,
                    UNGROUNDED_CRITICAL_FIELD,
                    severity="WARNING",
                )
            )


def validate_coverage_signal_omissions(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    """Flag coverage or limit signals present in native text but omitted from coverages."""
    audit = as_dict(result.get("extraction_audit"))
    grounding = as_dict(audit.get("field_grounding"))
    if grounding.get("text_available") is False:
        return
    coverages = [row for row in as_list(result.get("coverages")) if isinstance(row, dict)]
    for index, entry in enumerate(as_list(audit.get("coverage_signal_audit"))):
        if (
            isinstance(entry, Mapping)
            and entry.get("reason")
            in {
                "missing_coverage",
                "missing_limit",
            }
            and signal_omission_still_unresolved(dict(entry), coverages)
        ):
            findings.append(
                finding(
                    "COVERAGE_SIGNAL_OMISSION",
                    f"extraction_audit.coverage_signal_audit[{index}]",
                    f"coverage_signal[{index}]",
                    COVERAGE_SIGNAL_OMISSION,
                    severity="WARNING",
                )
            )


def validate_premium_anomaly(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    """Flag deterministic fleet-normalized premium anomalies for review."""
    premium_audit = as_dict(as_dict(result.get("audits")).get("premium"))
    if premium_audit.get("flag") in _PREMIUM_ANOMALY_FLAGS:
        findings.append(
            finding(
                "PREMIUM_ANOMALY",
                "policy.premium",
                "policy[0]",
                PREMIUM_ANOMALY,
                severity="WARNING",
            )
        )


def validate_scanned_document_ungrounded(
    result: Mapping[str, Any], findings: list[ValidationFinding]
) -> None:
    """Flag documents lacking native text so scanned PDFs cannot silently PASS."""
    audit = as_dict(result.get("extraction_audit"))
    grounding = as_dict(audit.get("field_grounding"))
    quality_flags = as_list(audit.get("quality_flags"))
    if grounding.get("text_available") is False or "grounding_uncheckable_no_text" in quality_flags:
        findings.append(
            finding(
                "SCANNED_DOCUMENT_UNGROUNDED",
                "extraction_audit.field_grounding",
                "document[0]",
                SCANNED_DOCUMENT_UNGROUNDED,
                severity="WARNING",
            )
        )


def validate_truncated_packet(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    """Flag packets where pages were omitted by model-budget slicing so they cannot silently PASS."""
    audit = as_dict(result.get("extraction_audit"))
    quality_flags = as_list(audit.get("quality_flags"))
    triage = as_dict(audit.get("packet_triage"))
    omitted = triage.get("omitted_page_count")
    has_omitted = isinstance(omitted, int) and not isinstance(omitted, bool) and omitted > 0
    if has_omitted or "packet_pages_omitted" in quality_flags:
        findings.append(
            finding(
                "TRUNCATED_PACKET_REVIEW",
                "extraction_audit.packet_triage",
                "document[0]",
                TRUNCATED_PACKET_REVIEW,
                severity="WARNING",
            )
        )


def validate_multiple_policies(
    result: Mapping[str, Any],
    context: Any,
    rules: ProductRules,
    findings: list[ValidationFinding],
) -> None:
    """Flag evidence of multiple distinct policies in a full-policy or COI extraction."""
    document = document_type(result, context, rules)
    if _is_endorsement(result, document):
        return
    if is_coi(result, document):
        coi_policies = as_list(as_dict(result.get("coi_summary")).get("policies"))
        if len(coi_policies) > 1:
            findings.append(
                finding(
                    "MULTIPLE_POLICIES_DETECTED",
                    "coi_summary.policies",
                    "coi_summary[0]",
                    MULTIPLE_POLICIES_DETECTED,
                    severity="WARNING",
                )
            )
        return
    audit = as_dict(result.get("extraction_audit"))
    detected = audit.get("multiple_policies_detected")
    quality_flags = as_list(audit.get("quality_flags"))
    if bool(detected) or "multiple_policies" in quality_flags:
        findings.append(
            finding(
                "MULTIPLE_POLICIES_DETECTED",
                "extraction_audit.multiple_policies_detected",
                "policy[0]",
                MULTIPLE_POLICIES_DETECTED,
                severity="WARNING",
            )
        )


def validate_pipeline_audit_findings(
    result: Mapping[str, Any], context: Any, findings: list[ValidationFinding]
) -> None:
    """Surface persisted provider finish-reason and incomplete-verification audit flags."""
    audit = as_dict(result.get("extraction_audit"))
    if audit.get("provider_finish_reason"):
        findings.append(
            ValidationFinding(
                severity="WARNING",
                code=PROVIDER_FINISH_REASON_UNEXPECTED_CODE,
                field_path="provider.finish_reason",
                entity_key=None,
                message=PROVIDER_FINISH_REASON_UNEXPECTED,
            )
        )
    cls = classification(result, context)
    if audit.get("classifier_finish_reason") or (
        "classifier_finish_reason_unexpected" in as_list(cls.get("signals"))
    ):
        findings.append(
            ValidationFinding(
                severity="WARNING",
                code=PROVIDER_FINISH_REASON_UNEXPECTED_CODE,
                field_path="classification.finish_reason",
                entity_key="classification[0]",
                message=PROVIDER_FINISH_REASON_UNEXPECTED,
            )
        )
    verification = as_dict(result.get("verification"))
    unresolved = verification.get("unresolved_count")
    has_unresolved = (
        isinstance(unresolved, int) and not isinstance(unresolved, bool) and unresolved > 0
    )
    if audit.get("verification_incomplete") or has_unresolved:
        findings.append(
            ValidationFinding(
                severity="WARNING",
                code=VERIFICATION_INCOMPLETE_CODE,
                field_path="verification",
                entity_key=None,
                message=VERIFICATION_INCOMPLETE,
            )
        )


def validate_malformed_rows(result: Mapping[str, Any], findings: list[ValidationFinding]) -> None:
    """Emit WARNING findings for rows isolated during assembly recovery."""
    audit = as_dict(result.get("extraction_audit"))
    for index, entry in enumerate(as_list(audit.get("malformed_rows"))):
        row = entry if isinstance(entry, dict) else {}
        section = row.get("section")
        safe_section = (
            section if isinstance(section, str) and section in _MALFORMED_ROW_SECTIONS else None
        )
        row_index = row.get("index")
        if (
            safe_section is not None
            and isinstance(row_index, int)
            and not isinstance(row_index, bool)
            and row_index >= 0
        ):
            field_path = f"{safe_section}[{row_index}]"
        else:
            field_path = f"extraction_audit.malformed_rows[{index}]"
        findings.append(
            finding(
                "MALFORMED_EXTRACTION_ROW",
                field_path,
                f"malformed_row[{index}]",
                MALFORMED_EXTRACTION_ROW,
                severity="WARNING",
            )
        )


def observe_vin_quality_flags(result: Mapping[str, Any]) -> dict[str, Any]:
    """Compute observe-only ISO 3779 check-digit and repeating VIN metadata.

    Pure and privacy-safe: never mutates ``result``, never echoes VIN values,
    and never blocks an extraction.
    """
    checked_count = 0
    check_digit_mismatch_entities: list[str] = []
    synthetic_repeating_entities: list[str] = []
    for index, vehicle in enumerate(as_list(result.get("vehicles"))):
        row = vehicle if isinstance(vehicle, dict) else {}
        raw_vin = row.get("vin")
        normalized = normalize_vin(raw_vin) if is_present(raw_vin) else None
        if normalized is None:
            continue
        checked_count += 1
        entity_key = f"vehicle[{index}]"
        if is_synthetic_repeating_vin(normalized):
            synthetic_repeating_entities.append(entity_key)
        if not is_valid_vin_check_digit(normalized):
            check_digit_mismatch_entities.append(entity_key)

    flags: list[str] = []
    if check_digit_mismatch_entities:
        flags.append("vin_check_digit_mismatch")
    if synthetic_repeating_entities:
        flags.append("vin_synthetic_repeating")
    return {
        "checked_count": checked_count,
        "check_digit_mismatch_count": len(check_digit_mismatch_entities),
        "check_digit_mismatch_entities": check_digit_mismatch_entities,
        "synthetic_repeating_count": len(synthetic_repeating_entities),
        "synthetic_repeating_entities": synthetic_repeating_entities,
        "flags": flags,
    }


def validate_with_rules(
    final_result: Mapping[str, Any], context: Any, rules: ProductRules
) -> ValidationResult:
    """Run every shared rule in the fixed order and return the findings.

    The result is inspected, never changed. No provider, persistence,
    document-text or repair operation is reachable from here.
    """
    result = final_result if isinstance(final_result, Mapping) else {}
    findings: list[ValidationFinding] = []

    validate_required_fields(result, context, rules, findings)
    validate_document_type(result, context, rules, findings)
    validate_date_ranges(result, context, rules, findings)
    valid_vins = validate_vehicles(result, rules, findings)
    validate_naic(result, context, rules, findings)
    validate_empty_coverages(result, context, rules, findings)
    validate_coverages(result, rules, findings)
    validate_vehicle_references(result, valid_vins, rules, findings)
    validate_duplicate_vins(result, findings)
    validate_duplicate_coverages(result, rules, findings)
    validate_liability_conflicts(result, findings)
    validate_product_disagreement(result, context, findings)
    validate_classifier_disagreement(result, context, findings)
    validate_multiple_policies(result, context, rules, findings)
    validate_ungrounded_critical_fields(result, findings)
    validate_coverage_signal_omissions(result, findings)
    validate_premium_anomaly(result, findings)
    validate_scanned_document_ungrounded(result, findings)
    validate_truncated_packet(result, findings)
    validate_pipeline_audit_findings(result, context, findings)
    validate_malformed_rows(result, findings)
    return ValidationResult(tuple(findings))


__all__ = [
    "AMBIGUOUS_DOCUMENT_TYPE",
    "AMBIGUOUS_DOCUMENT_TYPES",
    "CLASSIFIER_DISAGREEMENT",
    "COI_DOCUMENT_TYPES",
    "CONFLICTING_LIABILITY_LIMITS",
    "COVERAGE_SIGNAL_OMISSION",
    "DATE_FORMATS",
    "EMPTY_COVERAGES",
    "FIRST_STANDARD_VIN_MODEL_YEAR",
    "INVALID_LIMIT_ORDER",
    "LIMIT_KEYS",
    "MALFORMED_EXTRACTION_ROW",
    "MULTIPLE_POLICIES_DETECTED",
    "NULLISH_TEXT",
    "PREMIUM_ANOMALY",
    "PROVIDER_FINISH_REASON_UNEXPECTED",
    "REQUIRED_POLICY_DOCUMENTS",
    "SCANNED_DOCUMENT_UNGROUNDED",
    "SYNTHETIC_VIN",
    "TRUNCATED_PACKET_REVIEW",
    "UNGROUNDED_CRITICAL_FIELD",
    "UNMAPPED_REJECTION_REASON",
    "VERIFICATION_INCOMPLETE",
    "VIN_CHECK_DIGIT_MISMATCH",
    "ProductRules",
    "RequiredField",
    "coi_fallback_insured_name",
    "document_type",
    "observe_vin_quality_flags",
    "parse_supported_date",
    "policy_views",
    "validate_classifier_disagreement",
    "validate_coverage_signal_omissions",
    "validate_coverages",
    "validate_date_ranges",
    "validate_document_type",
    "validate_duplicate_coverages",
    "validate_duplicate_vins",
    "validate_empty_coverages",
    "validate_liability_conflicts",
    "validate_malformed_rows",
    "validate_multiple_policies",
    "validate_naic",
    "validate_pipeline_audit_findings",
    "validate_premium_anomaly",
    "validate_product_disagreement",
    "validate_required_fields",
    "validate_scanned_document_ungrounded",
    "validate_truncated_packet",
    "validate_ungrounded_critical_fields",
    "validate_vehicle_references",
    "validate_vehicles",
    "validate_with_rules",
]
