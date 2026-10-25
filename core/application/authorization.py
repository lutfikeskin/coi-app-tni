"""Framework-neutral roles and capabilities for application authorization."""

from __future__ import annotations

from enum import Enum
from typing import Protocol

from core.application.errors import ForbiddenError


class CapabilityContext(Protocol):
    @property
    def capabilities(self) -> frozenset[Capability]: ...


class UserRole(str, Enum):
    PENDING = "pending"
    DENIED = "denied"
    OPERATOR = "operator"
    ADMIN = "admin"
    # Bitrix-only people an admin added to the TNI Assistant bot. They have no
    # TNI Ops sign-in: web sessions accept only operators and admins.
    CHAT = "chat"
    SYSTEM = "system"

    @classmethod
    def normalize(cls, value: UserRole | str | None) -> UserRole | None:
        if value is None or isinstance(value, cls):
            return value
        normalized = value.strip().lower()
        if normalized == "user":
            normalized = cls.OPERATOR.value
        try:
            return cls(normalized)
        except ValueError as exc:
            raise ValueError(f"Unsupported user role: {value!r}") from exc


class Capability(str, Enum):
    POLICY_READ = "policy.read"
    POLICY_WRITE = "policy.write"
    POLICY_DELETE = "policy.delete"
    DATABASE_EXPORT = "database.export"
    COI_COMPOSE = "coi.compose"
    NO_LOSS_COMPOSE = "no_loss.compose"
    CANCELLATION_COMPOSE = "cancellation.compose"
    GMAIL_CONNECT = "gmail.connect"
    BITRIX_MANAGE = "bitrix.manage"
    TELEMETRY_READ = "telemetry.read"
    EVALUATION_CORPUS_WRITE = "evaluation_corpus.write"
    AUDIT_READ = "audit.read"
    AUDIT_EXPORT = "audit.export"
    ADMIN_USERS = "admin.users"
    ADMIN_SECRETS = "admin.secrets"
    ADMIN_USAGE = "admin.usage"
    ADMIN_RETENTION = "admin.retention"
    AGENT_USE = "agent.use"
    AGENT_SKILLS_MANAGE = "agent.skills.manage"
    BITRIX_READ = "bitrix.read"
    # The agency-wide daily summary (sales, premium per CCM): admins only.
    DAILY_SUMMARY_READ = "daily_summary.read"
    DOCUMENT_VERIFY = "document.verify"


_OPERATOR_CAPABILITIES = frozenset(
    {
        Capability.POLICY_READ,
        Capability.POLICY_WRITE,
        Capability.POLICY_DELETE,
        Capability.DATABASE_EXPORT,
        Capability.COI_COMPOSE,
        Capability.NO_LOSS_COMPOSE,
        Capability.CANCELLATION_COMPOSE,
        Capability.GMAIL_CONNECT,
        Capability.DOCUMENT_VERIFY,
    }
)

_CHAT_CAPABILITIES = frozenset(
    {
        Capability.POLICY_READ,
        Capability.BITRIX_READ,
        Capability.AGENT_USE,
        Capability.COI_COMPOSE,
    }
)

_ADMIN_CAPABILITIES = frozenset(Capability)


def capabilities_for_role(role: UserRole | str | None) -> frozenset[Capability]:
    """Return the default capability set for a normalized application role."""

    normalized = UserRole.normalize(role)
    if normalized in {UserRole.ADMIN, UserRole.SYSTEM}:
        return _ADMIN_CAPABILITIES
    if normalized is UserRole.OPERATOR:
        return _OPERATOR_CAPABILITIES
    if normalized is UserRole.CHAT:
        return _CHAT_CAPABILITIES
    return frozenset()


def require_capability(
    context: CapabilityContext | None,
    capability: Capability,
) -> None:
    """Require ``capability`` from the caller's authorization context.

    A missing context is refused: every HTTP route passes the request context,
    and background work passes ``RequestContext.system()``.
    """

    if context is None or capability not in context.capabilities:
        raise ForbiddenError(
            "You do not have permission to perform this operation.",
            error_code="auth.missing_capability",
        )
