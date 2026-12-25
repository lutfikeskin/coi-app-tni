"""The public result of one extraction and its JSON shape.

``ExtractionResult.payload`` is the pipeline's data dictionary, unchanged: the same
dictionary the application stores. Every typed field is computed from it (or, for the
outcomes that produce no data, from the run), never the other way round, so the
payload stays the single source of truth.

``ExtractionResult.to_dict()`` returns a JSON-safe dictionary whose shape
``result_json_schema()`` describes. The schema is checked into
``policyextract/resources/result.schema.json``; a test regenerates it and compares.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from importlib.resources import files
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from policyextract.model.content import CanonicalPolicyContent

__all__ = [
    "EXTRACTION_PARSE_ERROR_REASON_CODE",
    "NON_EXTRACTABLE_REASON_CODE",
    "PRODUCT_SOURCES",
    "RESULT_SCHEMA_RESOURCE",
    "RESULT_SCHEMA_VERSION",
    "UNKNOWN_POLICY_TYPE_REASON_CODE",
    "ContractIdentity",
    "Disposition",
    "ExtractionResult",
    "Finding",
    "RoutingInfo",
    "Usage",
    "contract_identity",
    "result_json_schema",
]

RESULT_SCHEMA_VERSION = "policyextract-result/v1"
RESULT_SCHEMA_RESOURCE = "result.schema.json"

# Reason codes of the results that carry no extracted data (extractable=False).
# NON_EXTRACTABLE is the validation runtime's own system code
# (policyextract.validation.NON_EXTRACTABLE_REASON_CODE), kept equal by a test.
NON_EXTRACTABLE_REASON_CODE = "NON_EXTRACTABLE"
EXTRACTION_PARSE_ERROR_REASON_CODE = "EXTRACTION_PARSE_ERROR"
UNKNOWN_POLICY_TYPE_REASON_CODE = "UNKNOWN_POLICY_TYPE"
OUTPUT_TRUNCATED_REASON_CODE = "OUTPUT_TRUNCATED"
PROVIDER_REFUSED_REASON_CODE = "PROVIDER_REFUSED"

# How routing chose the product: the caller named it, the early page text named it,
# the classifier call named it, or the classifier was unsure and a text hint filled in.
PRODUCT_SOURCES = ("user", "text_hint", "classifier", "fallback")
FINDING_SEVERITIES = ("ERROR", "WARNING")


class Disposition(str, Enum):
    """The deterministic review verdict; never derived from model confidence."""

    PASS = "PASS"
    REVIEW = "REVIEW"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class Finding:
    """One reason for the disposition: a validator finding or a system reason code.

    ``field_path`` and ``entity_key`` are schema paths and index labels (for example
    ``vehicles[0].vin`` and ``vehicle[0]``), never extracted values; ``message`` is a
    static text.
    """

    code: str
    severity: str
    field_path: str | None
    entity_key: str | None
    message: str

    def to_dict(self) -> dict[str, str | None]:
        return {
            "code": self.code,
            "severity": self.severity,
            "field_path": self.field_path,
            "entity_key": self.entity_key,
            "message": self.message,
        }


@dataclass(frozen=True)
class RoutingInfo:
    """Which product and document type the run was routed to, and how."""

    product: str | None
    document_type: str
    goal: str | None
    product_source: str
    classifier_disagreement: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "product": self.product,
            "document_type": self.document_type,
            "goal": self.goal,
            "product_source": self.product_source,
            "classifier_disagreement": self.classifier_disagreement,
        }


@dataclass(frozen=True)
class Usage:
    """Provider usage of one ``extract`` call.

    ``provider_calls`` counts structured generation and decision requests sent to the
    provider (failed ones included; uploads are not calls). Token counts are the sums the
    pipeline records. ``retries`` is the provider's retry count for this call's
    requests that returned a response, as the pipeline records it; a request that
    failed after retrying adds none. ``latency_ms`` is the wall-clock time of the whole ``extract`` call.
    """

    provider_calls: int
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int
    retries: int
    latency_ms: int

    def to_dict(self) -> dict[str, int]:
        return {
            "provider_calls": self.provider_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "retries": self.retries,
            "latency_ms": self.latency_ms,
        }


@dataclass(frozen=True)
class ContractIdentity:
    """The exact behaviour contract a result was produced under."""

    library_version: str
    contract_version: str
    routing_model: str
    extraction_model: str
    thinking_level: str
    fingerprint: str

    def to_dict(self) -> dict[str, str]:
        return {
            "library_version": self.library_version,
            "contract_version": self.contract_version,
            "routing_model": self.routing_model,
            "extraction_model": self.extraction_model,
            "thinking_level": self.thinking_level,
            "fingerprint": self.fingerprint,
        }


def contract_identity() -> ContractIdentity:
    """The contract identity of this library build, as results report it."""
    from policyextract import contract

    return ContractIdentity(
        library_version=contract.LIBRARY_VERSION,
        contract_version=contract.EXTRACTION_CONTRACT_VERSION,
        routing_model=contract.ROUTING_MODEL,
        extraction_model=contract.EXTRACTION_MODEL,
        thinking_level=contract.THINKING_LEVEL,
        fingerprint=contract.extraction_contract_fingerprint(),
    )


def policy_from_payload(
    payload: Mapping[str, Any], *, goal: str | None, extractable: bool
) -> CanonicalPolicyContent | None:
    """``content_from_normalized_payload(payload)`` for a full-policy result, else None.

    A payload the canonical model refuses (a malformed section) gives None rather
    than an exception: the payload and the findings still describe the run.
    """
    if not extractable or goal != "full_policy" or not payload:
        return None
    from policyextract.model.from_payload import content_from_normalized_payload

    try:
        return content_from_normalized_payload(payload)
    except (TypeError, ValueError):
        return None


def product_data_from_payload(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a detached copy of ``payload['product_data']`` when present as a mapping."""
    raw = payload.get("product_data")
    if not isinstance(raw, Mapping):
        return None
    return copy.deepcopy(dict(raw))


