"""Build validated extraction payload returned to callers."""

from core.extraction_canonical import bind_single_vehicle_coverage_vins
from core.logger import logger
from core.policy_limits import apply_derived_limit_display
from core.coverage_ontology import (
    is_coverage_allowed_for_policy_type,
    validate_coverage,
)
from core.coverage_normalization import (
    apply_alias_resolution,
    apply_commercial_auto_audits,
    effective_stacked_um_limit,
    enrich_coverage_from_registry,
    enrich_statutory_policy_display,
    merge_autoliability_split_rows,
    normalize_limit_descriptors,
)
from utils.premium_audit import audit_premium_vs_fleet
from utils.vehicle_utils import refine_vehicle_type

from .extraction_types import ExtractionContext
from .extraction_response import clean_coverage_zeros
from .pdf_ops import PdfProcessor
from .coverage_backfill import synthesize_missing_coverages
from .coverage_text_candidates import (
    apply_coverage_text_candidates,
    extract_coverage_text_candidates,
)
from .gl_flat_limits import extract_general_liability_flat_limits


_GL_FLAT_REPAIR_FIELDS = (
    "gl_occurrence_limit",
    "gl_general_aggregate",
    "gl_products_completed_operations_aggregate",
)


def apply_auto_liability_rules(coverages, policy_type):
    """Enforces CSL Supremacy and other checks."""
    if policy_type not in ["personal_auto", "commercial_auto"]:
        return

    auto_liabs = [c for c in coverages if c.get("family") == "auto_liability"]
    has_csl = any(c.get("limit_structure") == "csl" for c in auto_liabs)
    has_split = any(c.get("limit_structure") == "split" for c in auto_liabs)

    if has_csl and has_split:
        logger.info("Refactor: Pruning Split limits in favor of CSL.")
        coverages[:] = [
            c
            for c in coverages
            if not (
                c.get("family") == "auto_liability"
                and c.get("limit_structure") == "split"
            )
        ]


def compute_summaries(final):
    """Derive coverage presence flags only — limits live on coverages[] as integers."""
    covs = final["coverages"]

    for c in covs:
        if (
            c.get("family") in ("uninsured_motorist", "underinsured_motorist")
            and c.get("is_stacked")
        ):
            eff = effective_stacked_um_limit(c)
            if eff is not None:
                final["policy"]["um_stacked_effective_limit"] = str(eff)
                break

    final["policy"]["has_auto_liability"] = any(
        c.get("family") == "auto_liability" for c in covs
    )
    final["policy"]["has_general_liability"] = any(
        c.get("family") == "general_liability" for c in covs
    )
    final["policy"]["has_full_collision"] = any(
        c.get("family") == "physical_damage" for c in covs
    )


def _clean_policy_number(value) -> str:
    return str(value or "").strip().lower()


def _copy_gl_repair_fields(target: dict, repairs: dict) -> None:
    for key in _GL_FLAT_REPAIR_FIELDS:
        value = repairs.get(key)
        if value and not target.get(key):
            target[key] = value
    occurrence = repairs.get("gl_occurrence_limit")
    if occurrence and not target.get("general_liability_limit"):
        target["general_liability_limit"] = occurrence
    aggregate = repairs.get("gl_general_aggregate")
    if aggregate and not target.get("general_liability_aggregate"):
        target["general_liability_aggregate"] = aggregate


def _merge_gl_repairs_into_coi_summary(final: dict, repairs: dict) -> None:
    summary = final.get("coi_summary")
    if not isinstance(summary, dict):
        return
    policies = [row for row in (summary.get("policies") or []) if isinstance(row, dict)]
    if not policies:
        return

    target_rows: list[dict] = []
    policy_number = _clean_policy_number(final.get("policy", {}).get("policy_number"))
    if policy_number:
        target_rows = [
            row
            for row in policies
            if _clean_policy_number(row.get("policy_number")) == policy_number
        ]
    if not target_rows and len(policies) == 1:
        target_rows = [policies[0]]
    if not target_rows:
        final.setdefault("extraction_audit", {}).setdefault(
            "general_liability_text_limits", []
        ).append({
            "field": "coi_summary_policy_limits",
            "status": "skipped",
            "reason": "ambiguous_policy_rows",
            "policy_row_count": len(policies),
        })
        return

    for row in target_rows:
        limits = row.get("limits")
        if not isinstance(limits, dict):
            limits = {}
            row["limits"] = limits
        _copy_gl_repair_fields(limits, repairs)


