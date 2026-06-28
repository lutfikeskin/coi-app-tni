"""Carrier hint and unreliable-field context for extraction prompts."""

from dataclasses import dataclass
from typing import Optional

from core.logger import logger

from .document_routing import carrier_name_from_early_text
from .knowledge_base import CarrierKnowledgeBase


@dataclass(frozen=True)
class CarrierExtractionContext:
    matched_carrier: str
    carrier_hint_block: str
    unreliable_fields: list[str]


def build_carrier_context(
    kb: CarrierKnowledgeBase,
    *,
    early_text_lower: str,
    doc_type: str,
    policy_type: str,
    extraction_goal: Optional[str],
) -> CarrierExtractionContext:
    matched_carrier = carrier_name_from_early_text(
        early_text_lower, list(kb.hints.keys())
    )
    carrier_hint_block = (
        kb.get_hints_capped(matched_carrier, max_bullets=2) if matched_carrier else ""
    )
    unreliable_fields: list[str] = []
    if matched_carrier and extraction_goal == "full_policy":
        try:
            unreliable_rows = kb.get_unreliable_fields(
                carrier_name=matched_carrier,
                document_type=doc_type,
                policy_type=policy_type,
                threshold=CarrierKnowledgeBase.UNRELIABLE_RATIO_THRESHOLD,
            )
            unreliable_fields = [
                row.get("field")
                for row in unreliable_rows
                if isinstance(row, dict) and row.get("field")
            ]
        except Exception as exc:
            logger.warning(f"Unable to load unreliable field hints: {exc}")
    return CarrierExtractionContext(
        matched_carrier=matched_carrier,
        carrier_hint_block=carrier_hint_block,
        unreliable_fields=unreliable_fields,
    )
