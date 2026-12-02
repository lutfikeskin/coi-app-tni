"""Coverage registry views and coverage summaries.

``COVERAGE_REGISTRY`` and ``POLICY_TYPE_CONSTRAINTS`` are generated from the
shared catalog (``policyextract.catalog``) and the product manifests by
``policyextract.registry.legacy_views``; edit those, not the views. The views are
plain dicts equal to the hand-written ones they replace, order included.
"""

from policyextract.catalog.types import CoverageFamily, LimitStructure, LineOfBusiness
from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT
from policyextract.registry import default_registry
from policyextract.registry.legacy_views import (
    build_coverage_registry,
    build_policy_type_constraints,
)

NON_TRUCKING_CODES = frozenset({"NTL", "BOBTAIL_LIAB", "UNLADEN_LIAB"})

# Constraints on what families/codes are valid for specific policy classifications.
# commercial_auto is a compatibility alias to the product-module constraint, which
# is built from the same Commercial Auto manifest; the view checks they are equal.
POLICY_TYPE_CONSTRAINTS = build_policy_type_constraints(
    default_registry(),
    reuse={"commercial_auto": COMMERCIAL_AUTO_CONSTRAINT},
)

# The Canonical Registry
COVERAGE_REGISTRY = build_coverage_registry(default_registry())


def validate_coverage(cov_data):
    """
    STRICT VALIDATION: Enforces Registry Parity.
    Returns (True, None) or (False, ErrorMessage).
    """
    code = cov_data.get("coverage_code")
    if not code or code not in COVERAGE_REGISTRY:
        return False, f"Unknown Code: {code}"

    reg = COVERAGE_REGISTRY[code]

    # 1. Enforce Family Parity
    if cov_data.get("family") != reg["family"]:
        return False, f"{code}: Family mismatch. Registry requires {reg['family']}"

    # 2. Enforce Limit Structure Parity
    allowed_structures = set(reg.get("allowed_limit_structures") or [reg["limit_structure"]])
    if cov_data.get("limit_structure") not in allowed_structures:
        return False, f"{code}: Structure mismatch. Registry requires {reg['limit_structure']}"

    # 3. Enforce Allowed Keys (Limits ⊆ Registry.allowed)
    limits = cov_data.get("limits", {}) or {}
    present_keys = {k for k, v in limits.items() if v is not None}
    allowed = set(reg.get("allowed_limits", []))

    forbidden = present_keys - allowed
    if forbidden:
        return False, f"{code}: Forbidden limit keys {forbidden}. Allowed: {allowed}"

    # 4. Strict Deductible Enforcement for Physical Damage
    if reg["limit_structure"] == LimitStructure.DEDUCTIBLE_ONLY:
        ded = cov_data.get("deductible")
        if ded is None:
            # Missing and an explicit zero deductible have different meanings.
            return False, f"{code}: Deductible is required for {LimitStructure.DEDUCTIBLE_ONLY}"

    return True, None


def is_coverage_allowed_for_policy_type(coverage_code, policy_type):
    """
    Cross-checks if a coverage code belongs in the classified policy type.
    """
    constraints = POLICY_TYPE_CONSTRAINTS.get(policy_type)
    if not constraints:
        return True  # Default to allow if policy type not in constraints

    reg = COVERAGE_REGISTRY.get(coverage_code)
    if not reg:
        return False

    if reg["family"] not in constraints["allowed_families"]:
        return False

    return coverage_code not in constraints.get("forbidden_codes", [])


def summarize_auto_liability(coverages):
    """
    RETURNS RAW STRUCTURED DATA, NOT STRINGS.
    Decouples Data Logic from Presentation.

    Non-Trucking / Bobtail / Unladen Liability coverages are strictly excluded
    so they never populate Primary Commercial Auto Liability.
    """
    auto_liab_coverages = [
        c
        for c in coverages
        if c.get("family") == CoverageFamily.AUTO_LIABILITY
        and c.get("coverage_code") not in NON_TRUCKING_CODES
        and COVERAGE_REGISTRY.get(c.get("coverage_code"), {}).get("line_of_business")
        == LineOfBusiness.AUTO
    ]

    # --- DETERMINISTIC PRIORITY (Enterprise Safe) ---
    # Priority 1: Explicit CSL
    # Priority 2: Split BI + PD

    # 1. Check for CSL
    csl_cov = next(
        (c for c in auto_liab_coverages if c.get("coverage_code") == "AUTO_LIAB_CSL"), None
    )
    if csl_cov:
        val = csl_cov.get("limits", {}).get("combined_single_limit")
        if val:
            return {"type": "csl", "value": int(val)}

    # 2. Check for Split
    bi_cov = next(
        (c for c in auto_liab_coverages if c.get("coverage_code") == "AUTO_LIAB_BI"), None
    )
    pd_cov = next(
        (c for c in auto_liab_coverages if c.get("coverage_code") == "AUTO_LIAB_PD"), None
    )

    if bi_cov:
        return {
            "type": "split",
            "bi_person": bi_cov.get("limits", {}).get("per_person"),
            "bi_accident": bi_cov.get("limits", {}).get("per_accident"),
            "pd_accident": pd_cov.get("limits", {}).get("per_occurrence") if pd_cov else None,
        }

    return None


