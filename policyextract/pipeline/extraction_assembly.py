"""Build validated extraction payload returned to callers."""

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

from .canonical import bind_single_vehicle_coverage_vins
from .coverage_backfill import synthesize_missing_coverages
from .extraction_response import clean_coverage_zeros
from .extraction_types import ExtractionContext
from .legacy_repairs import apply_legacy_repairs


def apply_auto_liability_rules(coverages, policy_type):
    """Enforces CSL Supremacy and other checks."""
    if not has_capability(policy_type, AUTO_LIABILITY_RULES):
        return

    auto_liabs = [c for c in coverages if c.get("family") == "auto_liability"]
    has_csl = any(c.get("limit_structure") == "csl" for c in auto_liabs)
    has_split = any(c.get("limit_structure") == "split" for c in auto_liabs)

    if has_csl and has_split:
        logger.info("Refactor: Pruning Split limits in favor of CSL.")
        coverages[:] = [
            c
            for c in coverages
            if not (c.get("family") == "auto_liability" and c.get("limit_structure") == "split")
        ]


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
        enrich_coverage_from_registry(c) if isinstance(c, dict) else c for c in final["coverages"]
    ]


def _validate_final_coverages(final: dict, policy_type: str) -> None:
    """Apply the same ontology/product gate to every final coverage source."""
    accepted: list[dict] = []
    rejected = final.setdefault("extraction_audit", {}).setdefault("rejected_coverages", [])
    for coverage in final.get("coverages") or []:
        if not isinstance(coverage, dict):
            rejected.append({"coverage_code": None, "reason": "malformed_coverage_row"})
            continue
        row = enrich_coverage_from_registry(coverage)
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
        final["extraction_audit"]["user_selected_policy_type"] = ctx.user_selected_policy_type
    if ctx.user_selected_document_type:
        final["extraction_audit"]["user_selected_document_type"] = ctx.user_selected_document_type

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
            skip_nhtsa=True,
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
    raw_covs = normalize_extracted_coverages(raw_covs)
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

    apply_auto_liability_rules(final["coverages"], ctx.policy_type)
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
    apply_auto_liability_rules(final["coverages"], ctx.policy_type)
    _validate_final_coverages(final, ctx.policy_type)
    _enrich_all_coverages(final)

    enrich_statutory_policy_display(final)

    bind_single_vehicle_coverage_vins(final["coverages"], final["vehicles"])
    apply_derived_limit_display(final["policy"], final["coverages"])

    final["audits"]["premium"] = audit_premium_vs_fleet(
        premium_str=final["policy"].get("premium"),
        vehicle_count=len(final["vehicles"]),
        policy_type=ctx.policy_type,
    )

    return final
