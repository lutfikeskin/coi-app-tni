"""Framework-neutral application services."""

from core.application.authorization import (
    Capability,
    UserRole,
    capabilities_for_role,
    require_capability,
)
from core.application.context import RequestContext

__all__ = [
    "Capability",
    "RequestContext",
    "UserRole",
    "capabilities_for_role",
    "require_capability",
]
