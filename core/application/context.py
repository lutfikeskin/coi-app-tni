"""Request context DTOs shared by UI and service callers."""

from __future__ import annotations

from dataclasses import dataclass

from core.audit import AuditActor


@dataclass(frozen=True)
class RequestContext:
    """Small framework-neutral snapshot of the current caller."""

    actor: AuditActor | None = None
    correlation_id: str | None = None
    user_email: str | None = None
    is_admin: bool = False

    @classmethod
    def from_actor(
        cls,
        actor: AuditActor | None,
        *,
        correlation_id: str | None = None,
        is_admin: bool = False,
    ) -> "RequestContext":
        return cls(
            actor=actor,
            correlation_id=correlation_id,
            user_email=actor.email if actor is not None else None,
            is_admin=is_admin,
        )
