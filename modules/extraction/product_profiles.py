"""Small product extension contract; auto behavior remains the current default."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from .coverage_registry_minify import get_cached_registry_json
from .schemas import build_complete_policy_schema


class ExtractionProductProfile(Protocol):
    policy_type: str

    def response_schema(self, extraction_goal: str) -> dict: ...
    def compact_registry_json(self) -> str: ...
    def prompt_scope(self) -> str: ...
    def validate_and_enrich(self, final_result: dict, context, processor) -> None: ...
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

    def evaluation_requirements(self) -> dict:
        return {"requires_live_fixture": True, "product": self.policy_type}


_PROFILES: dict[str, ExtractionProductProfile] = {
    "personal_auto": AutoProductProfile("personal_auto"),
    "commercial_auto": AutoProductProfile("commercial_auto"),
}


def get_product_profile(policy_type: str | None) -> ExtractionProductProfile | None:
    return _PROFILES.get(policy_type or "")


def registered_product_types() -> tuple[str, ...]:
    return tuple(_PROFILES)
