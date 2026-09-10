"""Per-request extraction state and shared messages."""

from dataclasses import dataclass, field

NON_EXTRACTABLE_MESSAGES = {
    "quote": "This document is a quote/proposal and is not extractable as bound coverage.",
}


@dataclass
class ExtractionContext:
    """Holds the state for a single extraction request."""

    file_bytes: bytes
    file_hash: str
    user_selected_policy_type: str | None = None
    user_selected_document_type: str | None = None
    correlation_id: str | None = None
    classification_warnings: list = field(default_factory=list)

    classification: dict = field(default_factory=dict)
    extracted_data: dict = field(default_factory=dict)

    usage_metadata: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    carrier_hints: str = ""
    extraction_run_id: int | None = None
    # Identifier protection: privacy-safe summary and review findings.  The
    # token vault itself is never stored on the context.
    identifier_protection: dict = field(default_factory=dict)
    protection_findings: tuple = ()

    @property
    def policy_type(self) -> str:
        return self.classification.get("policy_type", "unknown")

    @property
    def confidence(self) -> str:
        return self.classification.get("confidence", "unknown")
