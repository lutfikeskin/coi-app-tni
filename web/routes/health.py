"""Process liveness and dependency readiness endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text

from core.platform.runtime import AppRuntime
from web.dependencies import get_runtime

router = APIRouter(prefix="/health", tags=["health"])
RuntimeDependency = Annotated[AppRuntime, Depends(get_runtime)]


@router.get("/live", include_in_schema=False)
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", include_in_schema=False)
def ready(runtime: RuntimeDependency, response: Response) -> dict[str, str]:
    try:
        with runtime.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable"}
    return {"status": "ok"}
