"""Commercial Auto manifest: which catalog codes the product uses, as data.

Transcribed from today's structures without a change in meaning: the family
constraint (``COMMERCIAL_AUTO_ALLOWED_FAMILIES``, order kept), the vocabulary
listing (codes whose ``policy_types`` named commercial_auto) and one auto line
holding every code the constraint admits, general liability and cargo included
(whether those become separate lines is open question 3 of the design note).
Hooks are references, resolved by the product profile and the contract tests.
"""

from __future__ import annotations

from policyextract.catalog.types import (
    AttachLevel,
    CoverageFamily,
    CoverageUsage,
    LegacyConstraint,
    LineUsage,
    ProductManifest,
    read_version_file,
)

PRODUCT_ID = "commercial_auto"

_CODES = (
    "NTL",
    "BOBTAIL_LIAB",
    "UNLADEN_LIAB",
    "AUTO_LIAB_CSL",
    "AUTO_LIAB_BI",
    "AUTO_LIAB_PD",
    "MI_PPI",
    "UM_BI",
    "UM_CSL",
    "UM_PD",
    "UIM_BI",
    "UIM_CSL",
    "UIM_PD",
    "APD",
    "COMP",
    "COLL",
    "GAP",
    "TRAILER_INTERCHANGE_COMP",
    "TRAILER_INTERCHANGE_COLL",
    "COLL_WAIVER",
    "TOWING_STORAGE",
    "RENTAL",
    "TOWING",
    "MED_PAY",
    "PIP",
    "HIRED_AUTO",
    "NON_OWNED_AUTO",
    "GL_OCCURRENCE",
    "GL_AGGREGATE",
    "GL_PRODUCTS_COMP_OPS",
    "GL_PERSONAL_ADV_INJURY",
    "GL_DAMAGE_RENTED_PREMISES",
    "CARGO_LEGAL_LIAB",
    "CARGO_REEFER",
)

MANIFEST = ProductManifest(
    product_id=PRODUCT_ID,
    version=read_version_file(__package__),
    status="enabled",
    composition="monoline",
    lines=(
        LineUsage(
            line_id="auto",
            lines_kind="commercial",
            risk_units=(AttachLevel.VEHICLE,),
            coverages=tuple(CoverageUsage(code=code) for code in _CODES),
        ),
    ),
    # Capability flags (policyextract.registry.capabilities): the product-id sets
    # shared code tested before Milestone 3d Phase 3 that named commercial_auto.
    capabilities=frozenset(
        {
            "auto_liability_rules",
            "vehicle_schedule",
            "coi_auto_line",
            "covered_auto_symbols",
            "gl_backfill_from_flat_limits",
            "gl_flat_limit_repair",
            "memo_cargo_reefer",
            "memo_physical_damage",
            "premium_fleet_audit",
        }
    ),
    validators=("policyextract.products.commercial_auto.validators:validate_commercial_auto",),
    verifier=(
        "policyextract.products.commercial_auto.verification:build_targeted_verification_request"
    ),
    legacy_constraint=LegacyConstraint(
        allowed_families=(
            CoverageFamily.AUTO_LIABILITY,
            CoverageFamily.NON_TRUCKING_LIABILITY,
            CoverageFamily.UNINSURED_MOTORIST,
            CoverageFamily.UNDERINSURED_MOTORIST,
            CoverageFamily.PHYSICAL_DAMAGE,
            CoverageFamily.MEDICAL_PAYMENTS,
            CoverageFamily.PIP,
            CoverageFamily.CARGO,
            CoverageFamily.GENERAL_LIABILITY,
            CoverageFamily.OTHER,
        ),
    ),
    legacy_vocabulary_codes=(
        "NTL",
        "BOBTAIL_LIAB",
        "UNLADEN_LIAB",
        "MI_PPI",
        "UIM_PD",
        "AUTO_LIAB_CSL",
        "AUTO_LIAB_BI",
        "AUTO_LIAB_PD",
        "UM_CSL",
        "UIM_CSL",
        "RENTAL",
        "COMP",
        "COLL",
        "TOWING",
        "MED_PAY",
        "PIP",
        "CARGO_LEGAL_LIAB",
        "CARGO_REEFER",
    ),
)

MANIFESTS = (MANIFEST,)
