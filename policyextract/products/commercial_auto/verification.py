"""One bounded verification pass for identifiers and unresolved auto coverages."""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from policyextract._util.naic import normalize_naic
from policyextract._util.vehicle import is_valid_vin_check_digit, normalize_vin, vin_for_storage
from policyextract.contract import EXTRACTION_MODEL, THINKING_LEVEL
from policyextract.ontology.limits import derive_policy_limit_display
from policyextract.ontology.normalization import (
    POLICY_WIDE_AUTO_CODES,
    normalize_extracted_coverages,
    parse_ingestion_amount,
)
from policyextract.ontology.registry import COVERAGE_REGISTRY, validate_coverage
from policyextract.pipeline.canonical import VEHICLE_REQUIRED_CODES
from policyextract.prompting.schemas import COVERAGE_SCHEMA
from policyextract.providers.base import (
    DocumentReference,
    StructuredGenerationRequest,
)
from policyextract.validation import ValidationFinding, ValidationResult
from policyextract.validation.result import ordered_findings

MAX_VERIFICATION_TARGETS = 12
TARGETED_VERIFICATION_REQUEST_TYPE = "targeted_verification"
VERIFICATION_RESOLUTIONS = ("CORRECTED", "UNCHANGED", "UNRESOLVED")
_VERIFICATION_STATUSES = frozenset(
    {
        "not_eligible",
        "corrected",
        "no_correction",
        "unusable_output",
        "provider_failed",
        "cache_hit",
    }
)

# Gemini's structured-output schema uses the same upper-case type spelling as
# the existing extraction schemas.  Nullable values let the verifier say that
# it could not make an exact observation without manufacturing one.
TARGETED_VERIFICATION_RESPONSE_SCHEMA = {
    "type": "ARRAY",
    "minItems": 1,
    "maxItems": MAX_VERIFICATION_TARGETS,
    "items": {
        "type": "OBJECT",
        "properties": {
            "target_id": {"type": "STRING"},
            "resolution": {
                "type": "STRING",
                "enum": list(VERIFICATION_RESOLUTIONS),
            },
            "document_value": {"type": "STRING", "nullable": True},
            "page_number": {"type": "INTEGER", "nullable": True},
        },
        "required": ["target_id", "resolution", "document_value", "page_number"],
    },
}

_VIN_PATH = re.compile(r"^vehicles\[(?P<index>\d+)\]\.vin$")
_POLICY_NAIC_PATH = re.compile(r"^policy\.naic_number$")
_COI_NAIC_PATH = re.compile(r"^coi_summary\.policies\[(?P<index>\d+)\]\.naic_number$")
_ALLOWED_CODES = frozenset({"INVALID_VIN", "VIN_CHECK_DIGIT_MISMATCH", "INVALID_NAIC"})


@dataclass(frozen=True, slots=True)
class VerificationTarget:
    """An opaque verifier target with a private, allowlisted application path."""

    target_id: str
    code: str
    field_path: str
    current_value: Any

    @property
    def request_value(self) -> str:
        # Eligible fields are direct scalar strings in the assembled payload.
        # Stringification is only for the transient provider prompt.
        return (
            json.dumps(self.current_value)
            if isinstance(self.current_value, dict)
            else str(self.current_value)
        )


@dataclass(frozen=True, slots=True)
class VerificationApplication:
    """Result of strict parsing and atomic application of verifier output."""

    payload: dict
    accepted: bool
    status: str
    corrected_count: int = 0
    unchanged_count: int = 0
    unresolved_count: int = 0
    corrections: tuple[dict[str, Any], ...] = ()
    target_results: tuple[dict[str, Any], ...] = ()


