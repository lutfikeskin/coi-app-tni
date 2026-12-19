"""Canonicalize extraction payloads for assembly output and accuracy comparison."""

from __future__ import annotations

import copy

from policyextract.ontology.limits import apply_derived_limit_display
from policyextract.pipeline.canonical import assign_sole_vehicle

__all__ = ["canonicalize_extraction_payload"]


def canonicalize_extraction_payload(payload: dict) -> dict:
    """Return a deep copy with the sole vehicle assigned and derived displays."""
    canonical = copy.deepcopy(payload)
    coverages = canonical.get("coverages") or []
    policy = canonical.setdefault("policy", {})

    assign_sole_vehicle(coverages, canonical.get("vehicles") or [])
    apply_derived_limit_display(policy, coverages)
    return canonical
