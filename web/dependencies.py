"""FastAPI dependencies shared by HTTP routes."""

from __future__ import annotations

from fastapi import Request

from core.platform.runtime import AppRuntime


def get_runtime(request: Request) -> AppRuntime:
    """Return the process runtime created by the application lifespan."""

    return request.app.state.runtime
