"""Commercial Auto product profile behind ExtractionProductProfile."""

from __future__ import annotations

from dataclasses import dataclass

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.schemas import COI_SUMMARY_SCHEMA, ENDORSEMENT_SCHEMA

from .ontology import COMMERCIAL_AUTO_CONSTRAINT
from .prompts import (
    commercial_auto_full_policy_prompt_spec,
    commercial_auto_policy_scope_block,
)
from .routing import (
    COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES,
    matches_commercial_auto_fallback_policy_text,
    matches_commercial_auto_policy_text,
)
from .schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from .validators import validate_commercial_auto
from .verification import (
    build_targeted_verification_request,
    build_verification_metadata,
    eligible_verification_targets,
    mark_cached_verification_metadata,
    parse_and_apply_targeted_verification,
)


@dataclass(frozen=True)
class CommercialAutoProductProfile:
    policy_type: str = "commercial_auto"
    supported_document_types: frozenset[str] = COMMERCIAL_AUTO_SUPPORTED_DOCUMENT_TYPES

    def response_schema(self, extraction_goal: str) -> dict:
        if extraction_goal == "coi_summary":
            return COI_SUMMARY_SCHEMA
        if extraction_goal == "endorsement_summary":
            return ENDORSEMENT_SCHEMA
        return COMMERCIAL_AUTO_FULL_POLICY_SCHEMA

    def compact_registry_json(self) -> str:
        return get_cached_registry_json(self.policy_type)

    def prompt_scope(self) -> str:
        return self.policy_type

    def policy_scope_block(self) -> str:
        return commercial_auto_policy_scope_block()

    def full_policy_prompt_spec(self):
        return commercial_auto_full_policy_prompt_spec()

    def matches_policy_text(self, text: str) -> bool:
        return matches_commercial_auto_policy_text(text)

    def matches_fallback_policy_text(self, text: str) -> bool:
        return matches_commercial_auto_fallback_policy_text(text)

    def allowed_coverage_families(self) -> list[str]:
        return COMMERCIAL_AUTO_CONSTRAINT["allowed_families"]

    def build_prompt(self, extraction_goal: str, **kwargs) -> str:
        from policyextract.prompting.prompts import (
            get_extract_all_prompt,
            get_extract_coi_prompt,
            get_extract_endorsement_prompt,
        )

        if extraction_goal == "coi_summary":
            return get_extract_coi_prompt(
                registry_text=kwargs.get("registry_json") or self.compact_registry_json(),
                user_policy_type=kwargs.get("user_policy_type"),
                carrier_hints_suffix=kwargs.get("carrier_hint_block") or "",
            )
        if extraction_goal == "endorsement_summary":
            return get_extract_endorsement_prompt(
                user_policy_type=kwargs.get("user_policy_type"),
                carrier_hints_suffix=kwargs.get("carrier_hint_block") or "",
            )
        return get_extract_all_prompt(
            kwargs.get("registry_json") or "",
            user_policy_type=kwargs.get("user_policy_type"),
            scoped_policy_type=kwargs.get("scoped_policy_type") or self.policy_type,
            carrier_hints_suffix=kwargs.get("carrier_hint_block") or "",
            unreliable_fields=kwargs.get("unreliable_fields"),
        )

    def validate_and_enrich(self, final_result: dict, context, processor) -> None:
        return None

    def validate_result(self, final_result: dict, context=None, processor=None):
        return validate_commercial_auto(final_result, context, processor)

    def verification_targets(self, final_result, validation):
        return eligible_verification_targets(final_result, validation)

    def build_targeted_verification_request(self, targets, **kwargs):
        return build_targeted_verification_request(targets, **kwargs)

    def apply_targeted_verification(self, text, final_result, targets, *, page_count):
        return parse_and_apply_targeted_verification(
            text,
            final_result,
            targets,
            page_count=page_count,
        )

    def verification_metadata(self, targets, **kwargs):
        return build_verification_metadata(targets, **kwargs)

    def cached_verification_metadata(self, existing):
        return mark_cached_verification_metadata(existing)

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


COMMERCIAL_AUTO_PROFILE = CommercialAutoProductProfile()
