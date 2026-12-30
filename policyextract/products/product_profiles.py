"""Small product extension contract; auto behavior remains the current default.

``_PROFILES`` holds one profile per product the registry enables, in the
registry's product order (Personal Auto, then Commercial Auto). Legacy stubs are
never profiles. The registry refuses to build when an enabled manifest has no
profile here, or a profile has no enabled manifest.

``match_policy_text_hint`` is the deterministic policy-type pre-pass behind
``policyextract.routing.infer_policy_type_hint``. Its order is the one the shared
routing module had before the hints moved into the product packages (Milestone 3d
Phase 3):

1. each profile's ``matches_policy_text`` hook, in the registry's product order;
2. the policy-text hints in ``POLICY_LINE_HINTS``, in that order; each package
   declares its own as data (``routing_hints`` of Personal Auto, ``routing`` of
   the legacy stubs);
3. each profile's ``matches_fallback_policy_text`` hook, which applies only once
   every line hint has declined the text.

The shared ``CACHE_VERSION`` hashes the line hints as data
(``policy_text_hints_json``), because they decide which product module, legacy
stub or unscoped run reads a document.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from policyextract.registry import RegistryConflictError, default_registry
from policyextract.registry.text_hints import (
    PolicyTextHint,
    first_matching_policy_type,
    hints_as_data,
)

from .commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from .general_liability import routing as general_liability_hints
from .general_liability.profile import GENERAL_LIABILITY_PROFILE
from .legacy_stubs import routing as legacy_stub_hints
from .personal_auto import routing_hints as personal_auto_hints
from .personal_auto.profile import PERSONAL_AUTO_PROFILE, PersonalAutoProductProfile


class ExtractionProductProfile(Protocol):
    policy_type: str

    def response_schema(self, extraction_goal: str) -> dict: ...
    def compact_registry_json(self) -> str: ...
    def prompt_scope(self) -> str: ...
    def full_policy_prompt_spec(self): ...
    def validate_and_enrich(self, final_result: dict, context, processor) -> None: ...
    def validate_result(self, final_result: dict, context=None, processor=None): ...
    def verification_targets(self, final_result: dict, validation): ...
    def build_targeted_verification_request(self, targets, **kwargs): ...
    def apply_targeted_verification(self, text, final_result: dict, targets, *, page_count): ...
    def verification_metadata(self, targets, **kwargs): ...
    def cached_verification_metadata(self, existing): ...
    def evaluation_requirements(self) -> dict: ...


# Optional multi-product extension hooks a profile may define (defaulting to
# empty/None for Commercial Auto and Personal Auto so existing payloads stay
# unchanged):
#   - ``product_data_keys: tuple[str, ...] = ()`` — top-level raw response keys
#     to copy into ``product_data`` when present and non-None.
#   - ``extract_product_data(raw_payload: Mapping[str, Any]) -> Mapping[str, Any] | None`` —
#     custom extractor returning a product-specific mapping (or None).


def extract_profile_product_data(
    profile: Any, raw_payload: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """Extract optional product-specific top-level data using a profile's hook.

    Profiles without ``extract_product_data`` or non-empty ``product_data_keys``
    return ``None``, leaving existing Commercial Auto and Personal Auto payloads
    untouched.
    """
    if profile is None or not isinstance(raw_payload, Mapping):
        return None
    extractor = getattr(profile, "extract_product_data", None)
    if callable(extractor):
        extracted = extractor(raw_payload)
        if extracted is None:
            return None
        if not isinstance(extracted, Mapping):
            raise TypeError("extract_product_data must return a mapping or None")
        return copy.deepcopy(dict(extracted)) if extracted else None
    keys = getattr(profile, "product_data_keys", ()) or ()
    if not keys:
        return None
    collected: dict[str, Any] = {}
    for key in keys:
        if isinstance(key, str) and key in raw_payload and raw_payload[key] is not None:
            collected[key] = copy.deepcopy(raw_payload[key])
    return collected or None


# The name Personal Auto's profile had before it had a package.
AutoProductProfile = PersonalAutoProductProfile


def _profiles_for_enabled_products(
    registry,
    profiles: Iterable[ExtractionProductProfile],
) -> dict[str, ExtractionProductProfile]:
    """Map each enabled product id to its profile, in the registry's product order."""
    by_product: dict[str, ExtractionProductProfile] = {}
    for profile in profiles:
        if profile.policy_type in by_product:
            raise RegistryConflictError(f"two profiles for product {profile.policy_type}", __name__)
        by_product[profile.policy_type] = profile
    enabled = registry.enabled_product_ids()
    without_profile = [product for product in enabled if product not in by_product]
    without_manifest = [product for product in by_product if product not in enabled]
    if without_profile or without_manifest:
        raise RegistryConflictError(
            f"enabled products without a profile {without_profile}; profiles without "
            f"an enabled manifest {without_manifest}",
            __name__,
        )
    return {product: by_product[product] for product in enabled}


_PROFILES: dict[str, ExtractionProductProfile] = _profiles_for_enabled_products(
    default_registry(),
    (PERSONAL_AUTO_PROFILE, COMMERCIAL_AUTO_PROFILE, GENERAL_LIABILITY_PROFILE),
)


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


POLICY_LINE_HINTS: tuple[PolicyTextHint, ...] = (
    legacy_stub_hints.MOTOR_TRUCK_CARGO_HINT,
    personal_auto_hints.PERSONAL_AUTO_DECLARATION_HINT,
    legacy_stub_hints.COMMERCIAL_PACKAGE_HINT,
    general_liability_hints.GENERAL_LIABILITY_HINT,
    legacy_stub_hints.BOP_HINT,
    legacy_stub_hints.UMBRELLA_HINT,
    personal_auto_hints.PERSONAL_AUTO_YOUR_CAR_HINT,
)


def match_policy_text_hint(text: str) -> str | None:
    """The policy type the lowercased early-page text routes to, or None."""
    if not text:
        return None
    matched = match_registered_policy_text(text)
    if matched:
        return matched
    matched = first_matching_policy_type(POLICY_LINE_HINTS, text)
    if matched:
        return matched
    return match_registered_fallback_policy_text(text)


def policy_text_hints_json() -> str:
    """The line hints in order, as the data the shared cache identity hashes."""
    return json.dumps(hints_as_data(POLICY_LINE_HINTS), sort_keys=False, ensure_ascii=False)
