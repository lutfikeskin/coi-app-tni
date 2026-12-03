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
  unknown listing;
- each type lists the capability flags (``policyextract.registry.capabilities``)
  whose product-id sets named it before Milestone 3d Phase 3, and names
  commercial_auto as its schema family: every policy type without a product
  module is sent the Commercial Auto full-policy schema and prompt output
  contract (confidence fields, Non-Trucking guidance, compliance block and output
  keys), with its own scope block.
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
# Every policy type without a product module is sent this product's full-policy
# schema and prompt output contract.
_SCHEMA_FAMILY = "commercial_auto"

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
        capabilities=frozenset(
            {"coi_general_liability_line", "gl_backfill", "gl_flat_limit_repair"}
        ),
        schema_family=_SCHEMA_FAMILY,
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
        capabilities=frozenset({"gl_backfill", "gl_flat_limit_repair"}),
        schema_family=_SCHEMA_FAMILY,
        composition="package",
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_GENERAL_LIABILITY_VOCABULARY),
    ),
    ProductManifest(
        product_id="commercial_package",
        version=VERSION,
        status="legacy_stub",
        capabilities=frozenset(
            {
                "gl_backfill",
                "gl_flat_limit_repair",
                "memo_cargo_reefer",
                "memo_physical_damage",
                "premium_fleet_audit",
            }
        ),
        schema_family=_SCHEMA_FAMILY,
        composition="package",
        legacy_vocabulary_codes=_GENERAL_LIABILITY_VOCABULARY,
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_GENERAL_LIABILITY_VOCABULARY),
    ),
    ProductManifest(
        product_id="umbrella",
        version=VERSION,
        status="legacy_stub",
        schema_family=_SCHEMA_FAMILY,
        composition="monoline",
        unconstrained_vocabulary_codes=_UNSCOPED_VOCABULARY,
    ),
    ProductManifest(
        product_id="motor_truck_cargo",
        version=VERSION,
        status="legacy_stub",
        schema_family=_SCHEMA_FAMILY,
        composition="monoline",
        legacy_vocabulary_codes=_CARGO_VOCABULARY,
        unconstrained_vocabulary_codes=(*_UNSCOPED_VOCABULARY, *_CARGO_VOCABULARY),
    ),
    ProductManifest(
        product_id="unknown",
        version=VERSION,
        status="legacy_stub",
        schema_family=_SCHEMA_FAMILY,
        composition="monoline",
        unconstrained_vocabulary_codes=_UNSCOPED_VOCABULARY,
    ),
)
