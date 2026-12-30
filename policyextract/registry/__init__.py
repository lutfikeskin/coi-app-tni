"""Product registry: the shared catalog plus the product manifests.

``default_registry()`` builds the registry once from every catalog family and
every product manifest (enabled products first, in today's product order, then
the legacy stubs). ``legacy_views`` generates today's coverage structures from it.
"""

from __future__ import annotations

from functools import lru_cache

from policyextract.registry.builder import (
    ProductRegistry,
    RegistryConflictError,
    build_registry,
    require_schema_families,
)

__all__ = [
    "ProductRegistry",
    "RegistryConflictError",
    "build_registry",
    "default_manifest_sources",
    "default_registry",
]


def default_manifest_sources():
    """Return ``(module name, manifests)`` for every product manifest module."""
    from policyextract.products.commercial_auto import manifest as commercial_auto
    from policyextract.products.general_liability import manifest as general_liability
    from policyextract.products.legacy_stubs import manifest as legacy_stubs
    from policyextract.products.personal_auto import manifest as personal_auto

    modules = (personal_auto, commercial_auto, general_liability, legacy_stubs)
    return tuple((module.__name__, module.MANIFESTS) for module in modules)


@lru_cache(maxsize=1)
def default_registry() -> ProductRegistry:
    from policyextract.catalog import CATALOG_VERSION, iter_families

    return require_schema_families(
        build_registry(
            iter_families(),
            default_manifest_sources(),
            catalog_version=CATALOG_VERSION,
        )
    )