def assemble_extraction_result(ctx: ExtractionContext, processor: PdfProcessor) -> dict:
    comp = ctx.extracted_data.get("compliance") or {}
    pol_decl = ctx.extracted_data.get("policy", {}) or {}
    for k in ("mcs90_noted", "motor_carrier_id", "dot_number", "drive_other_car_note"):
        v = pol_decl.get(k)
        if v and not comp.get(k):
            comp = {**comp, k: v}
    final = {
        "policy": pol_decl,
        "compliance": comp,
        "coverages": [],
        "vehicles": [],
        "drivers": ctx.extracted_data.get("drivers", []),
        "audits": {},
        "classification": ctx.classification,
        "page_dimensions": processor.get_dimensions(),
        "extraction_audit": {
            "errors": list(ctx.errors),
            "rejected_coverages": [],
            "classification_warnings": list(ctx.classification_warnings),
        },
    }
    coi_summary = ctx.extracted_data.get("coi_summary")
    if isinstance(coi_summary, dict):
        final["coi_summary"] = coi_summary
    if ctx.user_selected_policy_type:
        final["extraction_audit"]["user_selected_policy_type"] = (
            ctx.user_selected_policy_type
        )

    raw_vehs = ctx.extracted_data.get("vehicles", [])
    if not isinstance(raw_vehs, list):
        raw_vehs = []
    for v in raw_vehs:
        refined = refine_vehicle_type(
            year=v.get("year"),
            make=v.get("make"),
            model=v.get("model"),
            vin=v.get("vin"),
            extracted_type=v.get("type"),
            extracted_chassis=v.get("chassis"),
            extracted_body=v.get("body"),
            gvw=v.get("gvw"),
        )
        v["type"] = refined["final_type"]
        v["make"] = refined["make"]
        v["model"] = refined["model"]
        v["vin"] = refined["vin"]
        v["chassis"] = refined.get("chassis") or v.get("chassis")
        v["body"] = refined.get("body") or v.get("body")
        v["gvw"] = refined.get("gvw")
        final["vehicles"].append(v)

    raw_covs = clean_coverage_zeros(ctx.extracted_data.get("coverages", []))
    if not isinstance(raw_covs, list):
        raw_covs = []
    raw_covs = apply_alias_resolution(raw_covs)
    raw_covs = normalize_limit_descriptors(raw_covs)
    raw_covs, liab_notes = merge_autoliability_split_rows(raw_covs)
    for ln in liab_notes:
        final["extraction_audit"].setdefault("liability_normalization", []).append(ln)
    cflags, cnotes = apply_commercial_auto_audits(final["vehicles"], ctx.policy_type)
    if cflags:
        final["extraction_audit"]["commercial_flags"] = cflags
    for note in cnotes:
        final["extraction_audit"].setdefault("ontology_notes", []).append(note)

    for c in raw_covs:
        c = enrich_coverage_from_registry(c)
        code = c.get("coverage_code")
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

    apply_auto_liability_rules(final["coverages"], ctx.policy_type)
    if ctx.usage_metadata.get("policy_data_source") != "coi_summary":
        compute_summaries(final)

    gl_repairs = extract_general_liability_flat_limits(
        processor,
        ctx.policy_type,
    )
    gl_audit = gl_repairs.pop("_audit", None)
    if gl_audit:
        final["extraction_audit"]["general_liability_text_limits"] = gl_audit
    if gl_repairs:
        _copy_gl_repair_fields(final["policy"], gl_repairs)
        if ctx.usage_metadata.get("policy_data_source") == "coi_summary":
            _merge_gl_repairs_into_coi_summary(final, gl_repairs)

    # Safety net: when the LLM under-reports `coverages[]` but flat policy
    # fields are populated (own LLM output OR derived by compute_summaries),
    # synthesize the missing entries so review screen, DB, and COI all see
    # the same data. Skipped for coi_summary because per-policy backfill
    # happens later in the save flow (one shared coverages[] vs many policies).
    if ctx.usage_metadata.get("policy_data_source") != "coi_summary":
        synthesized = synthesize_missing_coverages(
            existing=final["coverages"],
            flat=final["policy"],
            policy_type=ctx.policy_type,
        )
        for entry in synthesized:
            src = entry.pop("_backfill_source", None)
            final["coverages"].append(entry)
            final["extraction_audit"].setdefault(
                "backfilled_coverages", []
            ).append({
                "coverage_code": entry.get("coverage_code"),
                "source": src,
            })

    if ctx.usage_metadata.get("policy_data_source") != "coi_summary":
        candidates = extract_coverage_text_candidates(
            processor,
            ctx.policy_type,
            final["vehicles"],
        )
        apply_coverage_text_candidates(final, candidates, ctx.policy_type)

    enrich_statutory_policy_display(final)

    bind_single_vehicle_coverage_vins(final["coverages"], final["vehicles"])
    apply_derived_limit_display(final["policy"], final["coverages"])

    final["audits"]["premium"] = audit_premium_vs_fleet(
        premium_str=final["policy"].get("premium"),
        vehicle_count=len(final["vehicles"]),
        policy_type=ctx.policy_type,
    )

    return final
