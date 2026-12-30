"""General Liability product profile behind ExtractionProductProfile."""

from __future__ import annotations

from dataclasses import dataclass

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import FullPolicyPromptSpec
from policyextract.prompting.schemas import COI_SUMMARY_SCHEMA, ENDORSEMENT_SCHEMA

from . import schema
from .manifest import PRODUCT_ID
from .prompts import (
    general_liability_full_policy_prompt_spec,
    general_liability_policy_scope_block,
)
from .routing import GENERAL_LIABILITY_SUPPORTED_DOCUMENT_TYPES
from .validators import validate_general_liability


@dataclass(frozen=True)
class GeneralLiabilityProductProfile:
    policy_type: str = PRODUCT_ID
    supported_document_types: frozenset[str] = GENERAL_LIABILITY_SUPPORTED_DOCUMENT_TYPES
    product_data_keys: tuple[str, ...] = ("general_liability",)

    def response_schema(self, extraction_goal: str) -> dict:
        if extraction_goal == "coi_summary":
            return COI_SUMMARY_SCHEMA
        if extraction_goal == "endorsement_summary":
            return ENDORSEMENT_SCHEMA
        # Read at call time, so the module attribute is the single source.
        return schema.GENERAL_LIABILITY_POLICY_SCHEMA

    def compact_registry_json(self) -> str:
        return get_cached_registry_json(self.policy_type)

    def prompt_scope(self) -> str:
        return self.policy_type

    def policy_scope_block(self) -> str:
        return general_liability_policy_scope_block()

    def full_policy_prompt_spec(self) -> FullPolicyPromptSpec:
        return general_liability_full_policy_prompt_spec()

    def validate_and_enrich(self, final_result: dict, context, processor) -> None:
        return None

    def validate_result(self, final_result: dict, context=None, processor=None):
        return validate_general_liability(final_result, context, processor)

    def verification_targets(self, final_result: dict, validation):
        return ()

    def build_targeted_verification_request(self, targets, **kwargs):
        return None

    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count):
        return None

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


GENERAL_LIABILITY_PROFILE = GeneralLiabilityProductProfile()
