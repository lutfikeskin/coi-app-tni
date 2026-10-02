"""Request identity, browser-session, CSRF, and response security middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.application.context import RequestContext
from core.application.errors import PayloadTooLargeError
from core.application.evaluation_corpus import CORPUS_UPLOAD_MAX_FILES
from core.application.pdf_upload import DEFAULT_MAX_PDF_BYTES
from core.audit import AuditActor
from web.routes.process_policies import EXTRACTION_UPLOAD_MAX_FILES
from web.security.cookies import clear_session_cookie
from web.security.rate_limit import RateLimitResult, rate_limit_key
from web.security.unauthorized import unauthorized_response
from web.settings import WebSettings

_SECURITY_HEADERS = {
    # form-action also governs where a form POST may be redirected in Chromium.
    # /gmail/connect answers with a 303 to Google's consent page, so that
    # origin must be listed or the browser drops the redirect silently.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self' https://accounts.google.com"
    ),
    "X-Content-Type-Options": "nosniff",
    # same-origin (not no-referrer): Chromium sends Origin: null on navigational
    # form POSTs under no-referrer, which breaks CSRF origin checks for Select/etc.
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    # allow-popups keeps our handle on the Gmail tab that coi-gmail.js opens,
    # which it needs to hand over the draft URL or close the tab on failure.
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
    "Cross-Origin-Resource-Policy": "same-origin",
}
_SAME_ORIGIN_PDF_CSP = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; "
    "frame-ancestors 'self'; form-action 'self'"
)
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_PREAUTH_MUTATIONS = frozenset({"/auth/local-login"})
# Multipart framing, text fields and the CSRF token on top of the PDF bytes.
_UPLOAD_FORM_OVERHEAD_BYTES = 1024 * 1024
# The CSRF fallback parses multipart bodies before the route sees them; bound
# that parse to what the largest upload form may legitimately send.
_CSRF_FORM_MAX_FILES = max(EXTRACTION_UPLOAD_MAX_FILES, CORPUS_UPLOAD_MAX_FILES) + 1
_CSRF_FORM_MAX_FIELDS = 50
# Anonymous GETs that write a row per call (a sign-in attempt) or redeem one.
_PREAUTH_RATE_LIMITED_GETS = frozenset({"/auth/login", "/auth/callback"})
# Background refreshes that must not count as user activity: a tab left open
# still reaches its idle timeout.
PASSIVE_PATHS = frozenset({"/notifications/badge"})


def _safe_identifier(value: str | None) -> str:
    if value:
        try:
            return str(UUID(value))
        except (ValueError, TypeError, AttributeError):
            pass
    return str(uuid4())


def _normalize_origin(origin: str) -> str:
    return origin.rstrip("/")


def _origin_from_url_parts(scheme: str, hostname: str | None, port: int | None) -> str:
    if not hostname:
        return ""
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        return _normalize_origin(f"{scheme}://{hostname}:{port}")
    return _normalize_origin(f"{scheme}://{hostname}")


def _request_base_origin(request: Request) -> str:
    return _origin_from_url_parts(
        request.url.scheme,
        request.url.hostname,
        request.url.port,
    )


def _dev_origin_aliases(origin: str) -> set[str]:
    parsed = urlsplit(origin)
    if not parsed.scheme or not parsed.hostname:
        return set()
    port_suffix = f":{parsed.port}" if parsed.port else ""
    aliases = {_normalize_origin(origin)}
    if parsed.hostname == "localhost":
        aliases.add(_normalize_origin(f"{parsed.scheme}://127.0.0.1{port_suffix}"))
    elif parsed.hostname == "127.0.0.1":
        aliases.add(_normalize_origin(f"{parsed.scheme}://localhost{port_suffix}"))
    return aliases


def _allowed_csrf_origins(request: Request, settings: WebSettings) -> set[str | None]:
    allowed: set[str | None] = {None, _normalize_origin(settings.public_origin)}
    if settings.is_production:
        return allowed
    for origin in (
        _request_base_origin(request),
        _normalize_origin(settings.public_origin),
    ):
        if origin:
            allowed.update(_dev_origin_aliases(origin))
    return allowed


def _csrf_origin_allowed(request: Request, settings: WebSettings) -> bool:
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    return _normalize_origin(origin) in _allowed_csrf_origins(request, settings)


def _safe_error(
    status_code: int, message: str, error_code: str, correlation_id: str
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "message": message,
            "error_code": error_code,
            "correlation_id": correlation_id,
            "field_errors": [],
        },
    )


def _apply_security_headers(
    response: Response,
    *,
    request_id: str,
    correlation_id: str,
    settings: WebSettings,
) -> None:
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Correlation-ID"] = correlation_id
    for name, value in _SECURITY_HEADERS.items():
        response.headers[name] = value
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
    if content_type == "application/pdf":
        # Authorized inline PDF routes may be framed only by this application.
        # All HTML and non-PDF responses retain frame-ancestors 'none'.
        response.headers["Content-Security-Policy"] = _SAME_ORIGIN_PDF_CSP
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


class RequestBodyTooLargeError(HTTPException):
    """Raised from the guarded ASGI receive once a body passes its byte cap.

    It subclasses ``HTTPException`` so FastAPI re-raises it untouched from its
    own form parsing and the shared 413 handler renders it inside routes;
    ``BodyLimitMiddleware`` renders it when middleware parsed the body.
    """

    def __init__(self, max_bytes: int) -> None:
        super().__init__(
            status_code=413, detail=f"The request body is limited to {max_bytes} bytes."
        )
        self.max_bytes = max_bytes


def _declared_content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers") or ():
        if name.lower() == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _receive_nothing() -> Message:
    return {"type": "http.disconnect"}


class BodyLimitMiddleware:
    """Pure-ASGI request body ceiling applied before any body is buffered.

    A declared ``Content-Length`` above the cap is refused without reading the
    body. Otherwise the ASGI ``receive`` is wrapped and the running byte count
    is checked per chunk, so chunked bodies and lying clients are cut off as
    soon as the cap is crossed instead of being drained into memory or the
    multipart spool.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: WebSettings,
        path_max_bytes: Mapping[str, int],
    ) -> None:
        self.app = app
        self.settings = settings
        self.default_max_bytes = settings.max_request_bytes
        self.path_max_bytes = dict(path_max_bytes)

    def max_bytes_for(self, path: str) -> int:
        return self.path_max_bytes.get(path, self.default_max_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = self.max_bytes_for(scope.get("path") or "")
        declared = _declared_content_length(scope)
        if declared is not None and declared > max_bytes:
            await self._reject(scope, send, max_bytes)
            return

        received = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body") or b"")
                if received > max_bytes:
                    raise RequestBodyTooLargeError(max_bytes)
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except RequestBodyTooLargeError:
            if response_started:
                raise
            await self._reject(scope, send, max_bytes)

    async def _reject(self, scope: Scope, send: Send, max_bytes: int) -> None:
        headers = {
            name.decode("latin-1").lower(): value.decode("latin-1")
            for name, value in scope.get("headers") or ()
        }
        request_id = _safe_identifier(headers.get("x-request-id"))
        correlation_id = _safe_identifier(headers.get("x-correlation-id"))
        response = _safe_error(
            413,
            "The request body is too large.",
            PayloadTooLargeError.default_error_code,
            correlation_id,
        )
        _apply_security_headers(
            response,
            request_id=request_id,
            correlation_id=correlation_id,
            settings=self.settings,
        )
        await response(scope, _receive_nothing, send)


def upload_request_limits(settings: WebSettings) -> dict[str, int]:
    """Per-path body caps for the multi-file upload routes."""
    per_file = settings.extraction_upload_max_bytes
    return {
        "/policies/process/uploads": (
            EXTRACTION_UPLOAD_MAX_FILES * per_file + _UPLOAD_FORM_OVERHEAD_BYTES
        ),
        "/admin/evaluation-corpus/uploads": (
            CORPUS_UPLOAD_MAX_FILES * per_file + _UPLOAD_FORM_OVERHEAD_BYTES
        ),
        "/admin/document-verification": DEFAULT_MAX_PDF_BYTES + _UPLOAD_FORM_OVERHEAD_BYTES,
    }


def install_security_middleware(app, settings: WebSettings) -> None:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

    @app.middleware("http")
    async def request_security(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _safe_identifier(request.headers.get("X-Request-ID"))
        correlation_id = _safe_identifier(request.headers.get("X-Correlation-ID"))
        request.state.request_id = request_id
        request.state.correlation_id = correlation_id
        request.state.context = RequestContext(
            request_id=request_id,
            correlation_id=correlation_id,
        )
        request.state.web_session = None

        # Static assets never need auth identity; skip the per-request session DB hit.
        is_static = request.url.path.startswith("/static/")
        raw_token = None if is_static else request.cookies.get(settings.session_cookie_name)
        if raw_token:
            with request.app.state.runtime.unit_of_work() as uow:
                service = request.app.state.runtime.web_sessions(
                    uow.session,
                    absolute_hours=settings.session_absolute_hours,
                    idle_minutes=settings.session_idle_minutes,
                )
                resolved = service.resolve(raw_token, touch=request.url.path not in PASSIVE_PATHS)
                if resolved is not None:
                    actor = AuditActor(
                        user_id=resolved.app_user_id,
                        email=resolved.email,
                        role=resolved.role.value,
                    )
                    request.state.context = RequestContext.from_actor(
                        actor,
                        role=resolved.role,
                        request_id=request_id,
                        correlation_id=correlation_id,
                        recent_authenticated_at=resolved.recently_authenticated_at,
                    )
                    request.state.web_session = resolved
                    # Persist the sliding idle timeout only when resolve changed it.
                    # Most navigations are read-only and should not issue a COMMIT.
                    if uow.session.dirty:
                        uow.commit()

        rate_result: RateLimitResult | None = None
        if request.method == "GET" and request.url.path in _PREAUTH_RATE_LIMITED_GETS:
            client_host = request.client.host if request.client is not None else None
            result = await request.app.state.rate_limiter.check(
                rate_limit_key(user_id=None, client_host=client_host, scope="auth"),
                limit=settings.auth_rate_limit,
                window_seconds=60,
            )
            rate_result = result
            if not result.allowed:
                response = _safe_error(
                    429,
                    "Too many sign-in attempts. Try again later.",
                    "rate_limit.exceeded",
                    correlation_id,
                )
                response.headers["Retry-After"] = str(result.retry_after)
            else:
                response = await call_next(request)
        elif request.method in _UNSAFE_METHODS:
            web_session = request.state.web_session
            client_host = request.client.host if request.client is not None else None
            result = await request.app.state.rate_limiter.check(
                rate_limit_key(
                    user_id=request.state.context.user_id,
                    client_host=client_host,
                    scope="mutation",
                ),
                limit=settings.mutation_rate_limit,
                window_seconds=60,
            )
            rate_result = result
            if not result.allowed:
                response = _safe_error(
                    429,
                    "Too many requests. Try again later.",
                    "rate_limit.exceeded",
                    correlation_id,
                )
                response.headers["Retry-After"] = str(result.retry_after)
            elif request.url.path in _PREAUTH_MUTATIONS:
                response = await call_next(request)
            elif web_session is None:
                response = unauthorized_response(request, correlation_id=correlation_id)
            elif not _csrf_origin_allowed(request, settings):
                response = _safe_error(
                    403,
                    "The request origin is not allowed.",
                    "csrf.invalid_origin",
                    correlation_id,
                )
            elif request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
                response = _safe_error(
                    403,
                    "Cross-site requests are not allowed.",
                    "csrf.cross_site",
                    correlation_id,
                )
            else:
                supplied_token = request.headers.get("X-CSRF-Token")
                content_type = request.headers.get("Content-Type", "").split(";", 1)[0]
                if not supplied_token and content_type == "application/x-www-form-urlencoded":
                    form = parse_qs((await request.body()).decode("utf-8", errors="replace"))
                    supplied_token = (form.get("_csrf") or [None])[0]
                elif not supplied_token and content_type == "multipart/form-data":
                    form = await request.form(
                        max_files=_CSRF_FORM_MAX_FILES, max_fields=_CSRF_FORM_MAX_FIELDS
                    )
                    raw_token_value = form.get("_csrf")
                    supplied_token = None if raw_token_value is None else str(raw_token_value)
                with request.app.state.runtime.unit_of_work() as uow:
                    service = request.app.state.runtime.web_sessions(uow.session)
                    valid_csrf = service.validate_csrf(web_session, supplied_token)
                if not valid_csrf:
                    response = _safe_error(
                        403,
                        "The security token is invalid or expired.",
                        "csrf.invalid",
                        correlation_id,
                    )
                else:
                    response = await call_next(request)
        else:
            response = await call_next(request)

        if raw_token and request.state.web_session is None:
            clear_session_cookie(response, settings)
        if rate_result is not None:
            response.headers["X-RateLimit-Limit"] = str(rate_result.limit)
            response.headers["X-RateLimit-Remaining"] = str(rate_result.remaining)
        _apply_security_headers(
            response,
            request_id=request_id,
            correlation_id=correlation_id,
            settings=settings,
        )
        if raw_token and "Cache-Control" not in response.headers:
            # Anything rendered for a signed-in browser must not outlive the
            # session in a shared browser's disk or back/forward cache.
            response.headers["Cache-Control"] = "private, no-store"
        return response

    # Added last so it wraps request_security: the byte cap must run before the
    # CSRF fallback buffers a body or spools a multipart form.
    app.add_middleware(
        BodyLimitMiddleware,
        settings=settings,
        path_max_bytes=upload_request_limits(settings),
    )
