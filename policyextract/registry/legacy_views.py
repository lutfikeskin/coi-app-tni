"""Generate today's coverage structures from the product registry.

Each function returns a new plain ``dict``/``list``/``tuple`` structure equal,
order and container types included, to the hand-written structure it replaces
(checked against the frozen snapshot in ``tests/catalog``). Callers own the
result; ``policyextract.ontology`` builds each view once at import.
"""

from __future__ import annotations

from collections.abc import Mapping

from policyextract.registry.builder import ProductRegistry, RegistryConflictError
from policyextract.registry.capabilities import UNSCOPED_POLICY_TYPE

AUTO_LINE_ID = "auto"


def build_coverage_registry(registry: ProductRegistry) -> dict[str, dict]:
    """``COVERAGE_REGISTRY``: code -> legacy entry, in legacy registry order."""
    view: dict[str, dict] = {}
    for definition in registry.definitions:
        shape = definition.shape
        entry: dict = {
            "display_name": definition.display_name,
            "family": definition.family,
            "line_of_business": definition.line_tag,
            "limit_structure": shape.legacy_structure,
        }
        if shape.legacy_allowed_structures is not None:
            entry["allowed_limit_structures"] = list(shape.legacy_allowed_structures)
        entry["allowed_limits"] = list(shape.legacy_allowed_limits)
        view[definition.code] = entry
    return view


def build_policy_type_constraints(
    registry: ProductRegistry,
    reuse: Mapping[str, dict] | None = None,
) -> dict[str, dict]:
    """``POLICY_TYPE_CONSTRAINTS``, in manifest order.

    ``reuse`` maps a product id to an existing constraint object to place in the
    view instead of a new one, so an alias kept for compatibility stays the same
    object. A reused object must equal the generated constraint.
    """
    reuse = dict(reuse or {})
    view: dict[str, dict] = {}
    for manifest in registry.manifests:
        if manifest.legacy_constraint is None:
            continue
        generated = manifest.legacy_constraint.as_legacy_dict()
        existing = reuse.pop(manifest.product_id, None)
        if existing is not None:
            if existing != generated:
                module = registry.manifest_modules[manifest.product_id]
                raise RegistryConflictError(
                    f"the reused {manifest.product_id} constraint differs from the one "
                    f"generated from {module}",
                    module,
                )
            generated = existing
        view[manifest.product_id] = generated
    if reuse:
        raise RegistryConflictError(
            f"reused constraints for products without one: {sorted(reuse)}",
            "policyextract.registry.legacy_views",
        )
    return view


def build_auto_policy_types(registry: ProductRegistry) -> tuple[str, ...]:
    """``AUTO_POLICY_TYPES``: enabled products with an auto line, in manifest order."""
    return tuple(
        manifest.product_id
        for manifest in registry.manifests
        if manifest.status == "enabled"
        and any(line.line_id == AUTO_LINE_ID for line in manifest.lines)
    )


def build_extraction_vocabulary(registry: ProductRegistry) -> dict[str, dict]:
    """``COVERAGE_EXTRACTION_VOCABULARY``, in legacy vocabulary order.

    ``policy_types`` lists, in manifest order, every product whose manifest lists
    the code in ``legacy_vocabulary_codes``; the key is absent when none does.
    """
    entries = sorted(
        (d for d in registry.definitions if d.legacy_vocabulary_index is not None),
        key=lambda d: d.legacy_vocabulary_index,
    )
    view: dict[str, dict] = {}
    for definition in entries:
        entry: dict = {"prompt_aliases": list(definition.prompt_aliases)}
        if definition.audit_patterns is not None:
            entry["audit_patterns"] = list(definition.audit_patterns)
        if definition.candidate_patterns is not None:
            entry["candidate_patterns"] = dict(definition.candidate_patterns)
        policy_types = tuple(
            manifest.product_id
            for manifest in registry.manifests
            if definition.code in manifest.legacy_vocabulary_codes
        )
        if policy_types:
            entry["policy_types"] = policy_types
        if definition.requires_limit is not None:
            entry["requires_limit"] = definition.requires_limit
        view[definition.code] = entry
    return view


def build_alias_map(registry: ProductRegistry) -> dict[str, str]:
    """The normalization alias map: alias text -> code, in legacy alias order."""
    entries = sorted(
        (d for d in registry.definitions if d.legacy_alias_index is not None),
        key=lambda d: d.legacy_alias_index,
    )
    return {alias: d.code for d in entries for alias in d.normalization_aliases}


def build_unconstrained_vocabulary_codes(registry: ProductRegistry) -> dict[str, frozenset[str]]:
    """The explicit vocabulary listing of every manifest without a constraint.

    Maps each such product id, in manifest order, to the set of vocabulary codes
    its slice carries. Every manifest without a legacy constraint must list them,
    and the unscoped policy type must be among them, because a policy type no
    manifest names carries the unscoped listing.
    """
    view: dict[str, frozenset[str]] = {}
    for manifest in registry.manifests:
        if manifest.legacy_constraint is not None:
            continue
        if manifest.unconstrained_vocabulary_codes is None:
            module = registry.manifest_modules[manifest.product_id]
            raise RegistryConflictError(
                f"{manifest.product_id} in {module} has no legacy constraint and no "
                "unconstrained vocabulary listing",
                module,
            )
        view[manifest.product_id] = frozenset(manifest.unconstrained_vocabulary_codes)
    if UNSCOPED_POLICY_TYPE not in view:
        raise RegistryConflictError(
            f"no manifest lists the vocabulary of the unscoped policy type "
            f"{UNSCOPED_POLICY_TYPE!r}",
            "policyextract.registry.legacy_views",
        )
    return view
