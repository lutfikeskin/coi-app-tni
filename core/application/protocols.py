"""Structural typing ports for policy services shared by views and search helpers."""

from __future__ import annotations

from typing import Any, Protocol

from core.database import Policy


class PolicyUpdatePort(Protocol):
    def update_policy(
        self,
        policy: Policy,
        updated_data: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> tuple[bool, str]: ...
    def promote_application_to_active(self, policy_id: int, evidence_type: str) -> tuple[bool, str]: ...


class PolicyQueryPort(Protocol):
    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        eager: bool = False,
    ): ...

    def count_policies(self, term: str | None = None) -> int: ...

    def get_policy_by_id(self, policy_id: int): ...
