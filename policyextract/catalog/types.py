"""Typed building blocks of the shared coverage catalog and of product manifests.

The catalog defines each coverage code once (``CoverageDefinition``). A product
selects and constrains catalog codes in its manifest (``ProductManifest``,
``LineUsage``, ``CoverageUsage``). ``policyextract.registry`` builds a registry
from both and generates the legacy structures (``COVERAGE_REGISTRY``,
``POLICY_TYPE_CONSTRAINTS``, the extraction vocabulary, the alias map) from it.

Fields named ``legacy_*`` carry today's values exactly, quirks included, so the
generated structures equal the hand-written ones they replace. The typed fields
(limit terms, attach levels, concept, kind, presentation key) are recorded but
not wired into extraction yet; the manifests' capability flags and schema family
are read through ``policyextract.registry.capabilities``.

This module imports only the standard library.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from typing import Literal

# --- today's value vocabularies (plain strings, as the legacy dicts hold them) ---


class LineOfBusiness:
    AUTO = "auto"
    GENERAL_LIABILITY = "general_liability"
    PROPERTY = "property"
    WORKERS_COMP = "workers_comp"
    OTHER = "other"


class CoverageFamily:
    AUTO_LIABILITY = "auto_liability"
    NON_TRUCKING_LIABILITY = "non_trucking_liability"
    UNINSURED_MOTORIST = "uninsured_motorist"
    UNDERINSURED_MOTORIST = "underinsured_motorist"
    PHYSICAL_DAMAGE = "physical_damage"
    GENERAL_LIABILITY = "general_liability"
    CARGO = "cargo"
    MEDICAL_PAYMENTS = "medical_payments"
    PIP = "pip"
    OTHER = "other"


class LimitStructure:
    CSL = "csl"
    SPLIT = "split"
    PER_OCCURRENCE = "per_occurrence"
    AGGREGATE = "aggregate"
    DEDUCTIBLE_ONLY = "deductible_only"
    SCHEDULED = "scheduled"


# --- typed catalog vocabulary ---------------------------------------------------


class AttachLevel(StrEnum):
    """Where a coverage may sit on a policy. Recorded, not wired yet."""

    POLICY = "policy"
    LINE = "line"
    STATE = "state"
    VEHICLE = "vehicle"
    DRIVER = "driver"
    LOCATION = "location"
    BUILDING = "building"
    CLASS_CODE = "class_code"
    SCHEDULED_ITEM = "scheduled_item"


class LimitTermKind(StrEnum):
    """Closed list of limit term kinds, in our own words."""

    PER_PERSON = "per_person"
    PER_ACCIDENT = "per_accident"
    PER_OCCURRENCE = "per_occurrence"
    COMBINED_SINGLE = "combined_single_limit"
    AGGREGATE = "aggregate"
    PRODUCTS_COMPLETED_OPS_AGGREGATE = "products_completed_ops_aggregate"
    EACH_ACCIDENT = "each_accident"
    DISEASE_EACH_EMPLOYEE = "disease_each_employee"
    DISEASE_POLICY_LIMIT = "disease_policy_limit"
    PER_LOCATION = "per_location"
    PER_BUILDING = "per_building"
    PER_ITEM = "per_item"
    BLANKET = "blanket"
    STATUTORY = "statutory"
    RETENTION = "retention"


@dataclass(frozen=True, kw_only=True)
class LimitTerm:
    kind: LimitTermKind
    unit: Literal["money", "percent", "days", "count"] = "money"
    # Projection onto today's limit keys (combined_single_limit, per_person,
    # per_accident, per_occurrence, aggregate).
    legacy_key: str | None = None


@dataclass(frozen=True, kw_only=True)
class LimitShape:
    """A named limit layout.

    ``legacy_allowed_limits`` is the ordered tuple of the terms' legacy keys,
    required first, which is today's ``allowed_limits`` list. Today's registry has
    no required/optional split (``validate_coverage`` only checks that present
    keys are allowed), so the transcribed shapes keep every term optional.
    """

    name: str
    legacy_structure: str
    required: tuple[LimitTerm, ...] = ()
    optional: tuple[LimitTerm, ...] = ()
    # None: the legacy entry has no ``allowed_limit_structures`` key.
    legacy_allowed_structures: tuple[str, ...] | None = None
    descriptor_allowed: bool = True
    deductible_required: bool = False
    rules: tuple[str, ...] = ()

    @property
    def terms(self) -> tuple[LimitTerm, ...]:
        return (*self.required, *self.optional)

    @property
    def legacy_allowed_limits(self) -> tuple[str, ...]:
        return tuple(term.legacy_key for term in self.terms if term.legacy_key)

    @property
    def accepted_structures(self) -> tuple[str, ...]:
        """Structures ``validate_coverage`` accepts for this shape."""
        return self.legacy_allowed_structures or (self.legacy_structure,)


@dataclass(frozen=True, kw_only=True)
class CoverageDefinition:
    """One catalog code. Codes are immutable once released; deprecate, never delete.

    Aliases are kept per source so each generated view reproduces its source
    exactly: ``prompt_aliases`` feed the extraction vocabulary (and the prompt
    registry), ``normalization_aliases`` feed the normalization alias map.

    The ``legacy_*_index`` fields fix the position of the code in each generated
    view, because those views are dumped without sorting and request digests
    depend on their order. ``legacy_vocabulary_index`` is None for a code without
    a vocabulary entry; ``legacy_alias_index`` is None for a code without
    normalization aliases.
    """

    code: str
    family: str
    display_name: str
    shape: LimitShape
    line_tag: str
    legacy_registry_index: int
    # Groups shape variants of one concept (for example a split and a CSL form).
    # Empty until open question 2 of the design note (shape-variant merges) is
    # decided.
    concept: str = ""
    kind: Literal["coverage", "discount", "surcharge", "fee", "exclusion", "condition"] = "coverage"
    prompt_aliases: tuple[str, ...] = ()
    normalization_aliases: tuple[str, ...] = ()
    # None: the vocabulary entry has no ``audit_patterns`` key.
    audit_patterns: tuple[str, ...] | None = None
    # Named patterns, in order. None: no ``candidate_patterns`` key.
    candidate_patterns: tuple[tuple[str, str], ...] | None = None
    # None: the vocabulary entry has no ``requires_limit`` key.
    requires_limit: bool | None = None
    default_levels: tuple[AttachLevel, ...] = (AttachLevel.POLICY,)
    superseded_by: str | None = None
    presentation_key: str = ""
    legacy_vocabulary_index: int | None = None
    legacy_alias_index: int | None = None


# --- product manifests -------------------------------------------------------------

# A hook is referenced as "policyextract.module.path:attribute", never as a
# callable: a manifest is data, and importing hooks from it would create the
# registry -> manifest -> validators -> ontology.registry -> registry cycle.
HookRef = str


@dataclass(frozen=True, kw_only=True)
class CoverageUsage:
    """A product's binding to a catalog code."""

    code: str
    levels: tuple[AttachLevel, ...] = (AttachLevel.POLICY,)
    # May narrow the catalog shape, never widen it.
    shape_override: LimitShape | None = None
    product_aliases: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class LineUsage:
    line_id: str
    lines_kind: Literal["personal", "commercial"]
    risk_units: tuple[AttachLevel, ...]
    coverages: tuple[CoverageUsage, ...]


