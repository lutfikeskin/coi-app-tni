"""Provider-independent identity for the extraction behavior contract."""

from __future__ import annotations

import hashlib
from importlib.resources import files

from policyextract import __version__

ROUTING_MODEL = "gemini-3.1-flash-lite"
EXTRACTION_MODEL = "gemini-3.1-flash-lite"
EXTRACTION_CONTRACT_VERSION = "2026.09.30.1"
THINKING_LEVEL = "minimal"
SYSTEM_INSTRUCTION = "You are an expert insurance underwriter and data extraction specialist."
DEFAULT_MAX_OUTPUT_TOKENS = 32768
LIBRARY_VERSION = __version__

_CARRIER_HINTS_RESOURCE = files("policyextract.resources").joinpath("carrier_hints.json")


def static_carrier_hints_digest() -> str:
    try:
        content = _CARRIER_HINTS_RESOURCE.read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()[:12]


def _catalog_and_product_versions() -> tuple[str, str, str, str]:
    """``(CATALOG_VERSION, "id=version,...", policy types, document types)`` of this build.

    The enabled products are sorted by id. The classifier's ``policy_type`` enum is
    hashed as it is sent, in its order: a new policy type changes the fingerprint
    whether or not it comes with an enabled product (Milestone 4, maintainer
    question 8). The classifier's ``document_type`` enum is hashed sorted, so a new
    document type changes the fingerprint and a reordering does not (Milestone 4,
    maintainer answer 3 of 2026-12-04). Both come from ``CLASSIFICATION_SCHEMA``, the
    schema the classifier is sent. Imported here, not at module level: the registry
    and the prompting package import modules that import this one.
    """
    from policyextract.catalog import CATALOG_VERSION
    from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA
    from policyextract.registry import default_registry

    registry = default_registry()
    products = ",".join(
        f"{product_id}={registry.manifest(product_id).version}"
        for product_id in sorted(registry.enabled_product_ids())
    )
    classifier = CLASSIFICATION_SCHEMA["properties"]
    policy_types = ",".join(classifier["policy_type"]["enum"])
    document_types = ",".join(sorted(classifier["document_type"]["enum"]))
    return CATALOG_VERSION, products, policy_types, document_types


def extraction_contract_fingerprint() -> str:
    """A 16-hex digest of the extraction contract this build implements.

    It covers the contract version, the models, the thinking level, the packaged
    carrier hints, the library version, the catalog version, every enabled
    product's version, the classifier's policy types and its document types (the
    last five since Milestone 4 of docs/execplans/extraction_library.md).
    """
    payload = "|".join(
        (
            EXTRACTION_CONTRACT_VERSION,
            ROUTING_MODEL,
            EXTRACTION_MODEL,
            THINKING_LEVEL,
            static_carrier_hints_digest(),
            LIBRARY_VERSION,
            *_catalog_and_product_versions(),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