def _value_at_path(payload: Mapping[str, Any], field_path: str) -> Any:
    vin_match = _VIN_PATH.fullmatch(field_path)
    if vin_match:
        rows = payload.get("vehicles")
        index = int(vin_match.group("index"))
        if isinstance(rows, list) and index < len(rows) and isinstance(rows[index], Mapping):
            return rows[index].get("vin")
        return None

    if field_path == "policy.naic_number":
        policy = payload.get("policy")
        return policy.get("naic_number") if isinstance(policy, Mapping) else None

    coi_match = _COI_NAIC_PATH.fullmatch(field_path)
    if coi_match:
        summary = payload.get("coi_summary")
        rows = summary.get("policies") if isinstance(summary, Mapping) else None
        index = int(coi_match.group("index"))
        if isinstance(rows, list) and index < len(rows) and isinstance(rows[index], Mapping):
            return rows[index].get("naic_number")
    return None


def _target_path(code: str, field_path: str) -> bool:
    if code in {"INVALID_VIN", "VIN_CHECK_DIGIT_MISMATCH"}:
        return _VIN_PATH.fullmatch(field_path) is not None
    if code == "INVALID_NAIC":
        return (
            _POLICY_NAIC_PATH.fullmatch(field_path) is not None
            or _COI_NAIC_PATH.fullmatch(field_path) is not None
        )
    return False


def eligible_verification_targets(
    final_result: Mapping[str, Any],
    validation: ValidationResult | Iterable[ValidationFinding],
) -> tuple[VerificationTarget, ...]:
    """Prioritize identifier failures, then bounded source coverage ambiguities."""
    if isinstance(validation, ValidationResult):
        findings = validation.findings
    else:
        findings = ordered_findings(validation)
    if not isinstance(final_result, Mapping):
        return ()

    targets: list[VerificationTarget] = []
    seen_paths: set[str] = set()
    for finding in findings:
        if finding.code not in _ALLOWED_CODES:
            continue
        if finding.code == "VIN_CHECK_DIGIT_MISMATCH":
            if finding.severity not in {"ERROR", "WARNING"}:
                continue
        elif finding.severity != "ERROR":
            continue
        if not _target_path(finding.code, finding.field_path):
            continue
        if finding.field_path in seen_paths:
            continue
        current_value = _value_at_path(final_result, finding.field_path)
        # These validators emit identifier failures only for present scalar
        # values.  Refuse a malformed shape rather than enabling manufacture.
        if not isinstance(current_value, (str, int)) or isinstance(current_value, bool):
            continue
        seen_paths.add(finding.field_path)
        targets.append(
            VerificationTarget(
                target_id=f"target-{len(targets)}",
                code=finding.code,
                field_path=finding.field_path,
                current_value=current_value,
            )
        )
        if len(targets) >= MAX_VERIFICATION_TARGETS:
            break
    rows = [row for row in final_result.get("coverages", []) if isinstance(row, dict)]
    rejected = [
        row
        for row in (final_result.get("extraction_audit") or {}).get("rejected_coverages", [])
        if isinstance(row, dict) and "forbidden limit keys" in str(row.get("reason", "")).lower()
    ]
    vehicles = final_result.get("vehicles") or []
    signals = (final_result.get("extraction_audit") or {}).get("coverage_signal_audit", [])
    statutory = [
        {"coverage_code": "UM_CSL"}
        for signal in signals
        if signal.get("label") == "UM_CSL"
        and "statutory" in str(signal.get("matched_text", "")).lower()
    ]
    # A whole code group is checked together: "No Cov" can remove a wrongly
    # copied vehicle row without borrowing another vehicle's amount.
    # Never let another model response silently resolve a missing assignment.
    # Leave that code group intact for the reviewer, including on cache hits.
    selected_codes = {
        r["coverage_code"]
        for r in rows
        if isinstance(r.get("coverage_code"), str)
        and r["coverage_code"] in VEHICLE_REQUIRED_CODES
        and not r.get("vehicle_vin")
    }
    for row in rows + rejected + statutory:
        code = row.get("coverage_code")
        if code not in COVERAGE_REGISTRY or code in selected_codes:
            continue
        unresolved = re.search(
            r"see\s+(?:state\s+)?forms?", str(row.get("limit_descriptor") or ""), re.IGNORECASE
        )
        partial_bi = code in {"UM_BI", "UIM_BI"} and {
            k for k, v in (row.get("limits") or {}).items() if v is not None
        } == {"per_accident"}
        vehicle_columns = len(vehicles) > 1 and code in {
            "COMP",
            "COLL",
            "APD",
            "UM_PD",
            "COLL_WAIVER",
            "RENTAL",
            "TOWING",
        }
        unresolved_rental = code == "RENTAL" and not re.search(
            r"per day|/day|daily", str(row.get("limit_descriptor") or ""), re.IGNORECASE
        )
        policy_columns = (
            code in POLICY_WIDE_AUTO_CODES and sum(r.get("coverage_code") == code for r in rows) > 1
        )
        if (
            not (
                unresolved
                or partial_bi
                or vehicle_columns
                or unresolved_rental
                or policy_columns
                or row in rejected
                or row in statutory
            )
            or len(targets) >= MAX_VERIFICATION_TARGETS
        ):
            continue
        codes = [code]
        if code in {"UM_BI", "UM_CSL", "UIM_BI", "UIM_CSL"}:
            codes = [code.split("_")[0] + suffix for suffix in ("_BI", "_CSL")]
        selected_codes.update(codes)
        targets.append(
            VerificationTarget(
                f"target-{len(targets)}",
                "COVERAGE_SOURCE_CHECK",
                f"coverages.{code}",
                {
                    "allowed_codes": codes,
                    "rows": [r for r in rows if r.get("coverage_code") in codes],
                    "source_pages": sorted(
                        {
                            s["page_index"] + 1
                            for s in signals
                            if s.get("label") in codes and isinstance(s.get("page_index"), int)
                        }
                    ),
                    "vehicle_vins": [v.get("vin") for v in vehicles if isinstance(v, dict)],
                },
            )
        )
    return tuple(targets)


