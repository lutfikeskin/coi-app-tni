"""Fail-closed caller checks shared by every agent entry point."""

from __future__ import annotations

from core.application.authorization import Capability, UserRole, require_capability
from core.application.context import RequestContext
from core.application.errors import ForbiddenError


def require_agent_access(context: RequestContext | None) -> RequestContext:
    """Require an authenticated human caller with ``agent.use``.

    There is no ``None`` or SYSTEM fallback: background jobs never act through
    the assistant on a person's behalf.
    """

    if (
        context is None
        or context.user_id is None
        or context.tenant_id is None
        or context.role in (None, UserRole.SYSTEM)
    ):
        raise ForbiddenError("Assistant access is unavailable.", error_code="agent.forbidden")
    require_capability(context, Capability.AGENT_USE)
    return context
