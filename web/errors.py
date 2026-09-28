"""Central safe exception mapping for HTML and machine clients."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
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
from web.security.unauthorized import reauthentication_response, unauthorized_response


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
        return _response(
            request,
            _application_status(exc),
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
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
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
