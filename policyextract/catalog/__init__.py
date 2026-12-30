"""Shared, product-neutral coverage catalog.

Each coverage code is defined once, in one family module under ``families/``.
Products select catalog codes in their manifests; ``policyextract.registry``
builds the registry and the legacy views from both.

Catalog modules import only ``policyextract.catalog.types`` and
``policyextract.catalog.shapes``. Product ids appear only where they are also
today's family or line values (``general_liability``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from policyextract.catalog.types import CoverageDefinition

# Semantic version of the catalog content, separate from product versions.
CATALOG_VERSION = "1.1.0"


def iter_families() -> tuple[tuple[str, tuple[CoverageDefinition, ...]], ...]:
    """Return ``(module name, definitions)`` for every family module."""
    from policyextract.catalog.families import (
        auto_liability,
        cargo,
        general_liability,
        medical,
        motorist,
        non_trucking,
        other,
        physical_damage,
    )

    modules = (
        non_trucking,
        auto_liability,
        other,
        motorist,
        physical_damage,
        medical,
        general_liability,
        cargo,
    )
    return tuple((module.__name__, module.DEFINITIONS) for module in modules)
