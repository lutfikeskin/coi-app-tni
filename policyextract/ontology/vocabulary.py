"""Extraction wording metadata for canonical coverage codes.

This module is intentionally adjacent to, not part of, coverage validation.
`core.coverage_ontology` remains the canonical code/limit contract; this file
only describes compact prompt aliases and deterministic text-audit patterns.
The data lives in the shared catalog (``policyextract.catalog``); this module
holds the generated view and its lookups.
"""

from __future__ import annotations

from policyextract.ontology.registry import COVERAGE_REGISTRY, POLICY_TYPE_CONSTRAINTS
from policyextract.registry import default_registry
from policyextract.registry.legacy_views import (
    UNSCOPED_POLICY_TYPE,
    build_auto_policy_types,
    build_extraction_vocabulary,
    build_unconstrained_vocabulary_codes,
)

# Generated from the catalog and the product manifests (vocabulary data on each
# catalog definition, ``policy_types`` from each manifest's vocabulary listing).
AUTO_POLICY_TYPES = build_auto_policy_types(default_registry())

COVERAGE_EXTRACTION_VOCABULARY: dict[str, dict] = build_extraction_vocabulary(default_registry())

# The vocabulary codes of each policy type without a constraint (the legacy stubs
# and the unscoped "unknown"), listed in the stub manifests. Listing a code in a
# product's manifest does not change them; a policy type no manifest names
# carries the unscoped listing.
_UNCONSTRAINED_VOCABULARY_CODES: dict[str, frozenset[str]] = build_unconstrained_vocabulary_codes(
    default_registry()
)


def _allowed_for_policy_type(coverage_code: str, policy_type: str) -> bool:
    policy_types = COVERAGE_EXTRACTION_VOCABULARY.get(coverage_code, {}).get("policy_types")
    if policy_types and policy_type in policy_types:
        return True
    constraints = POLICY_TYPE_CONSTRAINTS.get(policy_type)
    if not constraints:
        listing = _UNCONSTRAINED_VOCABULARY_CODES.get(policy_type)
        if listing is None:
            listing = _UNCONSTRAINED_VOCABULARY_CODES[UNSCOPED_POLICY_TYPE]
        return coverage_code in listing
    reg = COVERAGE_REGISTRY.get(coverage_code)
    if not reg:
        return False
    if reg["family"] not in constraints.get("allowed_families", []):
        return False
    return coverage_code not in constraints.get("forbidden_codes", [])


def get_coverage_vocabulary_for_policy_type(policy_type: str) -> dict[str, dict]:
    """Return extraction vocabulary entries relevant to one policy type."""
    policy_type = policy_type or "unknown"
    return {
        code: dict(entry)
        for code, entry in COVERAGE_EXTRACTION_VOCABULARY.items()
        if code in COVERAGE_REGISTRY and _allowed_for_policy_type(code, policy_type)
    }


def prompt_aliases_for_code(coverage_code: str, policy_type: str) -> list[str]:
    """Return compact aliases safe to include in the minified prompt registry."""
    entry = get_coverage_vocabulary_for_policy_type(policy_type).get(coverage_code) or {}
    aliases = entry.get("prompt_aliases") or []
    return [str(alias) for alias in aliases if alias]


def candidate_patterns_for_code(coverage_code: str, policy_type: str) -> dict[str, str]:
    """Return deterministic extraction patterns for local text candidates."""
    entry = get_coverage_vocabulary_for_policy_type(policy_type).get(coverage_code) or {}
    patterns = entry.get("candidate_patterns") or {}
    return {str(name): str(pattern) for name, pattern in patterns.items() if name and pattern}
