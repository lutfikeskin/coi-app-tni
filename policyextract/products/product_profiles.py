"""Small product extension contract; auto behavior remains the current default."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.schemas import build_complete_policy_schema

from .commercial_auto.profile import COMMERCIAL_AUTO_PROFILE


class ExtractionProductProfile(Protocol):
    policy_type: str

    def response_schema(self, extraction_goal: str) -> dict: ...
    def compact_registry_json(self) -> str: ...
    def prompt_scope(self) -> str: ...
    def validate_and_enrich(self, final_result: dict, context, processor) -> None: ...
    def validate_result(self, final_result: dict, context=None, processor=None): ...
    def verification_targets(self, final_result: dict, validation): ...
    def build_targeted_verification_request(self, targets, **kwargs): ...
    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count): ...
    def verification_metadata(self, targets, **kwargs): ...
    def cached_verification_metadata(self, existing): ...
    def evaluation_requirements(self) -> dict: ...


@dataclass(frozen=True)
class AutoProductProfile:
    policy_type: str

    def response_schema(self, extraction_goal: str) -> dict:
        return build_complete_policy_schema(self.policy_type)

    def compact_registry_json(self) -> str:
        return get_cached_registry_json(self.policy_type)

    def prompt_scope(self) -> str:
        return self.policy_type

    def validate_and_enrich(self, final_result: dict, context, processor) -> None:
        # Existing shared assembly remains authoritative; this hook is reserved
        # for new products so adding a product does not grow global conditionals.
        return None

    def validate_result(self, final_result: dict, context=None, processor=None):
        if self.policy_type == "personal_auto":
            from policyextract.validation.personal_auto import validate_personal_auto

            return validate_personal_auto(final_result, context, processor)

        from policyextract.validation import ValidationResult

        return ValidationResult()

    def verification_targets(self, final_result: dict, validation):
        return ()

    def build_targeted_verification_request(self, targets, **kwargs):
        return None

    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count):
        return None

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


_PROFILES: dict[str, ExtractionProductProfile] = {
    "personal_auto": AutoProductProfile("personal_auto"),
    "commercial_auto": COMMERCIAL_AUTO_PROFILE,
}


def get_product_profile(
    policy_type: str | None,
    document_type: str | None = None,
) -> ExtractionProductProfile | None:
    """Return the registered profile for a product, optionally scoped by document type.

    One-argument calls stay compatible. When ``document_type`` is supplied, a
    profile that declares supported document types is returned only for those
    types.
    """
    profile = _PROFILES.get(policy_type or "")
    if profile is None:
        return None
    if not document_type:
        return profile
    supported = getattr(profile, "supported_document_types", None)
    if supported is None:
        return profile
    if document_type not in supported:
        return None
    return profile


def match_registered_policy_text(text: str) -> str | None:
    """Return a registered policy type when its module owns the text hint."""
    for policy_type, profile in _PROFILES.items():
        matcher = getattr(profile, "matches_policy_text", None)
        if callable(matcher) and matcher(text):
            return policy_type
    return None


def match_registered_fallback_policy_text(text: str) -> str | None:
    """Return a registered policy type whose weak text hint applies.

    Called only after every line hint has declined the text, so a module's
    weak phrase never outranks another line's own declaration wording.
    """
    for policy_type, profile in _PROFILES.items():
        matcher = getattr(profile, "matches_fallback_policy_text", None)
        if callable(matcher) and matcher(text):
            return policy_type
    return None


def registered_product_types() -> tuple[str, ...]:
    return tuple(_PROFILES)
