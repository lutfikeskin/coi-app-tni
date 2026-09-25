"""FastAPI capability authorization dependencies."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import Request

from core.application.authorization import Capability, require_capability
from core.application.context import RequestContext
from core.application.errors import ReauthenticationRequiredError, UnauthorizedError


def require_http_capability(capability: Capability) -> Callable[[Request], RequestContext]:
    def dependency(request: Request) -> RequestContext:
        context: RequestContext = request.state.context
        if context.user_id is None:
            raise UnauthorizedError("Authentication is required.")
        require_capability(context, capability)
        return context

    return dependency


def require_recent_http_capability(
    capability: Capability,
) -> Callable[[Request], RequestContext]:
    """Like ``require_http_capability``, but the sign-in must also be recent.

    Used for admin actions that change access or delete data. The window is
    ``WEB_RECENT_AUTH_MINUTES``; signing in again starts a new session.
    """

    check_capability = require_http_capability(capability)

    def dependency(request: Request) -> RequestContext:
        context = check_capability(request)
        window = timedelta(minutes=request.app.state.web_settings.recent_auth_minutes)
        signed_in_at = context.recent_authenticated_at
        if signed_in_at is not None and signed_in_at.tzinfo is not None:
            signed_in_at = signed_in_at.replace(tzinfo=None) - (
                signed_in_at.utcoffset() or timedelta()
            )
        if signed_in_at is None or datetime.utcnow() - signed_in_at > window:
            raise ReauthenticationRequiredError("Sign in again to continue.")
        return context

    return dependency
