"""Build validated extraction payload returned to callers."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from policyextract._logging import logger
from policyextract._util.premium_audit import audit_premium_vs_fleet
from policyextract._util.vehicle import refine_vehicle_type
from policyextract.ontology.limits import apply_derived_limit_display
from policyextract.ontology.normalization import (
    apply_alias_resolution,
    apply_commercial_auto_audits,
    effective_stacked_um_limit,
    enrich_coverage_from_registry,
    enrich_statutory_policy_display,
    is_amountless_statutory_row,
    merge_autoliability_split_rows,
    normalize_extracted_coverages,
)
from policyextract.ontology.registry import (
    COVERAGE_REGISTRY,
    NON_TRUCKING_CODES,
    CoverageFamily,
    is_coverage_allowed_for_policy_type,
    validate_coverage,
)
from policyextract.pdf.ops import PdfProcessor
from policyextract.registry.capabilities import AUTO_LIABILITY_RULES, has_capability
from policyextract.validation.rules import is_present, observe_vin_quality_flags

from .canonical import assign_sole_vehicle
from .coverage_backfill import synthesize_missing_coverages
from .extraction_response import clean_coverage_zeros
from .extraction_types import ExtractionContext
from .legacy_repairs import apply_legacy_repairs

_SCALAR_VEHICLE_FIELDS = ("year", "make", "model", "vin", "type", "chassis", "body", "gvw")
_SCALAR_DRIVER_FIELDS = ("full_name", "license_number", "date_of_birth", "state")
_SCALAR_COI_POLICY_FIELDS = (
    "policy_type",
    "carrier_name",
    "underwriter_name",
    "naic_number",
    "policy_number",
    "effective_date",
    "expiration_date",
    "insured_name",
    "business_name",
    "premium",
)
_HNOA_AUTO_LIABILITY_CODES = frozenset({"HIRED_AUTO", "NON_OWNED_AUTO"})
_SAFE_LIABILITY_LIMIT_KEYS = (
    "combined_single_limit",
    "per_person",
    "per_accident",
    "per_occurrence",
)


def _append_unique(target: list[str], value: str) -> None:
    if value and value not in target:
        target.append(value)


def _has_malformed_entry(
    malformed_rows: list[dict[str, Any]], *, section: str, reason: str
) -> bool:
    return any(
        row.get("section") == section and row.get("reason") == reason for row in malformed_rows
    )


def _append_malformed_row(
    malformed_rows: list[dict[str, Any]],
    *,
    section: str,
    index: int,
    reason: str,
) -> None:
    entry = {"section": section, "index": index, "reason": reason}
    if entry not in malformed_rows:
        malformed_rows.append(entry)


def _is_malformed_coverage_row(row: Any) -> str | None:
    """Return a static reason token when a coverage row's structure cannot be processed."""
    if not isinstance(row, dict):
        return "not_an_object"
    code = row.get("coverage_code")
    if isinstance(code, (dict, list)):
        return "invalid_field_type"
    limits = row.get("limits")
    if limits is not None:
        if not isinstance(limits, dict):
            return "invalid_field_type"
        if any(isinstance(value, (dict, list)) for value in limits.values()):
            return "invalid_field_type"
    deductible = row.get("deductible")
    if isinstance(deductible, (dict, list)):
        return "invalid_field_type"
    return None


