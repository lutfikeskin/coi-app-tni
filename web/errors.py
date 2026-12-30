"""Central safe exception mapping for HTML and machine clients."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from core.application.errors import (
    ApplicationError,
    ConflictError,
    ForbiddenError,
    PayloadTooLargeError,
    ProviderUnavailableError,
    ReauthenticationRequiredError,
    ResourceNotFoundError,
    TooManyRequestsError,
    UnauthorizedError,
    UnsupportedMediaError,
)
from web.dto.errors import ErrorResponse, FieldErrorResponse
from web.htmx import HTMX_VARY_HEADERS, is_htmx_request, wants_partial_page
from web.routes.shell import build_shell_context
from web.security.unauthorized import reauthentication_response, unauthorized_response

templates = Jinja2Templates(directory="web/templates")


def _wants_error_page(request: Request, status: int) -> bool:
    if status not in {403, 404} or request.method not in {"GET", "HEAD"}:
        return False
    if request.url.path == "/api" or request.url.path.startswith(("/api/", "/static/")):
        return False
    quality = {}
    for value in request.headers.get("accept", "").lower().split(","):
        media, *params = value.split(";")
        q = next((p.strip()[2:] for p in params if p.strip().startswith("q=")), "1")
        try:
            quality[media.strip()] = float(q)
        except ValueError:
            quality[media.strip()] = 0
    if "text/html" in quality:
        html = quality["text/html"]
        return html > 0 and html >= quality.get("application/json", 0)
    return "application/json" not in quality and (
        is_htmx_request(request) or request.headers.get("sec-fetch-mode") == "navigate"
    )


def _error_page(request: Request, status: int) -> Response:
    signed_in = request.state.web_session is not None
    partial = wants_partial_page(request)
    context = (
        build_shell_context(request, request.state.context) if signed_in and not partial else {}
    )
    context.update(
        page_title="Access denied" if status == 403 else "Page not found",
        status=status,
        signed_in=signed_in,
        partial=partial,
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/http_error.html",
        context=context,
        status_code=status,
        headers={
            "Vary": f"Accept, Sec-Fetch-Mode, {HTMX_VARY_HEADERS}",
            "Cache-Control": "no-store",
        },
    )


def _correlation_id(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unavailable")


def _response(request: Request, status_code: int, payload: ErrorResponse) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def _application_status(exc: ApplicationError) -> int:
    if isinstance(exc, UnauthorizedError):
        return 401
    if isinstance(exc, ForbiddenError):
        return 403
    if isinstance(exc, ResourceNotFoundError):
        return 404
    if isinstance(exc, ConflictError):
        return 409
    if isinstance(exc, PayloadTooLargeError):
        return 413
    if isinstance(exc, UnsupportedMediaError):
        return 415
    if isinstance(exc, TooManyRequestsError):
        return 429
    if isinstance(exc, ProviderUnavailableError):
        return 503
    return 400


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApplicationError)
    async def application_error(request: Request, exc: ApplicationError) -> Response:
        if isinstance(exc, UnauthorizedError):
            return unauthorized_response(request, correlation_id=_correlation_id(request))
        if isinstance(exc, ReauthenticationRequiredError):
            return reauthentication_response(request, correlation_id=_correlation_id(request))
        status = _application_status(exc)
        if _wants_error_page(request, status):
            return await run_in_threadpool(_error_page, request, status)
        return _response(
            request,
            status,
            ErrorResponse(
                message=exc.detail,
                error_code=exc.error_code,
                correlation_id=_correlation_id(request),
                field_errors=tuple(
                    FieldErrorResponse(field=item.field, message=item.message, code=item.code)
                    for item in exc.field_errors
                ),
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = tuple(
            FieldErrorResponse(
                field=".".join(str(part) for part in item.get("loc", ()) if part != "body"),
                message="Invalid value.",
                code=str(item.get("type") or "invalid"),
            )
            for item in exc.errors()
        )
        return _response(
            request,
            422,
            ErrorResponse(
                message="The request could not be validated.",
                error_code="http.validation_failed",
                correlation_id=_correlation_id(request),
                field_errors=fields,
            ),
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        if _wants_error_page(request, exc.status_code):
            return await run_in_threadpool(_error_page, request, exc.status_code)
        messages = {
            404: "The requested resource was not found.",
            405: "Method not allowed.",
            413: "The request body is too large.",
        }
        # The body-limit middleware raises a 413 HTTPException from the ASGI
        # receive; keep its JSON shape identical to PayloadTooLargeError.
        error_code = (
            PayloadTooLargeError.default_error_code
            if exc.status_code == 413
            else f"http.{exc.status_code}"
        )
        return _response(
            request,
            exc.status_code,
            ErrorResponse(
                message=messages.get(exc.status_code, "The request could not be completed."),
                error_code=error_code,
                correlation_id=_correlation_id(request),
            ),
        )
