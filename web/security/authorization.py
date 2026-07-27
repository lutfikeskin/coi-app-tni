"""FastAPI capability authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import UnauthorizedError


def require_http_authenticated(request: Request) -> RequestContext:
    """Require an authenticated request without imposing a specific capability."""

    context: RequestContext = request.state.context
    if context.user_id is None:
        raise UnauthorizedError("Authentication is required.")
    return context


def require_http_capability(capability: Capability) -> Callable[[Request], RequestContext]:
    def dependency(request: Request) -> RequestContext:
        context: RequestContext = request.state.context
        if context.user_id is None:
            raise UnauthorizedError("Authentication is required.")
        require_capability(context, capability)
        return context

    return dependency