def build_targeted_verification_request(
    targets: Iterable[VerificationTarget],
    *,
    document: DocumentReference | None = None,
    correlation_id: str | None = None,
    model: str = EXTRACTION_MODEL,
    thinking_level: str = THINKING_LEVEL,
) -> StructuredGenerationRequest:
    """Build one neutral request containing only the bounded target set."""
    target_list = tuple(targets)
    if not target_list or len(target_list) > MAX_VERIFICATION_TARGETS:
        raise ValueError("targeted verification requires between one and twelve targets")
    if document is None:
        raise ValueError("targeted verification requires the uploaded document")
    prompt_targets = [
        {
            "target_id": target.target_id,
            "field": target.field_path,
            "validation_code": target.code,
            "current_value": target.request_value,
        }
        for target in target_list
    ]
    prompt = (
        "Verify only the listed auto insurance fields in the supplied "
        "document. Observe the document exactly; never infer, normalize by guess, "
        "or use outside knowledge. Return one result for every target. Use "
        "CORRECTED only when the exact document value is visible, UNCHANGED when "
        "the existing value is confirmed, and UNRESOLVED when it is not visible. "
        "For UNCHANGED and UNRESOLVED, return null document_value. "
        "Return page_number using one-based PDF page numbers, or null when no exact "
        "page can be identified.\nTargets:\n"
        + json.dumps(prompt_targets, ensure_ascii=True, separators=(",", ":"))
    )
    schema = TARGETED_VERIFICATION_RESPONSE_SCHEMA
    coverage_targets = [t for t in target_list if t.code == "COVERAGE_SOURCE_CHECK"]
    if coverage_targets:
        schema = copy.deepcopy(schema)
        # Gemini rejects the outer array size constraints with nested coverage
        # arrays. Exact target count is still enforced by the atomic parser.
        schema.pop("minItems")
        schema.pop("maxItems")
        schema["items"]["properties"]["coverage_rows"] = {
            **copy.deepcopy(COVERAGE_SCHEMA["properties"]["coverages"]),
            "nullable": True,
        }
        schema["items"]["properties"]["coverage_rows"]["items"]["required"] = [
            "coverage_code",
            "limits",
            "deductible",
            "vehicle_vin",
        ]
        schema["items"]["required"].append("coverage_rows")
        codes = {code for t in coverage_targets for code in t.current_value["allowed_codes"]}
        prompt += (
            "\nFor COVERAGE_SOURCE_CHECK, inspect the schedule and referenced state forms, including later pages. "
            "A declaration saying See State Forms is NOT a resolved limit: inspect the attached state schedule, "
            "starting with source_pages. Do not confirm the referral text as UNCHANGED. "
            "Return CORRECTED with the complete replacement coverage_rows for only the allowed codes; "
            "document_value must be null. Keep source annotations and all unchanged rows in that group. "
            "Use only listed vehicle VINs, align each amount to its own vehicle column, and omit No Cov rows. "
            "Do not infer statutory amounts from law or generic form examples. Choose UM_CSL for one "
            "each-accident limit covering both bodily injury and property damage, even if CSL is not printed. "
            "Do not keep UM_BI merely because the initial extraction used it. Policy-wide limits have null vehicle_vin. "
            "Combine the same NTL/Bobtail/Unladen benefit's occurrence and aggregate in one policy-wide row. "
            "RENTAL per_occurrence is the DAILY amount; preserve the daily amount and maximum in limit_descriptor. "
            "For a selected statutory UM/UIM benefit with no printed dollar limit, retain the wording and null limits. "
            "For a collision-deductible waiver the waived amount is per_occurrence, not a deductible payable. "
            "Use null coverage_rows for identifiers and non-corrections. Registry: "
            + json.dumps({code: COVERAGE_REGISTRY[code] for code in sorted(codes)}, default=str)
        )
    return StructuredGenerationRequest(
        model=model,
        prompt=prompt,
        response_schema=schema,
        document=document,
        thinking_level=thinking_level,
        request_type=TARGETED_VERIFICATION_REQUEST_TYPE,
        correlation_id=correlation_id,
        metadata={
            "target_count": len(target_list),
            "target_ids": tuple(target.target_id for target in target_list),
        },
    )