def _normalize_coverage_rows_safely(
    raw_covs_input: list[Any], malformed_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Filter malformed coverage rows without crashing the rest of the extraction."""
    pre_screened: list[tuple[int, dict[str, Any]]] = []
    for index, entry in enumerate(raw_covs_input):
        reason = _is_malformed_coverage_row(entry)
        if reason is not None:
            malformed_rows.append({"section": "coverages", "index": index, "reason": reason})
            continue
        row_copy = dict(entry)
        if isinstance(row_copy.get("limits"), dict):
            row_copy["limits"] = dict(row_copy["limits"])
        pre_screened.append((index, row_copy))

    if not pre_screened:
        return []

    rows = [row for _, row in pre_screened]
    try:
        cleaned = clean_coverage_zeros(rows)
        if not isinstance(cleaned, list):
            return []
        aliased = apply_alias_resolution(cleaned)
        return normalize_extracted_coverages(aliased)
    except (TypeError, ValueError, KeyError, AttributeError):
        # Fallback to per-row isolation so one corrupted row cannot drop valid siblings.
        recovered: list[dict[str, Any]] = []
        for index, row in pre_screened:
            try:
                single = clean_coverage_zeros([copy.deepcopy(row)])
                single = apply_alias_resolution(single)
                single = normalize_extracted_coverages(single)
            except (TypeError, ValueError, KeyError, AttributeError):
                malformed_rows.append(
                    {"section": "coverages", "index": index, "reason": "unparseable_row"}
                )
                continue
            for normalized_row in single:
                if normalized_row not in recovered:
                    recovered.append(normalized_row)
        return recovered


def _sanitize_vehicles(
    raw_vehs: Any,
    malformed_rows: list[dict[str, Any]],
    quality_flags: list[str],
) -> list[dict[str, Any]]:
    if raw_vehs is None:
        return []
    if not isinstance(raw_vehs, list):
        _append_unique(quality_flags, "invalid_section_type:vehicles")
        if not _has_malformed_entry(
            malformed_rows, section="vehicles", reason="invalid_section_type"
        ):
            malformed_rows.append(
                {"section": "vehicles", "index": 0, "reason": "invalid_section_type"}
            )
        return []

    vehicles: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_vehs):
        if not isinstance(entry, dict):
            malformed_rows.append(
                {"section": "vehicles", "index": index, "reason": "not_an_object"}
            )
            continue
        if any(isinstance(entry.get(key), (dict, list)) for key in _SCALAR_VEHICLE_FIELDS):
            malformed_rows.append(
                {"section": "vehicles", "index": index, "reason": "invalid_field_type"}
            )
            continue
        vehicle = dict(entry)
        try:
            refined = refine_vehicle_type(
                year=vehicle.get("year"),
                make=vehicle.get("make"),
                model=vehicle.get("model"),
                vin=vehicle.get("vin"),
                extracted_type=vehicle.get("type"),
                extracted_chassis=vehicle.get("chassis"),
                extracted_body=vehicle.get("body"),
                gvw=vehicle.get("gvw"),
                skip_nhtsa=True,
            )
        except (TypeError, ValueError, KeyError, AttributeError):
            malformed_rows.append(
                {"section": "vehicles", "index": index, "reason": "unparseable_row"}
            )
            continue
        vehicle["type"] = refined["final_type"]
        vehicle["make"] = refined["make"]
        vehicle["model"] = refined["model"]
        vehicle["vin"] = refined["vin"]
        vehicle["chassis"] = refined.get("chassis") or vehicle.get("chassis")
        vehicle["body"] = refined.get("body") or vehicle.get("body")
        vehicle["gvw"] = refined.get("gvw")
        vehicles.append(vehicle)
    return vehicles


def _sanitize_drivers(
    raw_drivers: Any,
    malformed_rows: list[dict[str, Any]],
    quality_flags: list[str],
) -> list[dict[str, Any]]:
    if raw_drivers is None:
        return []
    if not isinstance(raw_drivers, list):
        _append_unique(quality_flags, "invalid_section_type:drivers")
        if not _has_malformed_entry(
            malformed_rows, section="drivers", reason="invalid_section_type"
        ):
            malformed_rows.append(
                {"section": "drivers", "index": 0, "reason": "invalid_section_type"}
            )
        return []

    drivers: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_drivers):
        if not isinstance(entry, dict):
            malformed_rows.append({"section": "drivers", "index": index, "reason": "not_an_object"})
            continue
        if any(isinstance(entry.get(key), (dict, list)) for key in _SCALAR_DRIVER_FIELDS):
            malformed_rows.append(
                {"section": "drivers", "index": index, "reason": "invalid_field_type"}
            )
            continue
        drivers.append(dict(entry))
    return drivers


def _sanitize_coi_summary(
    raw_coi: Any,
    malformed_rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not isinstance(raw_coi, dict):
        return None
    coi = dict(raw_coi)
    raw_policies = coi.get("policies")
    if raw_policies is not None and not isinstance(raw_policies, list):
        _append_malformed_row(
            malformed_rows,
            section="coi_summary.policies",
            index=0,
            reason="invalid_section_type",
        )
        coi["policies"] = []
        return coi
    if isinstance(raw_policies, list):
        clean_policies: list[dict[str, Any]] = []
        for index, row in enumerate(raw_policies):
            if not isinstance(row, dict):
                _append_malformed_row(
                    malformed_rows,
                    section="coi_summary.policies",
                    index=index,
                    reason="not_an_object",
                )
                continue
            row_copy = dict(row)
            row_malformed = False
            limits = row_copy.get("limits")
            if limits is not None and not isinstance(limits, dict):
                row_malformed = True
                row_copy["limits"] = {}
            elif isinstance(limits, dict):
                clean_limits: dict[str, Any] = {}
                for limit_key, limit_val in limits.items():
                    if isinstance(limit_val, (dict, list)):
                        row_malformed = True
                        continue
                    clean_limits[limit_key] = limit_val
                row_copy["limits"] = clean_limits
            for field in _SCALAR_COI_POLICY_FIELDS:
                if isinstance(row_copy.get(field), (dict, list)):
                    row_malformed = True
                    row_copy[field] = None
            if row_malformed:
                _append_malformed_row(
                    malformed_rows,
                    section="coi_summary.policies",
                    index=index,
                    reason="invalid_field_type",
                )
            clean_policies.append(row_copy)
        coi["policies"] = clean_policies
    return coi


def _is_primary_auto_liability_row(coverage: Any) -> bool:
    if not isinstance(coverage, dict):
        return False
    code = coverage.get("coverage_code")
    if code in _HNOA_AUTO_LIABILITY_CODES or code in NON_TRUCKING_CODES:
        return False
    return coverage.get("family") == "auto_liability" or code in {
        "AUTO_LIAB_CSL",
        "AUTO_LIAB_BI",
        "AUTO_LIAB_PD",
    }


def _is_primary_csl_row(coverage: dict[str, Any]) -> bool:
    code = coverage.get("coverage_code")
    return code == "AUTO_LIAB_CSL" or (not code and coverage.get("limit_structure") == "csl")


def _is_primary_split_or_pd_row(coverage: dict[str, Any]) -> bool:
    code = coverage.get("coverage_code")
    return coverage.get("limit_structure") == "split" or code in {"AUTO_LIAB_BI", "AUTO_LIAB_PD"}


def _safe_liability_row_summary(coverage: dict[str, Any]) -> dict[str, Any]:
    """Build a bounded, PII-free summary of one conflicting liability row."""
    code = coverage.get("coverage_code")
    safe_code = code if isinstance(code, str) and code in COVERAGE_REGISTRY else None
    structure = coverage.get("limit_structure")
    safe_structure = (
        structure if structure in {"csl", "split", "per_occurrence", "aggregate"} else None
    )
    raw_limits = coverage.get("limits")
    safe_limits: dict[str, int] = {}
    if isinstance(raw_limits, dict):
        for key in _SAFE_LIABILITY_LIMIT_KEYS:
            value = raw_limits.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                safe_limits[key] = value
    else:
        for key in _SAFE_LIABILITY_LIMIT_KEYS:
            value = coverage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                safe_limits[key] = value
    return {
        "coverage_code": safe_code,
        "limit_structure": safe_structure,
        "limits": safe_limits,
    }


def apply_auto_liability_rules(coverages, policy_type, *, audit: dict[str, Any] | None = None):
    """Enforce CSL supremacy while recording conflicting split BI/PD evidence."""
    if not has_capability(policy_type, AUTO_LIABILITY_RULES):
        return []

    auto_liabs = [c for c in coverages if _is_primary_auto_liability_row(c)]
    csl_rows = [c for c in auto_liabs if _is_primary_csl_row(c)]
    conflicting_rows = [c for c in auto_liabs if _is_primary_split_or_pd_row(c)]

    if not (csl_rows and conflicting_rows):
        return []

    logger.info("Refactor: Pruning Split limits in favor of CSL.")
    conflict_record = {
        "reason": "csl_and_split_conflict",
        "retained_codes": sorted(
            {
                row["coverage_code"]
                if isinstance(row.get("coverage_code"), str)
                and row["coverage_code"] in COVERAGE_REGISTRY
                else "auto_liability:csl"
                for row in csl_rows
            }
        ),
        "conflicting_codes": sorted(
            {
                row["coverage_code"]
                if isinstance(row.get("coverage_code"), str)
                and row["coverage_code"] in COVERAGE_REGISTRY
                else "auto_liability:split"
                for row in conflicting_rows
            }
        ),
        "pruned_count": len(conflicting_rows),
        "pruned_rows": [_safe_liability_row_summary(row) for row in conflicting_rows],
    }
    if isinstance(audit, dict):
        conflicts = audit.setdefault("liability_conflicts", [])
        if conflict_record not in conflicts:
            conflicts.append(conflict_record)

    coverages[:] = [
        c
        for c in coverages
        if not (_is_primary_auto_liability_row(c) and _is_primary_split_or_pd_row(c))
    ]
    return [conflict_record]


def compute_summaries(final):
    """Derive coverage presence flags only — limits live on coverages[] as integers."""
    covs = final["coverages"]

    for c in covs:
        if c.get("family") in ("uninsured_motorist", "underinsured_motorist") and c.get(
            "is_stacked"
        ):
            eff = effective_stacked_um_limit(c)
            if eff is not None:
                final["policy"]["um_stacked_effective_limit"] = str(eff)
                break

    final["policy"]["has_auto_liability"] = any(
        c.get("family") == CoverageFamily.AUTO_LIABILITY
        and c.get("coverage_code") not in NON_TRUCKING_CODES
        for c in covs
    )
    final["policy"]["has_non_trucking_liability"] = any(
        c.get("family") == CoverageFamily.NON_TRUCKING_LIABILITY
        or c.get("coverage_code") in NON_TRUCKING_CODES
        for c in covs
    )
    final["policy"]["has_general_liability"] = any(
        c.get("family") == "general_liability" for c in covs
    )
    final["policy"]["has_full_collision"] = any(c.get("family") == "physical_damage" for c in covs)


def _coi_summary_policy_row_count(final: dict) -> int:
    coi = final.get("coi_summary")
    if not isinstance(coi, dict):
        return 0
    policies = coi.get("policies")
    if not isinstance(policies, list):
        return 0
    return len(policies)


def _should_synthesize_flat_coverages(policy_data_source: str, final: dict) -> bool:
    """Synthesize flat→coverages for full_policy and single-policy coi_summary only."""
    if policy_data_source != "coi_summary":
        return True
    return _coi_summary_policy_row_count(final) <= 1


def _append_synthesized_coverages(final: dict, policy_type: str) -> None:
    synthesized = synthesize_missing_coverages(
        existing=final["coverages"],
        flat=final["policy"],
        policy_type=policy_type,
    )
    for entry in synthesized:
        src = entry.pop("_backfill_source", None)
        final["coverages"].append(entry)
        final["extraction_audit"].setdefault("backfilled_coverages", []).append(
            {
                "coverage_code": entry.get("coverage_code"),
                "source": src,
            }
        )


def _enrich_all_coverages(final: dict) -> None:
    final["coverages"] = [
        enrich_coverage_from_registry(c, row_index=index) if isinstance(c, dict) else c
        for index, c in enumerate(final["coverages"])
    ]


def _validate_final_coverages(final: dict, policy_type: str) -> None:
    """Apply the same ontology/product gate to every final coverage source."""
    accepted: list[dict] = []
    rejected = final.setdefault("extraction_audit", {}).setdefault("rejected_coverages", [])
    for index, coverage in enumerate(final.get("coverages") or []):
        if not isinstance(coverage, dict):
            rejected.append({"coverage_code": None, "reason": "malformed_coverage_row"})
            continue
        row = enrich_coverage_from_registry(coverage, row_index=index)
        code = row.get("coverage_code")
        if not code:
            rejected.append({"coverage_code": None, "reason": "missing_coverage_code"})
            continue
        if not is_coverage_allowed_for_policy_type(code, policy_type):
            rejected.append(
                {
                    "coverage_code": code,
                    "reason": f"not_allowed_for_policy_type:{policy_type}",
                }
            )
            continue
        is_valid, reason = validate_coverage(row)
        if not is_valid:
            rejected.append(
                {
                    "coverage_code": code,
                    "reason": f"final_coverage_invalid:{reason}",
                }
            )
            continue
        accepted.append(row)
    final["coverages"] = accepted


def _collect_observe_only_quality_flags(
    final: dict[str, Any],
    base_flags: list[str],
    malformed_rows: list[dict[str, Any]],
) -> tuple[list[str], dict[str, Any]]:
    """Collect privacy-safe observe-only structural and VIN quality flags."""
    flags = list(base_flags)
    policy = final.get("policy") if isinstance(final.get("policy"), dict) else {}
    if not is_present(policy.get("carrier_name")):
        _append_unique(flags, "missing_carrier")
    if not final.get("coverages"):
        _append_unique(flags, "empty_coverages")
    if _coi_summary_policy_row_count(final) > 1:
        _append_unique(flags, "multiple_policies")
    if malformed_rows:
        _append_unique(flags, "malformed_extraction_row")
    if (final.get("extraction_audit") or {}).get("liability_conflicts"):
        _append_unique(flags, "conflicting_liability_limits")

    vin_quality = observe_vin_quality_flags(final)
    for vin_flag in vin_quality["flags"]:
        _append_unique(flags, vin_flag)
    return flags, vin_quality


def assemble_extraction_result(ctx: ExtractionContext, processor: PdfProcessor) -> dict:
    quality_flags: list[str] = list(ctx.usage_metadata.get("schema_quality_flags") or [])
    malformed_rows: list[dict[str, Any]] = list(ctx.usage_metadata.get("malformed_rows") or [])

    raw_comp = ctx.extracted_data.get("compliance")
    comp = dict(raw_comp) if isinstance(raw_comp, dict) else {}
    raw_pol = ctx.extracted_data.get("policy")
    if raw_pol is not None and not isinstance(raw_pol, dict):
        _append_unique(quality_flags, "invalid_section_type:policy")
        pol_decl: dict[str, Any] = {}
    else:
        pol_decl = raw_pol if isinstance(raw_pol, dict) else {}
    for k in ("mcs90_noted", "motor_carrier_id", "dot_number", "drive_other_car_note"):
        v = pol_decl.get(k)
        if v and not comp.get(k):
            comp = {**comp, k: v}

    drivers = _sanitize_drivers(
        ctx.extracted_data.get("drivers", []), malformed_rows, quality_flags
    )
    final: dict[str, Any] = {
        "policy": pol_decl,
        "compliance": comp,
        "coverages": [],
        "vehicles": [],
        "drivers": drivers,
        "audits": {},
        "classification": ctx.classification,
        "page_dimensions": processor.get_dimensions(),
        "extraction_audit": {
            "errors": list(ctx.errors),
            "rejected_coverages": [],
            "classification_warnings": list(ctx.classification_warnings),
        },
    }
    coi_summary = _sanitize_coi_summary(ctx.extracted_data.get("coi_summary"), malformed_rows)
    if coi_summary is not None:
        final["coi_summary"] = coi_summary
    product_data = ctx.extracted_data.get("product_data")
    if isinstance(product_data, Mapping) and product_data:
        final["product_data"] = copy.deepcopy(dict(product_data))
    if ctx.user_selected_policy_type:
        final["extraction_audit"]["user_selected_policy_type"] = ctx.user_selected_policy_type
    if ctx.user_selected_document_type:
        final["extraction_audit"]["user_selected_document_type"] = ctx.user_selected_document_type
    if ctx.usage_metadata.get("classifier_disagreements"):
        final["extraction_audit"]["classifier_disagreements"] = copy.deepcopy(
            list(ctx.usage_metadata["classifier_disagreements"])
        )
    if ctx.usage_metadata.get("classifier_finish_reason"):
        final["extraction_audit"]["classifier_finish_reason"] = str(
            ctx.usage_metadata["classifier_finish_reason"]
        )
    if ctx.usage_metadata.get("multiple_policies_detected"):
        final["extraction_audit"]["multiple_policies_detected"] = copy.deepcopy(
            ctx.usage_metadata["multiple_policies_detected"]
        )

    final["vehicles"] = _sanitize_vehicles(
        ctx.extracted_data.get("vehicles", []), malformed_rows, quality_flags
    )

    raw_covs_value = ctx.extracted_data.get("coverages", [])
    if raw_covs_value is None:
        raw_covs: list[dict[str, Any]] = []
    elif not isinstance(raw_covs_value, list):
        _append_unique(quality_flags, "invalid_section_type:coverages")
        if not _has_malformed_entry(
            malformed_rows, section="coverages", reason="invalid_section_type"
        ):
            malformed_rows.append(
                {"section": "coverages", "index": 0, "reason": "invalid_section_type"}
            )
        raw_covs = []
    else:
        raw_covs = _normalize_coverage_rows_safely(raw_covs_value, malformed_rows)

    raw_covs, liab_notes = merge_autoliability_split_rows(raw_covs)
    for ln in liab_notes:
        final["extraction_audit"].setdefault("liability_normalization", []).append(ln)
    cflags, cnotes = apply_commercial_auto_audits(final["vehicles"], ctx.policy_type)
    if cflags:
        final["extraction_audit"]["commercial_flags"] = cflags
    for note in cnotes:
        final["extraction_audit"].setdefault("ontology_notes", []).append(note)

    for index, c in enumerate(raw_covs):
        try:
            c = enrich_coverage_from_registry(c, row_index=index)
            code = c.get("coverage_code")
            supplied_limits = {
                key for key, value in (c.get("limits") or {}).items() if value is not None
            }
            if code in {"UM_BI", "UIM_BI"} and supplied_limits == {"combined_single_limit"}:
                code = c["coverage_code"] = code.replace("_BI", "_CSL")
                c["display_name"] = COVERAGE_REGISTRY[code]["display_name"]
                final["extraction_audit"].setdefault("ontology_notes", []).append(
                    f"Aligned {code} code with its explicit combined single limit."
                )
            elif code in {"UM_CSL", "UIM_CSL"} and is_amountless_statutory_row(c):
                # No combined single limit is printed, only statutory wording: the row
                # names the UM/UIM benefit, so it is not a CSL. Nothing is invented.
                code = c["coverage_code"] = code.replace("_CSL", "_BI")
                c["display_name"] = COVERAGE_REGISTRY[code]["display_name"]
                c["limits"] = {}
                final["extraction_audit"].setdefault("ontology_notes", []).append(
                    f"Aligned {code} code with its statutory limit wording; no combined single limit is printed."
                )
            registry = COVERAGE_REGISTRY.get(code)
            # NTL, Bobtail and Unladen used to sit in the auto_liability family.
            # Realign only that legacy label; any other family mismatch still fails.
            if (
                registry
                and code in NON_TRUCKING_CODES
                and c.get("family") == CoverageFamily.AUTO_LIABILITY
            ):
                c["family"] = registry["family"]
                final["extraction_audit"].setdefault("ontology_notes", []).append(
                    f"Aligned {code} family with its registry entry."
                )
            allowed_structures = (
                set(registry.get("allowed_limit_structures") or [registry["limit_structure"]])
                if registry
                else set()
            )
            if (
                registry
                and supplied_limits.issubset(registry["allowed_limits"])
                and c.get("limit_structure") not in allowed_structures
            ):
                c["limit_structure"] = registry["limit_structure"]
                final["extraction_audit"].setdefault("ontology_notes", []).append(
                    f"Aligned {code} limit structure with its registry entry."
                )
            if not code:
                final["extraction_audit"]["rejected_coverages"].append(
                    {"coverage_code": None, "reason": "missing_coverage_code"}
                )
                continue

            if not is_coverage_allowed_for_policy_type(code, ctx.policy_type):
                final["extraction_audit"]["rejected_coverages"].append(
                    {
                        "coverage_code": code,
                        "reason": f"not_allowed_for_policy_type:{ctx.policy_type}",
                    }
                )
                continue
            is_valid, msg = validate_coverage(c)
            if is_valid:
                final["coverages"].append(c)
            else:
                final["extraction_audit"]["rejected_coverages"].append(
                    {"coverage_code": code, "reason": msg}
                )
        except (TypeError, ValueError, KeyError, AttributeError):
            malformed_rows.append(
                {"section": "coverages", "index": index, "reason": "unparseable_row"}
            )

    apply_auto_liability_rules(final["coverages"], ctx.policy_type, audit=final["extraction_audit"])
    if ctx.usage_metadata.get("policy_data_source") != "coi_summary":
        compute_summaries(final)

    policy_data_source = ctx.usage_metadata.get("policy_data_source") or "full_policy"

    apply_legacy_repairs(
        final,
        processor,
        policy_type=ctx.policy_type,
        document_type=ctx.classification.get("document_type") or "unknown",
        policy_data_source=policy_data_source,
    )

    # Safety net: when the LLM under-reports `coverages[]` but flat policy
    # fields are populated (own LLM output OR derived by compute_summaries),
    # synthesize the missing entries so review screen, DB, and COI all see
    # the same data. Multi-policy coi_summary (2+ rows) still skips because
    # one shared coverages[] cannot be attributed across policies; save-time
    # per-policy backfill owns that path. Single-policy memos synthesize.
    if _should_synthesize_flat_coverages(policy_data_source, final):
        _append_synthesized_coverages(final, ctx.policy_type)

    # Compatibility repairs and flat synthesis append rows after the provider
    # loop.  Re-run the same ontology/product validation before final output.
    apply_auto_liability_rules(final["coverages"], ctx.policy_type, audit=final["extraction_audit"])
    _validate_final_coverages(final, ctx.policy_type)
    _enrich_all_coverages(final)

    enrich_statutory_policy_display(final)

    assign_sole_vehicle(final["coverages"], final["vehicles"])
    apply_derived_limit_display(final["policy"], final["coverages"], policy_type=ctx.policy_type)

    final["audits"]["premium"] = audit_premium_vs_fleet(
        premium_str=final["policy"].get("premium"),
        vehicle_count=len(final["vehicles"]),
        policy_type=ctx.policy_type,
    )

    if malformed_rows:
        final["extraction_audit"]["malformed_rows"] = malformed_rows

    observed_flags, vin_quality = _collect_observe_only_quality_flags(
        final, quality_flags, malformed_rows
    )
    if observed_flags:
        final["extraction_audit"]["quality_flags"] = observed_flags
        ctx.usage_metadata["quality_flags"] = list(observed_flags)
    if vin_quality["flags"]:
        final["extraction_audit"]["vin_quality"] = {
            "checked_count": vin_quality["checked_count"],
            "check_digit_mismatch_count": vin_quality["check_digit_mismatch_count"],
            "check_digit_mismatch_entities": vin_quality["check_digit_mismatch_entities"],
            "synthetic_repeating_count": vin_quality["synthetic_repeating_count"],
            "synthetic_repeating_entities": vin_quality["synthetic_repeating_entities"],
        }

    return final
