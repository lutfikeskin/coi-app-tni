"""Capability flags: what shared code asks about a policy type instead of its name.

A product manifest lists its flags in ``ProductManifest.capabilities`` (plain
strings from ``CAPABILITY_FLAGS``; ``build_registry`` refuses any other) and names
the product whose full-policy schema it is sent in ``schema_family``. Shared code
calls ``has_capability(policy_type, FLAG)`` where it used to compare the policy
type with a set of product ids; each flag's holders are exactly the ids that set
held (Milestone 3d Phase 3, recorded in tests/products/test_capabilities.py).

A policy type no manifest names holds no flag, as it was in none of those sets.
Its schema family is the unscoped policy type's, which is what it was sent.

This module names no product and imports the registry only when asked, so the
builder can read ``CAPABILITY_FLAGS`` without a cycle.
"""

from __future__ import annotations

# Auto liability: prune split limits when a CSL row is present.
AUTO_LIABILITY_RULES = "auto_liability_rules"
# The full-policy documents carry a vehicle schedule: the local-text coverage
# candidates (UM/UIM, rental, physical damage) bound to its vehicles apply.
VEHICLE_SCHEDULE = "vehicle_schedule"
# The classified policy type counts as an auto line in a COI summary.
COI_AUTO_LINE = "coi_auto_line"
# The classified policy type counts as a general liability line in a COI summary.
COI_GENERAL_LIABILITY_LINE = "coi_general_liability_line"
# Covered auto symbol 1 is expected; for other types it adds a classification note.
COVERED_AUTO_SYMBOLS = "covered_auto_symbols"
# General liability rows are backfilled from the flat policy limits.
GL_BACKFILL = "gl_backfill"
# General liability rows are backfilled only when flat GL limits were extracted.
GL_BACKFILL_FROM_FLAT_LIMITS = "gl_backfill_from_flat_limits"
# Explicit CGL section limits are read from the local text as flat repairs.
GL_FLAT_LIMIT_REPAIR = "gl_flat_limit_repair"
# Memorandum COI summaries get the cargo and reefer repairs.
MEMO_CARGO_REEFER = "memo_cargo_reefer"
# Memorandum COI summaries get the physical damage repairs.
MEMO_PHYSICAL_DAMAGE = "memo_physical_damage"
# The premium is checked against the fleet size.
PREMIUM_FLEET_AUDIT = "premium_fleet_audit"

CAPABILITY_FLAGS: frozenset[str] = frozenset(
    {
        AUTO_LIABILITY_RULES,
        VEHICLE_SCHEDULE,
        COI_AUTO_LINE,
        COI_GENERAL_LIABILITY_LINE,
        COVERED_AUTO_SYMBOLS,
        GL_BACKFILL,
        GL_BACKFILL_FROM_FLAT_LIMITS,
        GL_FLAT_LIMIT_REPAIR,
        MEMO_CARGO_REEFER,
        MEMO_PHYSICAL_DAMAGE,
        PREMIUM_FLEET_AUDIT,
    }
)

# The policy type of an unscoped run; a policy type no manifest names is sent what
# this one is sent.
UNSCOPED_POLICY_TYPE = "unknown"


def _registry(registry=None):
    if registry is not None:
        return registry
    from policyextract.registry import default_registry

    return default_registry()


def _known_flag(flag: str) -> str:
    if flag not in CAPABILITY_FLAGS:
        raise KeyError(f"unknown capability flag {flag!r}")
    return flag


def capability_holders(flag: str, registry=None) -> frozenset[str]:
    """The product ids whose manifest lists ``flag``."""
    _known_flag(flag)
    return frozenset(
        manifest.product_id
        for manifest in _registry(registry).manifests
        if flag in manifest.capabilities
    )


def has_capability(policy_type: object, flag: str, registry=None) -> bool:
    """Whether the manifest named ``policy_type`` lists ``flag``.

    Anything that is not a string, ``None`` included, holds no flag, as it was in
    none of the product-id sets the flags replace.
    """
    return isinstance(policy_type, str) and policy_type in capability_holders(flag, registry)


def capabilities_of(policy_type: object, registry=None) -> frozenset[str]:
    """Every flag the manifest named ``policy_type`` lists; empty for no manifest."""
    if not isinstance(policy_type, str):
        return frozenset()
    manifest = _registry(registry).manifest(policy_type)
    return frozenset() if manifest is None else frozenset(manifest.capabilities)


def schema_family(policy_type: object, registry=None) -> str:
    """The enabled product whose full-policy schema and output contract the type uses.

    An enabled product is its own family. A legacy stub names its family in its
    manifest. A policy type no manifest names (``None`` included) uses the
    unscoped policy type's family.
    """
    registry = _registry(registry)
    manifest = registry.manifest(policy_type) if isinstance(policy_type, str) else None
    if manifest is None:
        manifest = registry.manifest(UNSCOPED_POLICY_TYPE)
    if manifest.status == "enabled":
        return manifest.product_id
    return manifest.schema_family


def lines_kinds(policy_type: object, registry=None) -> frozenset[str]:
    """The ``lines_kind`` values of the product's lines; empty for a type without lines."""
    if not isinstance(policy_type, str):
        return frozenset()
    manifest = _registry(registry).manifest(policy_type)
    if manifest is None:
        return frozenset()
    return frozenset(line.lines_kind for line in manifest.lines)
