"""Session bootstrap endpoint for same-origin browser clients."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from core.application.context import RequestContext
from core.application.errors import UnauthorizedError
from core.application.web_sessions import ResolvedWebSession
from web.api.v1.schemas.session import SessionData, SessionResponse
from web.security.authorization import require_http_authenticated

router = APIRouter(tags=["api-v1-session"])


@router.get("/session", response_model=SessionResponse)
def get_session(
    request: Request,
    context: RequestContext = Depends(require_http_authenticated),
) -> SessionResponse:
    """Return safe bootstrap data for the authenticated React application."""

    resolved: ResolvedWebSession | None = request.state.web_session
    if resolved is None or context.user_id is None or context.role is None:
        raise UnauthorizedError("Authentication is required.")

    settings = request.app.state.web_settings
    return SessionResponse(
        data=SessionData(
            user_id=context.user_id,
            email=context.user_email or resolved.email,
            role=context.role.value,
            capabilities=sorted(capability.value for capability in context.capabilities),
            csrf_token=resolved.csrf_token,
            enabled_workflows=sorted(settings.react_enabled_workflows),
        )
    )
