"""Personal Auto manifest: which catalog codes the product uses, as data.

Transcribed from today's structures without a change in meaning: the family
constraint and its forbidden cargo codes (redundant today, since cargo is not an
allowed family, but kept verbatim), the vocabulary listing (codes whose
``policy_types`` named personal_auto) and one auto line holding every code the
constraint admits. The validator is today's, which stays in
``policyextract.validation`` and is referenced from this package's ``validators``.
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

PRODUCT_ID = "personal_auto"

_CODES = (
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
)

MANIFEST = ProductManifest(
    product_id=PRODUCT_ID,
    version=read_version_file(__package__),
    status="enabled",
    composition="monoline",
    lines=(
        LineUsage(
            line_id="auto",
            lines_kind="personal",
            risk_units=(AttachLevel.VEHICLE, AttachLevel.DRIVER),
            coverages=tuple(CoverageUsage(code=code) for code in _CODES),
        ),
    ),
    # Capability flags (policyextract.registry.capabilities): the product-id sets
    # shared code tested before Milestone 3d Phase 3 that named personal_auto.
    capabilities=frozenset(
        {"auto_liability_rules", "vehicle_schedule", "coi_auto_line", "memo_physical_damage"}
    ),
    validators=("policyextract.products.personal_auto.validators:validate_personal_auto",),
    legacy_constraint=LegacyConstraint(
        allowed_families=(
            CoverageFamily.AUTO_LIABILITY,
            CoverageFamily.UNINSURED_MOTORIST,
            CoverageFamily.UNDERINSURED_MOTORIST,
            CoverageFamily.PHYSICAL_DAMAGE,
            CoverageFamily.MEDICAL_PAYMENTS,
            CoverageFamily.PIP,
            CoverageFamily.OTHER,
        ),
        forbidden_codes=("CARGO_LEGAL_LIAB", "CARGO_REEFER"),
    ),
    legacy_vocabulary_codes=(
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
    ),
)

MANIFESTS = (MANIFEST,)
