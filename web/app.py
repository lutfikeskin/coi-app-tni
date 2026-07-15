"""FastAPI application factory for the server-rendered frontend."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.platform.runtime import AppRuntime
from web.errors import install_error_handlers
from web.middleware.security import install_security_middleware
from web.routes.audit import router as audit_router
from web.routes.auth import router as auth_router
from web.routes.database import router as database_router
from web.routes.database_customers import router as database_customers_router
from web.routes.database_reports import router as database_reports_router
from web.routes.gmail import router as gmail_router
from web.routes.health import router as health_router
from web.routes.shell import router as shell_router
from web.routes.telemetry import router as telemetry_router
from web.security.rate_limit import RateLimiter, build_rate_limiter
from web.settings import WebSettings


@asynccontextmanager
async def lifespan(app: FastAPI):
    artifact_store = None
    if app.state.web_settings.artifact_dir:
        artifact_store = FileSystemArtifactStore(app.state.web_settings.artifact_dir)
    app.state.runtime = AppRuntime(artifact_store=artifact_store)
    app.state.rate_limiter = (
        app.state.rate_limiter_override
        if app.state.rate_limiter_override is not None
        else build_rate_limiter(app.state.web_settings)
    )
    yield
    await app.state.rate_limiter.close()
    app.state.runtime.engine.dispose()


def create_app(
    settings: WebSettings | None = None,
    *,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    web_settings = settings if settings is not None else WebSettings.from_env()
    app = FastAPI(
        title="TNI COI Platform",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.web_settings = web_settings
    app.state.rate_limiter_override = rate_limiter
    install_security_middleware(app, web_settings)
    install_error_handlers(app)
    app.mount("/static", StaticFiles(directory="web/static"), name="static")
    app.include_router(audit_router)
    app.include_router(auth_router)
    app.include_router(database_router)
    app.include_router(database_customers_router)
    app.include_router(database_reports_router)
    app.include_router(gmail_router)
    app.include_router(shell_router)
    app.include_router(telemetry_router)
    app.include_router(health_router)
    return app


app = create_app()
