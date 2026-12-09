"""Personal Auto product profile behind ExtractionProductProfile.

The hook set is the one Personal Auto had before it had a package: no targeted
verification (the verification hooks return nothing) and no
``verification_metadata`` / ``cached_verification_metadata``, so results carry no
``verification`` block; no routing matchers (the Personal Auto phrases are
policy-text hints in ``routing_hints``, which keep their place in the shared hint
order) and no ``supported_document_types``, so every document type resolves. The prompt spec and the schema moved here from
the shared prompt and schema builders.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import FullPolicyPromptSpec

from . import schema
from .prompts import personal_auto_full_policy_prompt_spec


@dataclass(frozen=True)
class PersonalAutoProductProfile:
    policy_type: str = "personal_auto"
    # Code this product runs from outside its package, relative to the library
    # root: validate_result imports the validator through its old library path,
    # policyextract/validation/personal_auto.py, now a re-export of this package's
    # validators module. The product digest (policyextract.pipeline.cache_version)
    # hashes it with the package files.
    external_hash_files: ClassVar[tuple[str, ...]] = ("validation/personal_auto.py",)

    def response_schema(self, extraction_goal: str) -> dict:
        # Read at call time, so the module attribute is the one source.
        return schema.PERSONAL_AUTO_POLICY_SCHEMA

    def compact_registry_json(self) -> str:
        return get_cached_registry_json(self.policy_type)

    def prompt_scope(self) -> str:
        return self.policy_type

    def full_policy_prompt_spec(self) -> FullPolicyPromptSpec:
        return personal_auto_full_policy_prompt_spec()

    def validate_and_enrich(self, final_result: dict, context, processor) -> None:
        # Existing shared assembly remains authoritative; this hook is reserved
        # for new products so adding a product does not grow global conditionals.
        return None

    def validate_result(self, final_result: dict, context=None, processor=None):
        # Imported on first use, through the old library path, as before the
        # validator moved into this package's validators module, which the
        # manifest names.
        from policyextract.validation.personal_auto import validate_personal_auto

        return validate_personal_auto(final_result, context, processor)

    def verification_targets(self, final_result: dict, validation):
        return ()

    def build_targeted_verification_request(self, targets, **kwargs):
        return None

    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count):
        return None

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


PERSONAL_AUTO_PROFILE = PersonalAutoProductProfile()