def summarize_non_trucking_liability(coverages):
    """
    Summarize Non-Trucking / Bobtail / Unladen Liability coverages separately
    from Primary Commercial Auto Liability.

    Returns raw structured data or None when no limit is present.
    """
    ntl_coverages = [
        c
        for c in (coverages or [])
        if isinstance(c, dict)
        and (
            c.get("family") == CoverageFamily.NON_TRUCKING_LIABILITY
            or c.get("coverage_code") in NON_TRUCKING_CODES
        )
    ]
    if not ntl_coverages:
        return None

    def _best_for_key(limit_key: str):
        matches = [
            (c, (c.get("limits") or {}).get(limit_key))
            for c in ntl_coverages
            if (c.get("limits") or {}).get(limit_key) is not None
        ]
        if not matches:
            return None
        return max(matches, key=lambda pair: int(pair[1]))

    for limit_key, limit_type in (
        ("combined_single_limit", "csl"),
        ("per_occurrence", "per_occurrence"),
        ("aggregate", "aggregate"),
    ):
        best = _best_for_key(limit_key)
        if best:
            cov, val = best
            code = cov.get("coverage_code") or "NTL"
            agg = (cov.get("limits") or {}).get("aggregate")
            display_name = (
                (COVERAGE_REGISTRY.get(code) or {}).get("display_name")
                or cov.get("display_name")
                or "Non-Trucking Liability"
            )
            return {
                "type": limit_type,
                "value": int(val),
                "coverage_code": code,
                "display_name": display_name,
                "aggregate": int(agg) if agg is not None else None,
            }

    return None


def summarize_general_liability(coverages):
    """
    Finds the best GL Occurrence limit.
    """
    gl_coverages = [
        c
        for c in coverages
        if c.get("family") == CoverageFamily.GENERAL_LIABILITY
        and c.get("coverage_code") == "GL_OCCURRENCE"
    ]

    if not gl_coverages:
        return None

    # Pick the highest occurrence limit
    best = max(gl_coverages, key=lambda x: x.get("limits", {}).get("per_occurrence") or 0)
    val = best.get("limits", {}).get("per_occurrence")

    if val:
        return {"type": "per_occurrence", "value": int(val)}
    return None


def summarize_cargo(coverages):
    """
    Finds the best Motor Truck Cargo limit (CARGO_LEGAL_LIAB only).

    Reefer Breakdown (CARGO_REEFER) is a separate cargo-family code and must
    not collapse into the Motor Truck Cargo flat limit slot.
    """
    cargo_coverages = [c for c in coverages if c.get("coverage_code") == "CARGO_LEGAL_LIAB"]

    if not cargo_coverages:
        return None

    # Pick the highest limit
    best = max(cargo_coverages, key=lambda x: x.get("limits", {}).get("per_occurrence") or 0)
    val = best.get("limits", {}).get("per_occurrence")
    ded = best.get("deductible")

    if val:
        return {"value": int(val), "deductible": ded}
    return None


def summarize_reefer(coverages):
    """Find the best Reefer Breakdown (CARGO_REEFER) limit."""
    reefer_coverages = [c for c in coverages if c.get("coverage_code") == "CARGO_REEFER"]
    if not reefer_coverages:
        return None

    best = max(reefer_coverages, key=lambda x: x.get("limits", {}).get("per_occurrence") or 0)
    val = best.get("limits", {}).get("per_occurrence")
    ded = best.get("deductible")
    if val:
        return {"value": int(val), "deductible": ded}
    return None