def _vehicle_links(original: dict, candidate: dict) -> tuple[set[str], dict[str, str]]:
    """Resolve references once, after every scalar correction, independent of response order."""
    before = [
        vin_for_storage(row.get("vin"))
        for row in original.get("vehicles") or ()
        if isinstance(row, Mapping)
    ]
    after = [
        normalize_vin(row.get("vin"))
        for row in candidate.get("vehicles") or ()
        if isinstance(row, Mapping)
    ]
    old_counts, new_counts = Counter(before), Counter(after)
    allowed = {
        vin for vin, count in new_counts.items() if vin and count == 1 and old_counts[vin] <= 1
    }
    # A repeated source never becomes unique by fixing one of the duplicates.
    remap = {
        old: new
        for old, new in zip(before, after, strict=True)
        if old and old_counts[old] == 1 and new in allowed and old != new and not old_counts[new]
    }
    return allowed, remap


def _set_value(payload: dict, field_path: str, value: str) -> None:
    vin_match = _VIN_PATH.fullmatch(field_path)
    if vin_match:
        payload["vehicles"][int(vin_match.group("index"))]["vin"] = normalize_vin(value)
        return
    if field_path == "policy.naic_number":
        payload["policy"]["naic_number"] = value
        return
    coi_match = _COI_NAIC_PATH.fullmatch(field_path)
    if coi_match:
        payload["coi_summary"]["policies"][int(coi_match.group("index"))]["naic_number"] = value
        return
    raise ValueError("unsupported verification target path")


