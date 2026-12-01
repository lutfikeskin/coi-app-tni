"""Compatibility re-export; the implementation lives in `policyextract.routing`.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.routing import (
    ENDORSEMENT_FORM_RE,
    RoutingDecision,
    carrier_name_from_early_text,
    classify_policy,
    effective_extraction_goal,
    infer_document_type_hint,
    infer_policy_type_hint,
    is_unset_policy_type,
    resolve_routing,
    routing_needs_llm_classifier,
)

__all__ = [
    "ENDORSEMENT_FORM_RE",
    "RoutingDecision",
    "carrier_name_from_early_text",
    "classify_policy",
    "effective_extraction_goal",
    "infer_document_type_hint",
    "infer_policy_type_hint",
    "is_unset_policy_type",
    "resolve_routing",
    "routing_needs_llm_classifier",
]
