"""FastAPI application factory for the server-rendered frontend."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from core.platform.runtime import AppRuntime
from web.routes.health import router as health_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.runtime = AppRuntime()
    yield
    app.state.runtime.engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="TNI COI Platform",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.include_router(health_router)
    return app


app = create_app()
