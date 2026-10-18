"""Unified LLM extraction dispatch by document extraction goal."""

from collections.abc import Callable
from typing import Any

from .extraction_contract import EXTRACTION_MODEL, THINKING_LEVEL
from .product_profiles import get_product_profile
from .prompts import (
    get_extract_all_prompt,
    get_extract_coi_prompt,
    get_extract_endorsement_prompt,
)
from .provider import (
    OpaqueDocumentReference,
    StructuredGenerationProvider,
    StructuredGenerationRequest,
)
from .schemas import (
    COI_SUMMARY_SCHEMA,
    ENDORSEMENT_SCHEMA,
    build_complete_policy_schema,
)

_EXTRACTION_DISPATCH: dict[
    str,
    tuple[Callable[..., str], Callable[..., dict], str],
] = {
    "coi_summary": (
        lambda **kw: get_extract_coi_prompt(
            registry_text=kw["registry_json"],
            user_policy_type=kw["user_policy_type"],
            carrier_hints_suffix=kw["carrier_hint_block"],
        ),
        lambda _scoped: COI_SUMMARY_SCHEMA,
        "coi_summary",
    ),
    "endorsement_summary": (
        lambda **kw: get_extract_endorsement_prompt(
            user_policy_type=kw["user_policy_type"],
            carrier_hints_suffix=kw["carrier_hint_block"],
        ),
        lambda _scoped: ENDORSEMENT_SCHEMA,
        "endorsement_summary",
    ),
    "full_policy": (
        lambda **kw: get_extract_all_prompt(
            kw["registry_json"],
            user_policy_type=kw["user_policy_type"],
            scoped_policy_type=kw["scoped_policy_type"],
            carrier_hints_suffix=kw["carrier_hint_block"],
            unreliable_fields=kw["unreliable_fields"],
        ),
        lambda scoped: (
            get_product_profile(scoped).response_schema("full_policy")
            if get_product_profile(scoped)
            else build_complete_policy_schema(scoped)
        ),
        "universal_one_shot",
    ),
}


def invoke_extraction(
    extraction_goal: str,
    *,
    transport: StructuredGenerationProvider,
    uploaded_file: OpaqueDocumentReference | None,
    user_policy_type: str | None,
    scoped_policy_type: str | None,
    carrier_hint_block: str,
    registry_json: str = "",
    unreliable_fields: list[str] | None = None,
    correlation_id: str | None = None,
    profile=None,
    model: str = EXTRACTION_MODEL,
    thinking_level: str = THINKING_LEVEL,
):
    """Run the one-shot extraction LLM call for the given taxonomy goal."""
    dispatch_key = extraction_goal if extraction_goal in _EXTRACTION_DISPATCH else "full_policy"
    prompt_fn, schema_fn, request_type = _EXTRACTION_DISPATCH[dispatch_key]
    prompt_kwargs: dict[str, Any] = {
        "user_policy_type": user_policy_type,
        "carrier_hint_block": carrier_hint_block,
        "scoped_policy_type": scoped_policy_type,
        "registry_json": registry_json,
        "unreliable_fields": unreliable_fields,
    }
    if profile is None:
        profile = get_product_profile(scoped_policy_type)
    build_prompt = getattr(profile, "build_prompt", None) if profile is not None else None
    if callable(build_prompt):
        prompt = build_prompt(dispatch_key, **prompt_kwargs)
    else:
        prompt = prompt_fn(**prompt_kwargs)
    if dispatch_key == "full_policy" and profile is not None:
        schema = profile.response_schema("full_policy")
    else:
        schema = schema_fn(scoped_policy_type)

    request = StructuredGenerationRequest(
        model=model,
        prompt=prompt,
        response_schema=schema,
        document=uploaded_file,
        thinking_level=thinking_level,
        request_type=request_type,
        correlation_id=correlation_id,
        # These builders contain taxonomy/rules only, never extracted document facts.
        metadata={"static_prompt_cache": True},
    )
    return transport.generate_structured(request)
