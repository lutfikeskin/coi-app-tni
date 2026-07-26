"""Authenticated browser-session API contracts."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class SessionData(BaseModel):
    """Safe identity and authorization data for the current browser session."""

    model_config = ConfigDict(extra="forbid")

    user_id: int
    email: str
    display_name: str | None = None
    role: str
    capabilities: list[str]
    csrf_token: str
    enabled_workflows: list[str]


class SessionResponse(BaseModel):
    """Successful session-bootstrap response."""

    model_config = ConfigDict(extra="forbid")

    data: SessionData
