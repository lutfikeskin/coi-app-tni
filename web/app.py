"""FastAPI application factory for the server-rendered frontend."""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from dataclasses import replace

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from core.application.bitrix_preview_store import (
    BitrixCancellationPreviewStore,
    BitrixContactPreviewStore,
    BitrixPreviewStore,
)
from core.application.job_dispatch import CeleryJobDispatcher, InlineJobDispatcher
from core.application.malware_scan import build_malware_scanner
from core.platform.artifact_storage import ArtifactStorageSettings, build_artifact_store
from core.platform.config import RuntimeSettings
from core.platform.log_streams import StripAccessQueryFilter
from core.platform.plugins import agent_routers
from core.platform.production import validate_production_environment
from core.platform.runtime import AppRuntime
from web.errors import install_error_handlers
from web.middleware.security import install_security_middleware
from web.request_timing import (
    begin_request_timing,
    end_request_timing,
    install_engine_query_timing,
)
from web.routes.audit import router as audit_router
from web.routes.auth import router as auth_router
from web.routes.bitrix import router as bitrix_router
from web.routes.bitrix_cancellations import router as bitrix_cancellations_router
from web.routes.bitrix_contacts import router as bitrix_contacts_router
from web.routes.cancellation import router as cancellation_router
from web.routes.coi import router as coi_router
from web.routes.database import router as database_router
from web.routes.database_customers import router as database_customers_router
from web.routes.database_reports import router as database_reports_router
from web.routes.document_verification import router as document_verification_router
from web.routes.evaluation_corpus import router as evaluation_corpus_router
from web.routes.gmail import router as gmail_router
from web.routes.health import router as health_router
from web.routes.no_loss import router as no_loss_router
from web.routes.notifications import router as notifications_router
from web.routes.policy_cancellations import router as policy_cancellations_router
from web.routes.process_policies import router as process_policies_router
from web.routes.settings import router as settings_router
from web.routes.shell import router as shell_router
from web.routes.telemetry import router as telemetry_router
from web.security.rate_limit import RateLimiter, build_rate_limiter
from web.settings import WebSettings
from web.shell_cache import ShellStatusCache


def _build_artifact_store(settings: WebSettings):
    return build_artifact_store(
        ArtifactStorageSettings(
            **{
                name: getattr(settings, name)
                for name in ArtifactStorageSettings.__dataclass_fields__
            }
        )
    )


def _build_runtime(settings: WebSettings) -> AppRuntime:
    # Validate the effective settings too: callers may construct WebSettings directly.
    startup_env = dict(os.environ)
    startup_env.update(
        {
            "APP_ENV": settings.environment,
            "REDIS_URL": settings.redis_url,
            "WEB_S3_BUCKET": settings.s3_bucket,
            "WEB_S3_ENDPOINT_URL": settings.s3_endpoint_url,
            "WEB_S3_ACCESS_KEY": settings.s3_access_key,
            "WEB_S3_SECRET_KEY": settings.s3_secret_key,
            "OPENAI_API_KEY": settings.openai_api_key,
            "ANTHROPIC_API_KEY": settings.anthropic_api_key,
            "GEMINI_API_KEY": settings.gemini_api_key,
        }
    )
    validate_production_environment(startup_env, role="web")
    artifact_store = _build_artifact_store(settings)
    scanner = build_malware_scanner(environment=settings.environment)
    runtime_settings = replace(
        RuntimeSettings.from_env(),
        gemini_api_key=settings.gemini_api_key,
        anthropic_api_key=settings.anthropic_api_key,
        openai_api_key=settings.openai_api_key,
    )
    runtime = AppRuntime(
        settings=runtime_settings,
        artifact_store=artifact_store,
        malware_scanner=scanner,
    )
    use_celery = settings.report_jobs_celery_enabled or settings.extraction_jobs_celery_enabled
    use_inline = settings.report_jobs_inline_enabled or settings.extraction_jobs_inline_enabled
    if use_celery:
        os.environ["WEB_REPORT_JOBS_DISPATCH"] = "celery"
        return AppRuntime(
            engine=runtime.engine,
            settings=runtime_settings,
            artifact_store=artifact_store,
            malware_scanner=scanner,
            job_dispatcher=CeleryJobDispatcher(runtime.engine),
        )
    if use_inline:
        os.environ["WEB_REPORT_JOBS_DISPATCH"] = "inline"
        return AppRuntime(
            engine=runtime.engine,
            settings=runtime_settings,
            artifact_store=artifact_store,
            malware_scanner=scanner,
            job_dispatcher=InlineJobDispatcher(runtime.inline_outbox_drainer()),
        )
    return runtime


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: WebSettings = app.state.web_settings
    app.state.runtime = _build_runtime(settings)
    app.state.runtime.gmail_oauth_config = settings.gmail_oauth_config
    install_engine_query_timing(app.state.runtime.engine)
    app.state.rate_limiter = (
        app.state.rate_limiter_override
        if app.state.rate_limiter_override is not None
        else build_rate_limiter(settings)
    )
    yield
    await app.state.rate_limiter.close()
    app.state.runtime.engine.dispose()


