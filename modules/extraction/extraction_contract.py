"""Compatibility import for extraction contract constants.

The canonical implementation lives in ``core.extraction_contract`` so
application services can use it without importing the extraction package.
"""

from core.extraction_contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    EXTRACTION_PROVIDER,
    ROUTING_MODEL,
    THINKING_LEVEL,
    extraction_contract_fingerprint,
    static_carrier_hints_digest,
)

__all__ = [
    "EXTRACTION_CONTRACT_VERSION",
    "EXTRACTION_MODEL",
    "EXTRACTION_PROVIDER",
    "ROUTING_MODEL",
    "THINKING_LEVEL",
    "extraction_contract_fingerprint",
    "static_carrier_hints_digest",
]