@dataclass(frozen=True, kw_only=True)
class LegacyConstraint:
    """Today's family-level product constraint, kept verbatim.

    ``forbidden_codes`` None means the legacy constraint has no
    ``forbidden_codes`` key.
    """

    allowed_families: tuple[str, ...]
    forbidden_codes: tuple[str, ...] | None = None

    def as_legacy_dict(self) -> dict:
        constraint: dict = {"allowed_families": list(self.allowed_families)}
        if self.forbidden_codes is not None:
            constraint["forbidden_codes"] = list(self.forbidden_codes)
        return constraint


@dataclass(frozen=True, kw_only=True)
class ProductManifest:
    """What a product selects from the catalog, plus references to its hooks.

    ``legacy_constraint`` is today's ``POLICY_TYPE_CONSTRAINTS`` entry (None for a
    product that has none and so allows every code). ``legacy_vocabulary_codes``
    is today's explicit vocabulary listing (``policy_types``), a membership source
    independent of the family constraint.

    ``unconstrained_vocabulary_codes`` is set only on a manifest without a
    ``legacy_constraint``: every vocabulary code the policy type's vocabulary
    slice (and so its prompt registry and candidate patterns) carries, listed
    explicitly instead of following what the other manifests list. None on a
    manifest with a constraint, whose family constraint decides instead.

    ``capabilities`` are flag names from ``policyextract.registry.capabilities``
    that shared code tests instead of product ids. ``schema_family`` is set only
    on a legacy stub: the enabled product whose full-policy schema and prompt
    output contract the stub's policy type is sent (an enabled product is its
    own family).
    """

    product_id: str
    version: str
    status: Literal["enabled", "legacy_stub"]
    composition: Literal["monoline", "package", "bundle"]
    lines: tuple[LineUsage, ...] = ()
    capabilities: frozenset[str] = frozenset()
    validators: tuple[HookRef, ...] = ()
    verifier: HookRef | None = None
    naic_toi_hint: str | None = None
    legacy_constraint: LegacyConstraint | None = None
    legacy_vocabulary_codes: tuple[str, ...] = ()
    unconstrained_vocabulary_codes: tuple[str, ...] | None = None
    schema_family: str | None = None

    def usages(self) -> tuple[CoverageUsage, ...]:
        return tuple(usage for line in self.lines for usage in line.coverages)


# --- versions ----------------------------------------------------------------------

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse_semver(text: str) -> tuple[int, int, int]:
    """Parse ``MAJOR.MINOR.PATCH``; refuse anything else."""
    match = _SEMVER_RE.match(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {text!r}")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def read_version_file(package: str) -> str:
    """Read and check the ``VERSION`` file packaged next to a product module."""
    text = files(package).joinpath("VERSION").read_text(encoding="utf-8").strip()
    parse_semver(text)
    return text