class _StaticAssetRevalidateMiddleware(BaseHTTPMiddleware):
    """Tune CSS/JS cache: no-cache locally; short public cache in production."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        path = request.url.path
        if path.startswith(("/static/css/", "/static/js/")):
            settings: WebSettings = request.app.state.web_settings
            if settings.is_production:
                # Short TTL avoids sticky stale UI after deploy without per-navigation DB round-trips.
                response.headers["Cache-Control"] = "public, max-age=300"
            else:
                response.headers["Cache-Control"] = "no-cache"
        return response


def _install_access_log_filter() -> None:
    """Drop query strings from uvicorn access lines however the server was launched.

    deploy/uvicorn-logging.json registers the same filter, but the documented
    local commands start uvicorn without --log-config.
    """
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, StripAccessQueryFilter) for item in access.filters):
        access.addFilter(StripAccessQueryFilter())


def _build_bitrix_preview_stores(
    settings: WebSettings,
) -> tuple[BitrixPreviewStore, BitrixContactPreviewStore, BitrixCancellationPreviewStore]:
    # Web runs several processes; Redis lets a preview fetched in one be applied
    # from another. Production startup already requires REDIS_URL.
    if settings.redis_url:
        from redis import Redis

        backend = Redis.from_url(settings.redis_url, decode_responses=True)
        return (
            BitrixPreviewStore(backend=backend),
            BitrixContactPreviewStore(backend=backend),
            BitrixCancellationPreviewStore(backend=backend),
        )
    return BitrixPreviewStore(), BitrixContactPreviewStore(), BitrixCancellationPreviewStore()


def create_app(
    settings: WebSettings | None = None,
    *,
    rate_limiter: RateLimiter | None = None,
) -> FastAPI:
    web_settings = settings if settings is not None else WebSettings.from_env()
    _install_access_log_filter()
    app = FastAPI(
        title="TNI COI Platform",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.web_settings = web_settings
    app.state.rate_limiter_override = rate_limiter
    (
        app.state.bitrix_preview_store,
        app.state.bitrix_contact_preview_store,
        app.state.bitrix_cancellation_preview_store,
    ) = _build_bitrix_preview_stores(web_settings)
    app.state.shell_status_cache = ShellStatusCache()
    install_security_middleware(app, web_settings)
    install_error_handlers(app)
    app.add_middleware(_StaticAssetRevalidateMiddleware)

    @app.middleware("http")
    async def request_timing(request: Request, call_next):
        started = time.perf_counter()
        timing, token = begin_request_timing()
        try:
            response = await call_next(request)
            application_ms = (time.perf_counter() - started) * 1000
            response.headers["Server-Timing"] = (
                f"app;dur={application_ms:.1f}, db;dur={timing.database_ms:.1f};"
                f'desc="{timing.query_count} queries"'
            )
            return response
        finally:
            end_request_timing(token)

    app.mount("/static", StaticFiles(directory="web/static"), name="static")
    # The in-app assistant's pages, when it is installed (core/platform/plugins.py).
    for router in agent_routers():
        app.include_router(router)
    app.include_router(audit_router)
    app.include_router(auth_router)
    app.include_router(bitrix_router)
    app.include_router(bitrix_contacts_router)
    app.include_router(bitrix_cancellations_router)
    app.include_router(cancellation_router)
    app.include_router(coi_router)
    app.include_router(no_loss_router)
    app.include_router(notifications_router)
    app.include_router(policy_cancellations_router)
    app.include_router(database_router)
    app.include_router(database_customers_router)
    app.include_router(database_reports_router)
    app.include_router(document_verification_router)
    app.include_router(evaluation_corpus_router)
    app.include_router(gmail_router)
    app.include_router(process_policies_router)
    app.include_router(settings_router)
    app.include_router(shell_router)
    app.include_router(telemetry_router)
    app.include_router(health_router)
    return app


app = create_app()
