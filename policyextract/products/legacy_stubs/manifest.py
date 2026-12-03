"""Manifests of the legacy stubs, as data.

These are the classifier policy types without a product module. They are never
product profiles and are not extractable products; they only carry today's
coverage behaviour so the generated views stay identical:

- general_liability keeps its family constraint (general liability and medical
  payments);
- bop, commercial_package, umbrella, motor_truck_cargo and unknown have no
  constraint, so every code stays allowed by ``is_coverage_allowed_for_policy_type``;
- the vocabulary listings (codes whose ``policy_types`` named the type) are kept
  for general_liability, bop, commercial_package and motor_truck_cargo;
- the types without a constraint list every vocabulary code they carry
  (``unconstrained_vocabulary_codes``), frozen to the Milestone 3d Phase 2 output.
  They replace the rule that allowed a code there while no product listed it, so
  listing a code in a product's manifest no longer changes these types; adding a
  code to them is an edit here. A policy type no manifest names carries the
  unknown listing.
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
_CARGO_VOCABULARY = ("CARGO_LEGAL_LIAB", "CARGO_REEFER")

# The vocabulary codes no manifest listed at the end of Milestone 3d Phase 2, which
# every type without a constraint carried. In legacy vocabulary order.
_UNSCOPED_VOCABULARY = (
    "APD",
    "GAP",
    "TRAILER_INTERCHANGE_COMP",
    "TRAILER_INTERCHANGE_COLL",
    "COLL_WAIVER",
    "TOWING_STORAGE",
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
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_GENERAL_LIABILITY_VOCABULARY),
    ),
    ProductManifest(
        product_id="commercial_package",
        version=VERSION,
        status="legacy_stub",
        composition="package",
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_GENERAL_LIABILITY_VOCABULARY),
    ),
    ProductManifest(
        product_id="umbrella",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
        unconstrained_vocabulary_codes=_UNSCOPED_VOCABULARY,
    ),
    ProductManifest(
        product_id="motor_truck_cargo",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
        legacy_vocabulary_codes=_CARGO_VOCABULARY,
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_CARGO_VOCABULARY),
    ),
    ProductManifest(
        product_id="unknown",
        version=VERSION,
        status="legacy_stub",
        composition="monoline",
        unconstrained_vocabulary_codes=_UNSCOPED_VOCABULARY,
    ),
)
