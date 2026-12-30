"""General Liability document routing metadata and policy-text hints."""

from policyextract.registry.text_hints import PolicyTextHint
from policyextract.taxonomy import DOCUMENT_TYPES

GENERAL_LIABILITY_SUPPORTED_DOCUMENT_TYPES = frozenset(
    doc_type for doc_type, meta in DOCUMENT_TYPES.items() if meta.get("extractable") is not False
)

GENERAL_LIABILITY_HINT = PolicyTextHint(
    policy_type="general_liability",
    phrase_groups=(
        (
            "general liability coverage part",
            "general liability coverage form",
            "commercial general liability",
            "cgl declarations",
        ),
    ),
)

POLICY_TEXT_HINTS: tuple[PolicyTextHint, ...] = (GENERAL_LIABILITY_HINT,)
