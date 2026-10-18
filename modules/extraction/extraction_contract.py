"""Compatibility import for extraction contract constants.

The canonical implementation lives in ``core.extraction_contract`` so
application services can use it without importing the extraction package.
"""

from core.extraction_contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    ExtractionModelConfig,
    extraction_contract_fingerprint,
    get_extraction_config,
    static_carrier_hints_digest,
)

__all__ = [
    "EXTRACTION_CONTRACT_VERSION",
    "EXTRACTION_MODEL",
    "ROUTING_MODEL",
    "THINKING_LEVEL",
    "ExtractionModelConfig",
    "extraction_contract_fingerprint",
    "get_extraction_config",
    "static_carrier_hints_digest",
]
