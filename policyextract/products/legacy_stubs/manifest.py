"""Manifests of the legacy stubs, as data.

These are the classifier policy types without a product module. They are never
product profiles and are not extractable products; they only carry today's
coverage behaviour so the generated views stay identical:

- general_liability keeps its family constraint (general liability and medical
  payments);
- bop, commercial_package, umbrella, motor_truck_cargo and unknown have no
  constraint, so every code stays allowed (default allow, now named here);
- the vocabulary listings (codes whose ``policy_types`` named the type) are kept
  for general_liability, bop, commercial_package and motor_truck_cargo.
"""

from __future__ import annotations

from policyextract.catalog.types import (
    CoverageFamily,
    LegacyConstraint,
    ProductManifest,
    read_version_file,
)

VERSION = read_version_file(__package__)

_GENERAL_LIABILITY_VOCABULARY = (
    "MED_PAY",
    "GL_OCCURRENCE",
    "GL_AGGREGATE",
    "GL_PRODUCTS_COMP_OPS",
)

MANIFESTS = (
    ProductManifest(
        product_id="general_liability",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
        legacy_constraint=LegacyConstraint(
            allowed_families=(
                CoverageFamily.GENERAL_LIABILITY,
                CoverageFamily.MEDICAL_PAYMENTS,
            ),
        ),
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
    ),
    ProductManifest(
        product_id="bop",
        version=VERSION,
        status="legacy_stub",
        composition="package",
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
    ),
    ProductManifest(
        product_id="commercial_package",
        version=VERSION,
        status="legacy_stub",
        composition="package",
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
    ),
    ProductManifest(
        product_id="umbrella",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
    ),
    ProductManifest(
        product_id="motor_truck_cargo",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
        legacy_vocabulary_codes=("CARGO_LEGAL_LIAB", "CARGO_REEFER"),
    ),
    ProductManifest(
        product_id="unknown",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
    ),
)
