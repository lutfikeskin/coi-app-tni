"""Canonicalize extraction payloads for assembly output and accuracy comparison.

The VIN binding lives in policyextract.pipeline.canonical.
"""

from __future__ import annotations

import copy

from policyextract.ontology.limits import apply_derived_limit_display
from policyextract.pipeline.canonical import bind_single_vehicle_coverage_vins

__all__ = ["canonicalize_extraction_payload"]


def canonicalize_extraction_payload(payload: dict) -> dict:
    """Return a deep copy with VIN binding and derived flat limit display."""
    canonical = copy.deepcopy(payload)
    coverages = canonical.get("coverages") or []
    vehicles = canonical.get("vehicles") or []
    policy = canonical.setdefault("policy", {})

    bind_single_vehicle_coverage_vins(coverages, vehicles)
    apply_derived_limit_display(policy, coverages)
    return canonical
