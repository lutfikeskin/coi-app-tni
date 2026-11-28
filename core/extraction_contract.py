"""Compatibility re-export; the implementation lives in policyextract.contract.

Remove in Milestone 9 of the extraction library ExecPlan.
"""

from policyextract.contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    extraction_contract_fingerprint,
    static_carrier_hints_digest,
)

__all__ = [
    "EXTRACTION_CONTRACT_VERSION",
    "EXTRACTION_MODEL",
    "ROUTING_MODEL",
    "THINKING_LEVEL",
    "extraction_contract_fingerprint",
    "static_carrier_hints_digest",
]
