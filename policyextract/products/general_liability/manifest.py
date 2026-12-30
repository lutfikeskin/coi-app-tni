"""General Liability manifest: which catalog codes the product uses, as data."""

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

PRODUCT_ID = "general_liability"

_CODES = (
    "MED_PAY",
    "GL_OCCURRENCE",
    "GL_AGGREGATE",
    "GL_PRODUCTS_COMP_OPS",
    "GL_PERSONAL_ADV_INJURY",
    "GL_DAMAGE_RENTED_PREMISES",
)

MANIFEST = ProductManifest(
    product_id=PRODUCT_ID,
    version=read_version_file(__package__),
    status="enabled",
    composition="monoline",
    lines=(
        LineUsage(
            line_id="general_liability",
            lines_kind="commercial",
            risk_units=(AttachLevel.POLICY,),
            coverages=tuple(CoverageUsage(code=code) for code in _CODES),
        ),
    ),
    capabilities=frozenset(
        {
            "coi_general_liability_line",
            "gl_backfill",
            "gl_flat_limit_repair",
        }
    ),
    validators=("policyextract.products.general_liability.validators:validate_general_liability",),
    legacy_constraint=LegacyConstraint(
        allowed_families=(
            CoverageFamily.GENERAL_LIABILITY,
            CoverageFamily.MEDICAL_PAYMENTS,
        ),
    ),
    legacy_vocabulary_codes=_CODES,
)

MANIFESTS = (MANIFEST,)