def _valid_document_value(target: VerificationTarget, value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if target.code == "INVALID_VIN":
        return normalize_vin(value) is not None
    if target.code == "VIN_CHECK_DIGIT_MISMATCH":
        norm = normalize_vin(value)
        return norm is not None and is_valid_vin_check_digit(norm)
    if target.code == "INVALID_NAIC":
        return normalize_naic(value) is not None
    return False


def _valid_page(page_number: Any, page_count: int) -> bool:
    return (
        isinstance(page_number, int)
        and not isinstance(page_number, bool)
        and isinstance(page_count, int)
        and not isinstance(page_count, bool)
        and page_count > 0
        and 1 <= page_number <= page_count
    )


def _verified_coverage_rows(
    target: VerificationTarget, rows: Any, *, vins: set[str], remap: dict[str, str]
) -> list[dict]:
    """Validate a source replacement before any part of it reaches the payload."""
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("coverage replacement must be a list")
    allowed = target.current_value["allowed_codes"]

    def resolved_vin(row):
        key = vin_for_storage(row.get("vehicle_vin"))
        return remap.get(key, key)

    accepted = []
    identities = {}
    for source in normalize_extracted_coverages(rows):
        row = copy.deepcopy(source)
        if not isinstance(row, dict) or row.get("coverage_code") not in allowed:
            raise ValueError("coverage outside target")
        registry = COVERAGE_REGISTRY[row["coverage_code"]]
        allowed_structures = set(
            registry.get("allowed_limit_structures") or [registry["limit_structure"]]
        )
        structure = (
            row.get("limit_structure")
            if row.get("limit_structure") in allowed_structures
            else registry["limit_structure"]
        )
        row.update(family=registry["family"], limit_structure=structure)
        limits = row.get("limits") or {}
        row["limits"] = {key: parse_ingestion_amount(value) for key, value in limits.items()}
        row["deductible"] = parse_ingestion_amount(row.get("deductible"))
        vin = resolved_vin(row)
        if row.get("vehicle_vin") and (vin is None or vin not in vins):
            raise ValueError("vehicle outside target")
        baseline = next(
            (
                r
                for r in target.current_value["rows"]
                if (r.get("coverage_code"), resolved_vin(r)) == (row["coverage_code"], vin)
            ),
            {},
        )
        row = {**baseline, **row}
        row["vehicle_vin"] = vin
        identity = (row["coverage_code"], row["vehicle_vin"])
        if not validate_coverage(row)[0] or (
            identity in identities and identities[identity] != row
        ):
            raise ValueError("invalid or conflicting coverage replacement")
        if identity in identities:
            continue
        identities[identity] = row
        accepted.append(row)
    return accepted


def parse_and_apply_targeted_verification(
    text: str,
    assembled_payload: Mapping[str, Any],
    targets: Iterable[VerificationTarget],
    *,
    page_count: int,
) -> VerificationApplication:
    """Strictly parse output and apply all corrections atomically.

    The original payload is never modified while parsing.  Any malformed,
    incomplete, duplicate, unknown, or syntactically invalid result rejects the
    entire response and returns an equal deep copy with no corrections.
    """
    target_list = tuple(targets)
    original = dict(assembled_payload) if isinstance(assembled_payload, dict) else {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
    if not isinstance(parsed, list) or len(parsed) != len(target_list):
        return VerificationApplication(copy.deepcopy(original), False, "unusable_output")

    by_id = {target.target_id: target for target in target_list}
    seen: set[str] = set()
    normalized_rows: list[tuple[VerificationTarget, str, Any, Any]] = []
    required_keys = {"target_id", "resolution", "document_value", "page_number"}
    has_coverages = any(t.code == "COVERAGE_SOURCE_CHECK" for t in target_list)
    if has_coverages:
        required_keys.add("coverage_rows")
    for row in parsed:
        if not isinstance(row, dict) or set(row) != required_keys:
            return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
        target_id = row.get("target_id")
        resolution = row.get("resolution")
        if (
            not isinstance(target_id, str)
            or target_id not in by_id
            or target_id in seen
            or not isinstance(resolution, str)
            or resolution not in VERIFICATION_RESOLUTIONS
        ):
            return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
        seen.add(target_id)
        target = by_id[target_id]
        document_value = row.get("document_value")
        page_number = row.get("page_number")
        if page_number is not None and not _valid_page(page_number, page_count):
            return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
        if resolution == "CORRECTED":
            if not _valid_page(page_number, page_count):
                return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
            if target.code == "COVERAGE_SOURCE_CHECK":
                if document_value is not None:
                    return VerificationApplication(
                        copy.deepcopy(original), False, "unusable_output"
                    )
                document_value = row.get("coverage_rows")
            elif (
                not _valid_document_value(target, document_value)
                or row.get("coverage_rows") is not None
            ):
                return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
        elif document_value is not None or row.get("coverage_rows") is not None:
            # Non-correction resolutions must not smuggle an unvalidated value
            # into the result.  They may still carry a bounded page reference.
            return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
        normalized_rows.append((target, resolution, document_value, page_number))

    if seen != set(by_id):
        return VerificationApplication(copy.deepcopy(original), False, "unusable_output")

    candidate = copy.deepcopy(original)
    try:
        for target, resolution, document_value, _ in normalized_rows:
            if resolution == "CORRECTED" and target.code != "COVERAGE_SOURCE_CHECK":
                _set_value(candidate, target.field_path, document_value)
        vins, remap = _vehicle_links(original, candidate)
        for coverage in candidate.get("coverages") or ():
            if isinstance(coverage, dict):
                key = vin_for_storage(coverage.get("vehicle_vin"))
                if key in remap:
                    coverage["vehicle_vin"] = remap[key]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return VerificationApplication(copy.deepcopy(original), False, "unusable_output")

    corrections: list[dict[str, Any]] = []
    target_results: list[dict[str, Any]] = []
    corrected_count = unchanged_count = unresolved_count = 0
    for target, resolution, document_value, page_number in normalized_rows:
        target_results.append(
            {
                "target_id": target.target_id,
                "field_path": target.field_path,
                "validation_code": target.code,
                "status": resolution,
                "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
                "page_number": page_number,
            }
        )
        if resolution == "CORRECTED":
            try:
                if target.code == "COVERAGE_SOURCE_CHECK":
                    replacement = _verified_coverage_rows(
                        target, document_value, vins=vins, remap=remap
                    )
                    allowed = target.current_value["allowed_codes"]
                    candidate["coverages"] = [
                        r for r in candidate["coverages"] if r.get("coverage_code") not in allowed
                    ] + replacement
                    candidate.setdefault("policy", {}).update(
                        derive_policy_limit_display(candidate["coverages"])
                    )
                    for rejection in candidate.get("extraction_audit", {}).get(
                        "rejected_coverages", []
                    ):
                        if rejection.get("coverage_code") in allowed:
                            rejection["resolved_by_verification"] = True
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                return VerificationApplication(copy.deepcopy(original), False, "unusable_output")
            corrections.append(
                {
                    "target_id": target.target_id,
                    "field_path": target.field_path,
                    "validation_code": target.code,
                    "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
                    "page_number": page_number,
                }
            )
            corrected_count += 1
        elif resolution == "UNCHANGED":
            unchanged_count += 1
        else:
            unresolved_count += 1

    status = "corrected" if corrected_count else "no_correction"
    return VerificationApplication(
        candidate,
        True,
        status,
        corrected_count=corrected_count,
        unchanged_count=unchanged_count,
        unresolved_count=unresolved_count,
        corrections=tuple(corrections),
        target_results=tuple(target_results),
    )


def build_verification_metadata(
    targets: Iterable[VerificationTarget],
    *,
    used_in_current_run: bool,
    status: str,
    call_count: int = 0,
    corrected_count: int = 0,
    unchanged_count: int = 0,
    unresolved_count: int = 0,
    corrections: Iterable[Mapping[str, Any]] = (),
    target_results: Iterable[Mapping[str, Any]] = (),
    usage: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build bounded metadata safe for extraction artifacts and run flags."""
    target_list = tuple(targets)
    if status not in _VERIFICATION_STATUSES:
        status = "unusable_output"
    bounded_corrections = []
    target_by_id = {target.target_id: target for target in target_list}
    for correction in tuple(corrections)[:MAX_VERIFICATION_TARGETS]:
        if not isinstance(correction, Mapping):
            continue
        target = target_by_id.get(correction.get("target_id"))
        if target is None:
            continue
        if correction.get("field_path") != target.field_path:
            continue
        page_number = correction.get("page_number")
        if not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1:
            continue
        bounded_corrections.append(
            {
                "target_id": target.target_id,
                "field_path": target.field_path,
                "validation_code": target.code,
                "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
                "page_number": page_number,
            }
        )

    bounded_target_results = []
    for target_result in tuple(target_results)[:MAX_VERIFICATION_TARGETS]:
        if not isinstance(target_result, Mapping):
            continue
        target = target_by_id.get(target_result.get("target_id"))
        status_value = target_result.get("status")
        if target is None or status_value not in VERIFICATION_RESOLUTIONS:
            continue
        if target_result.get("field_path") != target.field_path:
            continue
        page_number = target_result.get("page_number")
        if page_number is not None and (
            not isinstance(page_number, int) or isinstance(page_number, bool) or page_number < 1
        ):
            continue
        bounded_target_results.append(
            {
                "target_id": target.target_id,
                "field_path": target.field_path,
                "validation_code": target.code,
                "status": status_value,
                "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
                "page_number": page_number,
            }
        )
    safe_usage = {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cost": 0.0,
        "latency_ms": 0,
        "retries": 0,
    }
    for key in safe_usage:
        if usage and key in usage:
            value = usage[key]
            if key == "cost":
                try:
                    safe_usage[key] = max(0.0, float(value))
                except (TypeError, ValueError):
                    pass
            else:
                if isinstance(value, int) and not isinstance(value, bool):
                    safe_usage[key] = max(0, value)
    reason_codes = []
    field_paths = []
    for target in target_list:
        if target.code not in reason_codes:
            reason_codes.append(target.code)
        if target.field_path not in field_paths:
            field_paths.append(target.field_path)
    initial = {
        "source_stage": "initial_extraction",
        "target_count": len(target_list),
        "reason_codes": reason_codes[:MAX_VERIFICATION_TARGETS],
        "field_paths": field_paths[:MAX_VERIFICATION_TARGETS],
    }
    verifier = {
        "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
        "status": status,
        "call_count": 1 if call_count else 0,
        "corrected_count": max(0, int(corrected_count)),
        "unchanged_count": max(0, int(unchanged_count)),
        "unresolved_count": max(0, int(unresolved_count)),
        "corrections": bounded_corrections,
        "target_results": bounded_target_results,
        "usage": safe_usage,
    }
    return {
        "used_in_current_run": bool(used_in_current_run),
        "current_run": {
            "used_in_current_run": bool(used_in_current_run),
            "status": status,
            "call_count": 1 if call_count else 0,
        },
        "status": status,
        "eligible": bool(target_list),
        "eligible_codes": reason_codes[:MAX_VERIFICATION_TARGETS],
        "eligible_field_paths": field_paths[:MAX_VERIFICATION_TARGETS],
        "target_count": len(target_list),
        "call_count": 1 if call_count else 0,
        "corrected_count": max(0, int(corrected_count)),
        "unchanged_count": max(0, int(unchanged_count)),
        "unresolved_count": max(0, int(unresolved_count)),
        "corrections": bounded_corrections,
        "target_results": bounded_target_results,
        "usage": safe_usage,
        "initial_extraction": initial,
        "verifier": verifier,
    }


def _safe_prior_corrections(existing: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(existing, Mapping):
        return []
    verifier = existing.get("verifier")
    raw = (
        verifier.get("corrections")
        if isinstance(verifier, Mapping)
        else existing.get("corrections")
    )
    safe: list[dict[str, Any]] = []
    for correction in raw if isinstance(raw, list) else []:
        if not isinstance(correction, Mapping):
            continue
        target_id = correction.get("target_id")
        field_path = correction.get("field_path")
        code = correction.get("validation_code")
        page_number = correction.get("page_number")
        if (
            not isinstance(target_id, str)
            or not target_id.startswith("target-")
            or not target_id[7:].isdigit()
            or not isinstance(field_path, str)
            or not isinstance(code, str)
            or code not in _ALLOWED_CODES
            or not _target_path(code, field_path)
            or not isinstance(page_number, int)
            or isinstance(page_number, bool)
            or page_number < 1
        ):
            continue
        safe.append(
            {
                "target_id": target_id[:32],
                "field_path": field_path[:96],
                "validation_code": code,
                "source_stage": TARGETED_VERIFICATION_REQUEST_TYPE,
                "page_number": page_number,
            }
        )
    return safe[:MAX_VERIFICATION_TARGETS]


def mark_cached_verification_metadata(
    existing: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Reset current-run telemetry while retaining safe prior corrections."""
    metadata = build_verification_metadata((), used_in_current_run=False, status="cache_hit")
    safe_corrections = _safe_prior_corrections(existing)
    prior_status = str(existing.get("status") or "") if isinstance(existing, Mapping) else ""
    if prior_status not in _VERIFICATION_STATUSES:
        prior_status = "unknown"
    prior_initial = existing.get("initial_extraction") if isinstance(existing, Mapping) else None
    raw_codes = prior_initial.get("reason_codes") if isinstance(prior_initial, Mapping) else []
    raw_paths = prior_initial.get("field_paths") if isinstance(prior_initial, Mapping) else []
    prior_codes = (
        [code for code in raw_codes if code in _ALLOWED_CODES][:MAX_VERIFICATION_TARGETS]
        if isinstance(raw_codes, list)
        else []
    )
    prior_paths = (
        [
            path
            for path in raw_paths
            if isinstance(path, str) and any(_target_path(code, path) for code in _ALLOWED_CODES)
        ][:MAX_VERIFICATION_TARGETS]
        if isinstance(raw_paths, list)
        else []
    )
    prior_target_count = (
        prior_initial.get("target_count") if isinstance(prior_initial, Mapping) else 0
    )
    if not isinstance(prior_target_count, int) or isinstance(prior_target_count, bool):
        prior_target_count = 0
    prior_run = {
        "status": prior_status or "unknown",
        "target_count": max(0, int(existing.get("target_count", 0)))
        if isinstance(existing, Mapping)
        and isinstance(existing.get("target_count", 0), int)
        and not isinstance(existing.get("target_count", 0), bool)
        else 0,
        "corrected_count": max(0, int(existing.get("corrected_count", 0)))
        if isinstance(existing, Mapping)
        and isinstance(existing.get("corrected_count", 0), int)
        and not isinstance(existing.get("corrected_count", 0), bool)
        else 0,
        "initial_extraction": {
            "source_stage": "initial_extraction",
            "target_count": max(0, prior_target_count),
            "reason_codes": prior_codes,
            "field_paths": prior_paths,
        },
        "corrections": safe_corrections,
    }
    metadata["verifier"]["prior_corrections"] = safe_corrections
    metadata["prior_run"] = prior_run
    return metadata


# Concise compatibility aliases for provider-free callers/tests.
select_verification_targets = eligible_verification_targets
build_verification_request = build_targeted_verification_request
parse_verification_response = parse_and_apply_targeted_verification


__all__ = [
    "MAX_VERIFICATION_TARGETS",
    "TARGETED_VERIFICATION_REQUEST_TYPE",
    "TARGETED_VERIFICATION_RESPONSE_SCHEMA",
    "VERIFICATION_RESOLUTIONS",
    "VerificationApplication",
    "VerificationTarget",
    "build_targeted_verification_request",
    "build_verification_metadata",
    "build_verification_request",
    "eligible_verification_targets",
    "mark_cached_verification_metadata",
    "parse_and_apply_targeted_verification",
    "parse_verification_response",
    "select_verification_targets",
]
