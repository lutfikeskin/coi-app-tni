"""Build the product registry from catalog families and product manifests.

``build_registry`` refuses to build, with ``RegistryConflictError``, when the
catalog and the manifests disagree. Each message names the module (or both
modules) that caused the conflict, so the fix starts in the right file.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from policyextract.catalog.types import (
    CoverageDefinition,
    LimitShape,
    ProductManifest,
    parse_semver,
)
from policyextract.registry.capabilities import CAPABILITY_FLAGS

_HOOK_REF_RE = re.compile(r"^policyextract(?:\.[A-Za-z_][A-Za-z0-9_]*)+:[A-Za-z_][A-Za-z0-9_]*$")

FamilySource = tuple[str, Sequence[CoverageDefinition]]
ManifestSource = tuple[str, Sequence[ProductManifest]]


class RegistryConflictError(ValueError):
    """The catalog or the manifests disagree; ``modules`` names the sources."""

    def __init__(self, message: str, *modules: str) -> None:
        self.modules = tuple(modules)
        super().__init__(message)


@dataclass(frozen=True)
class ProductRegistry:
    """Catalog definitions and product manifests that passed every check.

    ``definitions`` are in legacy registry order; ``manifests`` keep the order the
    manifest sources were given in, which is the product order of the generated
    views.
    """

    catalog_version: str
    definitions: tuple[CoverageDefinition, ...]
    definition_modules: dict[str, str]
    manifests: tuple[ProductManifest, ...]
    manifest_modules: dict[str, str]

    def definition(self, code: str) -> CoverageDefinition | None:
        for definition in self.definitions:
            if definition.code == code:
                return definition
        return None

    def manifest(self, product_id: str) -> ProductManifest | None:
        for manifest in self.manifests:
            if manifest.product_id == product_id:
                return manifest
        return None

    def enabled_product_ids(self) -> tuple[str, ...]:
        return tuple(m.product_id for m in self.manifests if m.status == "enabled")


def _normalized_alias(alias: str) -> str:
    return " ".join(alias.lower().split())


def shape_widening(base: LimitShape, override: LimitShape) -> list[str]:
    """Return how ``override`` would accept more than ``base``; empty when it narrows."""
    reasons = []
    extra_structures = set(override.accepted_structures) - set(base.accepted_structures)
    if extra_structures:
        reasons.append(f"adds structures {sorted(extra_structures)}")
    base_kinds = {term.kind for term in base.terms}
    extra_terms = {term.kind for term in override.terms} - base_kinds
    if extra_terms:
        reasons.append(f"adds limit terms {sorted(extra_terms)}")
    dropped_required = {term.kind for term in base.required} - {
        term.kind for term in override.required
    }
    if dropped_required:
        reasons.append(f"makes required terms optional {sorted(dropped_required)}")
    if base.deductible_required and not override.deductible_required:
        reasons.append("drops the required deductible")
    if override.descriptor_allowed and not base.descriptor_allowed:
        reasons.append("allows a limit descriptor")
    return reasons


def _check_definitions(
    families: Iterable[FamilySource],
) -> tuple[dict[str, CoverageDefinition], dict[str, str]]:
    definitions: dict[str, CoverageDefinition] = {}
    modules: dict[str, str] = {}
    index_owners: dict[tuple[str, int], str] = {}
    alias_owners: dict[str, tuple[str, str]] = {}
    for module, family_definitions in families:
        for definition in family_definitions:
            code = definition.code
            if code in definitions:
                other = modules[code]
                same = definitions[code] == definition
                detail = "twice" if same else "differently"
                raise RegistryConflictError(
                    f"coverage code {code} is defined {detail} in {other} and {module}",
                    other,
                    module,
                )
            definitions[code] = definition
            modules[code] = module

            has_vocabulary = definition.legacy_vocabulary_index is not None
            vocabulary_fields = (
                definition.prompt_aliases
                or definition.audit_patterns is not None
                or definition.candidate_patterns is not None
                or definition.requires_limit is not None
            )
            if vocabulary_fields and not has_vocabulary:
                raise RegistryConflictError(
                    f"coverage code {code} in {module} has vocabulary data but no "
                    "legacy_vocabulary_index, so the vocabulary view would drop it",
                    module,
                )
            if bool(definition.normalization_aliases) != (
                definition.legacy_alias_index is not None
            ):
                raise RegistryConflictError(
                    f"coverage code {code} in {module} must set normalization_aliases "
                    "and legacy_alias_index together",
                    module,
                )
            for view, index in (
                ("registry", definition.legacy_registry_index),
                ("vocabulary", definition.legacy_vocabulary_index),
                ("alias", definition.legacy_alias_index),
            ):
                if index is None:
                    continue
                owner = index_owners.get((view, index))
                if owner is not None:
                    raise RegistryConflictError(
                        f"legacy {view} index {index} is used by {owner} in "
                        f"{modules[owner]} and by {code} in {module}",
                        modules[owner],
                        module,
                    )
                index_owners[(view, index)] = code

            for alias in (*definition.prompt_aliases, *definition.normalization_aliases):
                key = _normalized_alias(alias)
                owner_code, owner_module = alias_owners.setdefault(key, (code, module))
                if owner_code != code:
                    raise RegistryConflictError(
                        f"alias {alias!r} resolves to {owner_code} in {owner_module} "
                        f"and to {code} in {module}",
                        owner_module,
                        module,
                    )
    return definitions, modules


def _check_manifest(
    manifest: ProductManifest,
    module: str,
    definitions: dict[str, CoverageDefinition],
    definition_modules: dict[str, str],
    families: frozenset[str],
    alias_targets: dict[str, tuple[str, str]],
) -> None:
    """Check one manifest against the catalog.

    ``alias_targets`` maps each normalized alias to its (code, module): the
    catalog's aliases, then every product alias of the manifests checked before
    this one. This manifest's product aliases are added to it, so a product alias
    that another product already sends to a different code is refused.
    """
    product = manifest.product_id
    try:
        parse_semver(manifest.version)
    except ValueError as error:
        raise RegistryConflictError(f"{product} in {module}: {error}", module) from None
    if manifest.status == "enabled" and not manifest.validators:
        raise RegistryConflictError(
            f"{product} in {module} is enabled but declares no validators", module
        )
    for hook in (*manifest.validators, manifest.verifier):
        if hook is not None and not _HOOK_REF_RE.match(hook):
            raise RegistryConflictError(
                f"{product} in {module}: hook reference {hook!r} is not "
                "'policyextract.module:attribute'",
                module,
            )
    unknown_flags = sorted(set(manifest.capabilities) - CAPABILITY_FLAGS)
    if unknown_flags:
        raise RegistryConflictError(
            f"{product} in {module} lists capability flags {unknown_flags}, which "
            "policyextract.registry.capabilities does not define",
            module,
        )
    if manifest.status == "enabled" and manifest.schema_family is not None:
        raise RegistryConflictError(
            f"{product} in {module} is enabled and names schema family "
            f"{manifest.schema_family!r}; an enabled product owns its schema",
            module,
        )

    seen: set[str] = set()
    for usage in manifest.usages():
        definition = definitions.get(usage.code)
        if definition is None:
            raise RegistryConflictError(
                f"{product} in {module} uses coverage code {usage.code}, "
                "which no catalog family module defines",
                module,
            )
        if usage.code in seen:
            raise RegistryConflictError(
                f"{product} in {module} uses coverage code {usage.code} twice", module
            )
        seen.add(usage.code)
        family_module = definition_modules[usage.code]
        outside = [level for level in usage.levels if level not in definition.default_levels]
        if outside:
            raise RegistryConflictError(
                f"{product} in {module} attaches {usage.code} at {outside}, outside the "
                f"levels defined in {family_module}",
                module,
                family_module,
            )
        if usage.shape_override is not None:
            widening = shape_widening(definition.shape, usage.shape_override)
            if widening:
                raise RegistryConflictError(
                    f"{product} in {module} widens the shape of {usage.code} defined in "
                    f"{family_module}: {'; '.join(widening)}",
                    module,
                    family_module,
                )
        for alias in usage.product_aliases:
            key = _normalized_alias(alias)
            target_code, target_module = alias_targets.setdefault(key, (usage.code, module))
            if target_code != usage.code:
                raise RegistryConflictError(
                    f"alias {alias!r} of {product} in {module} resolves to {usage.code}, "
                    f"but to {target_code} in {target_module}",
                    target_module,
                    module,
                )

    constraint = manifest.legacy_constraint
    if constraint is not None:
        unknown_families = [f for f in constraint.allowed_families if f not in families]
        unknown_codes = [c for c in constraint.forbidden_codes or () if c not in definitions]
        if unknown_families or unknown_codes:
            raise RegistryConflictError(
                f"{product} in {module}: legacy constraint names unknown families "
                f"{unknown_families} or codes {unknown_codes}",
                module,
            )
    if manifest.lines:
        admitted = {
            code
            for code, definition in definitions.items()
            if constraint is None
            or (
                definition.family in constraint.allowed_families
                and code not in (constraint.forbidden_codes or ())
            )
        }
        if seen != admitted:
            raise RegistryConflictError(
                f"{product} in {module}: coverage usages differ from the codes its legacy "
                f"constraint admits (missing {sorted(admitted - seen)}, extra "
                f"{sorted(seen - admitted)})",
                module,
            )

    listed: set[str] = set()
    for code in manifest.legacy_vocabulary_codes:
        definition = definitions.get(code)
        if definition is None or definition.legacy_vocabulary_index is None or code in listed:
            raise RegistryConflictError(
                f"{product} in {module}: vocabulary listing names {code}, which is unknown, "
                "has no vocabulary entry, or is listed twice",
                module,
            )
        listed.add(code)

    explicit = manifest.unconstrained_vocabulary_codes
    if explicit is None:
        return
    if constraint is not None:
        raise RegistryConflictError(
            f"{product} in {module} has a legacy constraint and an unconstrained "
            "vocabulary listing; the constraint decides its vocabulary",
            module,
        )
    allowed: set[str] = set()
    for code in explicit:
        definition = definitions.get(code)
        if definition is None or definition.legacy_vocabulary_index is None or code in allowed:
            raise RegistryConflictError(
                f"{product} in {module}: unconstrained vocabulary listing names {code}, "
                "which is unknown, has no vocabulary entry, or is listed twice",
                module,
            )
        allowed.add(code)
    # A code whose vocabulary entry names this product is always in its slice, so
    # the explicit listing must name it too.
    missing = [code for code in manifest.legacy_vocabulary_codes if code not in allowed]
    if missing:
        raise RegistryConflictError(
            f"{product} in {module}: unconstrained vocabulary listing leaves out "
            f"{missing}, which its vocabulary listing names",
            module,
        )


def build_registry(
    families: Iterable[FamilySource],
    manifests: Iterable[ManifestSource],
    *,
    catalog_version: str,
) -> ProductRegistry:
    """Check the catalog and the manifests together and return the registry."""
    try:
        parse_semver(catalog_version)
    except ValueError as error:
        raise RegistryConflictError(f"catalog version: {error}", "policyextract.catalog") from None
    definitions, definition_modules = _check_definitions(families)
    family_values = frozenset(definition.family for definition in definitions.values())
    # Catalog aliases first; product aliases are added manifest by manifest and
    # stay, so two products cannot send one alias to different codes.
    alias_targets: dict[str, tuple[str, str]] = {}
    for definition in definitions.values():
        for alias in (*definition.prompt_aliases, *definition.normalization_aliases):
            alias_targets[_normalized_alias(alias)] = (
                definition.code,
                definition_modules[definition.code],
            )

    ordered_manifests: list[ProductManifest] = []
    manifest_modules: dict[str, str] = {}
    for module, module_manifests in manifests:
        for manifest in module_manifests:
            other = manifest_modules.get(manifest.product_id)
            if other is not None:
                raise RegistryConflictError(
                    f"product {manifest.product_id} is declared in {other} and {module}",
                    other,
                    module,
                )
            _check_manifest(
                manifest, module, definitions, definition_modules, family_values, alias_targets
            )
            manifest_modules[manifest.product_id] = module
            ordered_manifests.append(manifest)

    enabled = {m.product_id for m in ordered_manifests if m.status == "enabled"}
    for manifest in ordered_manifests:
        family = manifest.schema_family
        if family is not None and family not in enabled:
            module = manifest_modules[manifest.product_id]
            raise RegistryConflictError(
                f"{manifest.product_id} in {module} names schema family {family!r}, "
                "which is not an enabled product",
                module,
            )

    ordered = tuple(sorted(definitions.values(), key=lambda d: d.legacy_registry_index))
    return ProductRegistry(
        catalog_version=catalog_version,
        definitions=ordered,
        definition_modules=definition_modules,
        manifests=tuple(ordered_manifests),
        manifest_modules=manifest_modules,
    )


def require_schema_families(registry: ProductRegistry) -> ProductRegistry:
    """Refuse a legacy stub without a schema family, or no unscoped manifest.

    Every legacy stub's policy type is sent a full-policy schema, and a policy type
    no manifest names is sent the unscoped one's, so the default registry needs
    both. Run on the default registry only: a registry built for a test may hold
    stubs that are never sent a schema.
    """
    from policyextract.registry.capabilities import UNSCOPED_POLICY_TYPE

    for manifest in registry.manifests:
        if manifest.status != "enabled" and manifest.schema_family is None:
            module = registry.manifest_modules[manifest.product_id]
            raise RegistryConflictError(
                f"{manifest.product_id} in {module} is a legacy stub without a schema family",
                module,
            )
    if registry.manifest(UNSCOPED_POLICY_TYPE) is None:
        raise RegistryConflictError(
            f"no manifest declares the unscoped policy type {UNSCOPED_POLICY_TYPE!r}",
            "policyextract.registry",
        )
    return registry
