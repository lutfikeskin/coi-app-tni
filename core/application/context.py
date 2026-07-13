"""Request context DTOs shared by presentation and service callers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from core.application.authorization import Capability, UserRole, capabilities_for_role
from core.audit import AuditActor


@dataclass(frozen=True)
class RequestContext:
    """Framework-neutral snapshot of the current caller and request."""

    actor: AuditActor | None = None
    correlation_id: str | None = None
    user_email: str | None = None
    is_admin: bool = False
    user_id: int | None = None
    role: UserRole | None = None
    tenant_id: int | None = 1
    capabilities: frozenset[Capability] = field(default_factory=frozenset)
    request_id: str | None = None
    recent_authenticated_at: datetime | None = None

    def __post_init__(self) -> None:
        actor = self.actor
        role = self.role
        if role is None:
            if self.is_admin:
                role = UserRole.ADMIN
            elif actor is not None:
                role = UserRole.normalize(actor.role)
        else:
            role = UserRole.normalize(role)

        if role is UserRole.ADMIN and not self.is_admin:
            object.__setattr__(self, "is_admin", True)
        if self.user_id is None and actor is not None:
            object.__setattr__(self, "user_id", actor.user_id)
        if self.user_email is None and actor is not None:
            object.__setattr__(self, "user_email", actor.email)
        if role is not self.role:
            object.__setattr__(self, "role", role)
        if not self.capabilities and role is not None:
            object.__setattr__(self, "capabilities", capabilities_for_role(role))

    @classmethod
    def from_actor(
        cls,
        actor: AuditActor | None,
        *,
        correlation_id: str | None = None,
        is_admin: bool = False,
        role: UserRole | str | None = None,
        tenant_id: int | None = 1,
        capabilities: frozenset[Capability] | None = None,
        request_id: str | None = None,
        recent_authenticated_at: datetime | None = None,
    ) -> "RequestContext":
        resolved_role = UserRole.normalize(role)
        if resolved_role is None:
            if is_admin:
                resolved_role = UserRole.ADMIN
            elif actor is not None:
                resolved_role = UserRole.normalize(actor.role)

        return cls(
            actor=actor,
            correlation_id=correlation_id,
            user_email=actor.email if actor is not None else None,
            is_admin=is_admin or resolved_role is UserRole.ADMIN,
            user_id=actor.user_id if actor is not None else None,
            role=resolved_role,
            tenant_id=tenant_id,
            capabilities=(
                capabilities if capabilities is not None else capabilities_for_role(resolved_role)
            ),
            request_id=request_id,
            recent_authenticated_at=recent_authenticated_at,
        )

    @classmethod
    def system(
        cls,
        *,
        correlation_id: str | None = None,
        tenant_id: int | None = 1,
        request_id: str | None = None,
    ) -> "RequestContext":
        return cls(
            role=UserRole.SYSTEM,
            tenant_id=tenant_id,
            correlation_id=correlation_id,
            request_id=request_id,
            capabilities=capabilities_for_role(UserRole.SYSTEM),
        )

    def has_capability(self, capability: Capability) -> bool:
        return capability in self.capabilities