@dataclass(frozen=True)
class ExtractionResult:
    """The outcome of one ``Extractor.extract`` call.

    ``payload`` is the pipeline's data dictionary, unchanged (empty for a parse error
    or an unknown policy type, which produce none). ``policy`` is the canonical content
    built from it for the ``full_policy`` goal, else None. ``product_data`` is
    reserved for product-specific result sections and is always None in
    ``policyextract-result/v1``; no product fills it yet.
    """

    payload: Mapping[str, Any]
    extractable: bool
    disposition: Disposition
    findings: tuple[Finding, ...]
    routing: RoutingInfo
    usage: Usage
    contract: ContractIdentity
    policy: CanonicalPolicyContent | None = None
    product_data: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """A JSON-safe dictionary in the ``policyextract-result/v1`` shape.

        The payload is deep-copied, so changing the dictionary leaves the result alone.
        ``policy`` is not included: it is computed from the payload.
        """
        return {
            "schema_version": RESULT_SCHEMA_VERSION,
            "library_version": self.contract.library_version,
            "contract": self.contract.to_dict(),
            "routing": self.routing.to_dict(),
            "extractable": self.extractable,
            "disposition": self.disposition.value,
            "findings": [finding.to_dict() for finding in self.findings],
            "usage": self.usage.to_dict(),
            "payload": copy.deepcopy(dict(self.payload)),
            "product_data": (
                copy.deepcopy(dict(self.product_data)) if self.product_data is not None else None
            ),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExtractionResult:
        """Rebuild a result from ``to_dict()`` output (for example, read back from JSON)."""
        if data.get("schema_version") != RESULT_SCHEMA_VERSION:
            raise ValueError(f"unsupported result schema_version {data.get('schema_version')!r}")
        payload = copy.deepcopy(dict(data["payload"]))
        routing = RoutingInfo(**data["routing"])
        extractable = bool(data["extractable"])
        product_data = data.get("product_data")
        return cls(
            payload=payload,
            extractable=extractable,
            disposition=Disposition(data["disposition"]),
            findings=tuple(Finding(**finding) for finding in data["findings"]),
            routing=routing,
            usage=Usage(**data["usage"]),
            contract=ContractIdentity(**data["contract"]),
            policy=policy_from_payload(payload, goal=routing.goal, extractable=extractable),
            product_data=copy.deepcopy(dict(product_data)) if product_data is not None else None,
        )


# --- JSON Schema --------------------------------------------------------------------


def _object(properties: dict[str, Any], *, description: str | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    if description:
        schema["description"] = description
    return schema


_NULLABLE_STRING = {"type": ["string", "null"]}
_COUNT = {"type": "integer", "minimum": 0}


def result_json_schema() -> dict[str, Any]:
    """The JSON Schema (draft 2020-12) of ``ExtractionResult.to_dict()`` output.

    A new dictionary on every call. ``policyextract/resources/result.schema.json``
    holds the same schema; a test keeps the two equal.
    """
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:policyextract:result:v1",
        "title": "policyextract extraction result",
        "description": (
            "ExtractionResult.to_dict() output. payload is the pipeline's data "
            "dictionary, unchanged; its shape depends on the product and document type."
        ),
        **_object(
            {
                "schema_version": {"const": RESULT_SCHEMA_VERSION},
                "library_version": {"type": "string"},
                "contract": _object(
                    {
                        "library_version": {"type": "string"},
                        "contract_version": {"type": "string"},
                        "routing_model": {"type": "string"},
                        "extraction_model": {"type": "string"},
                        "thinking_level": {"type": "string"},
                        "fingerprint": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
                    }
                ),
                "routing": _object(
                    {
                        "product": _NULLABLE_STRING,
                        "document_type": {"type": "string"},
                        "goal": _NULLABLE_STRING,
                        "product_source": {"enum": list(PRODUCT_SOURCES)},
                        "classifier_disagreement": {"type": "boolean"},
                    }
                ),
                "extractable": {"type": "boolean"},
                "disposition": {"enum": [member.value for member in Disposition]},
                "findings": {
                    "type": "array",
                    "items": _object(
                        {
                            "code": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{1,63}$"},
                            "severity": {"enum": list(FINDING_SEVERITIES)},
                            "field_path": _NULLABLE_STRING,
                            "entity_key": _NULLABLE_STRING,
                            "message": {"type": "string"},
                        }
                    ),
                },
                "usage": _object(
                    {
                        "provider_calls": _COUNT,
                        "input_tokens": _COUNT,
                        "output_tokens": _COUNT,
                        "cached_input_tokens": _COUNT,
                        "retries": _COUNT,
                        "latency_ms": _COUNT,
                    }
                ),
                "payload": {"type": "object"},
                "product_data": {
                    "type": ["object", "null"],
                    "description": (
                        "Reserved for product-specific result sections. Always null in "
                        "policyextract-result/v1: no product fills it yet."
                    ),
                },
            }
        ),
    }


def render_result_json_schema() -> str:
    """The checked-in text of ``result.schema.json``: sorted keys, two-space indent."""
    return json.dumps(result_json_schema(), indent=2, sort_keys=True) + "\n"


def packaged_result_json_schema() -> dict[str, Any]:
    """The schema as packaged in ``policyextract/resources/result.schema.json``."""
    resource = files("policyextract.resources").joinpath(RESULT_SCHEMA_RESOURCE)
    return json.loads(resource.read_text(encoding="utf-8"))