def format_liability_limit(structured_data):
    """
    PRESENTATION LAYER HELPER.
    Converts structured data into the standard display format.
    """
    if not structured_data:
        return None

    if structured_data.get("type") == "csl":
        val = structured_data["value"]
        return f"{val:,} CSL"

    if structured_data.get("type") == "split":
        parts = []
        for key in ["bi_person", "bi_accident", "pd_accident"]:
            val = structured_data.get(key)
            if val:
                parts.append(str(val // 1000 if val >= 1000 else val))
        return "/".join(parts) if parts else None

    if structured_data.get("type") == "per_occurrence":
        val = structured_data["value"]
        return f"{val:,} Occ"

    if structured_data.get("type") == "aggregate":
        val = structured_data["value"]
        return f"{val:,} Agg"

    return None


def summarize_um_uim(coverages):
    """
    Summarizes Uninsured/Underinsured Motorist limits.
    Returns string directly or structured dict.
    Here we return structured for consistency, formatted later.
    """
    um_covs = [c for c in coverages if c.get("family") == CoverageFamily.UNINSURED_MOTORIST]
    uim_covs = [c for c in coverages if c.get("family") == CoverageFamily.UNDERINSURED_MOTORIST]

    if not um_covs and not uim_covs:
        return None

    def get_limit_str(cov):
        limits = cov.get("limits", {})
        if cov.get("limit_structure") == "csl":
            val = limits.get("combined_single_limit")
            return f"{val:,} CSL" if val else None
        elif cov.get("limit_structure") == "split":
            pp = limits.get("per_person")
            pa = limits.get("per_accident")

            # Shorthand fix: If limits are small (e.g. 250), assume they are in thousands
            if pp is not None and pa is not None:
                fmt_pp = pp if pp < 1000 else pp // 1000
                fmt_pa = pa if pa < 1000 else pa // 1000
                return f"{fmt_pp}/{fmt_pa}"
            elif pp is not None:
                fmt_pp = pp if pp < 1000 else pp // 1000
                return f"{fmt_pp} (BI)"
        return None

    # Priority: CSL > Split
    um_str = None
    uim_str = None

    if um_covs:
        # Prefer CSL
        csl = next((c for c in um_covs if c.get("limit_structure") == "csl"), None)
        if csl:
            um_str = get_limit_str(csl)
        else:
            # Prefer BI
            bi = (
                next((c for c in um_covs if "BI" in (c.get("coverage_code") or "")), None)
                or um_covs[0]
            )
            um_str = get_limit_str(bi)

    if uim_covs:
        csl = next((c for c in uim_covs if c.get("limit_structure") == "csl"), None)
        if csl:
            uim_str = get_limit_str(csl)
        else:
            bi = (
                next((c for c in uim_covs if "BI" in (c.get("coverage_code") or "")), None)
                or uim_covs[0]
            )
            uim_str = get_limit_str(bi)

    if um_str and uim_str:
        if um_str == uim_str:
            return f"{um_str}"  # Implies both
        else:
            return f"UM: {um_str} / UIM: {uim_str}"
    elif um_str:
        return f"UMOnly: {um_str}"
    elif uim_str:
        return f"UIMOnly: {uim_str}"

    return None


def summarize_med_pay(coverages):
    meds = [c for c in coverages if c.get("family") == CoverageFamily.MEDICAL_PAYMENTS]
    if not meds:
        return None

    # Almost always split per_person
    best = meds[0]
    val = best.get("limits", {}).get("per_person")
    if val:
        return f"{val:,}"
    descriptor = " ".join(
        str(x)
        for x in (
            best.get("limit_descriptor"),
            best.get("display_limit"),
            best.get("type"),
            best.get("display_name"),
            *(best.get("limits") or {}).values(),
        )
        if x
    ).lower()
    if "incl" in descriptor or "included" in descriptor:
        return "Included"
    return None


def summarize_pip(coverages):
    pips = [c for c in coverages if c.get("family") == CoverageFamily.PIP]
    if not pips:
        return None

    best = pips[0]
    val = best.get("limits", {}).get("combined_single_limit") or best.get("limits", {}).get(
        "per_person"
    )
    if val:
        return f"{val:,}"
    return None


def summarize_physical_damage(coverages):
    """
    Returns dict: {'comp': '500', 'coll': '1000'}
    """
    phys = [c for c in coverages if c.get("family") == CoverageFamily.PHYSICAL_DAMAGE]
    res = {}

    comp = next((c for c in phys if "COMP" in (c.get("coverage_code") or "")), None)
    if comp:
        ded = comp.get("deductible")
        if ded is not None:
            res["comp"] = f"{ded}"
        else:
            # Look for "full glass" or similar logic if we had flags, defaulting to just Exists
            res["comp"] = "Exists"

    coll = next((c for c in phys if "COLL" in (c.get("coverage_code") or "")), None)
    if coll:
        ded = coll.get("deductible")
        if ded is not None:
            res["coll"] = f"{ded}"
        else:
            res["coll"] = "Exists"

    return res if res else None
