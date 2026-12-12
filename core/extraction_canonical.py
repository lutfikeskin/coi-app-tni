"""Canonicalize extraction payloads for assembly output and accuracy comparison."""

from __future__ import annotations

import copy

from policyextract.ontology.limits import apply_derived_limit_display

__all__ = ["canonicalize_extraction_payload"]


def canonicalize_extraction_payload(payload: dict) -> dict:
    """Return a deep copy with derived displays, preserving missing vehicle references."""
    canonical = copy.deepcopy(payload)
    coverages = canonical.get("coverages") or []
    policy = canonical.setdefault("policy", {})

    apply_derived_limit_display(policy, coverages)
    return canonical
