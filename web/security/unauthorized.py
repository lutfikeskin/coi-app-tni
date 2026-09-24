"""Browser vs machine handling for unauthenticated requests."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from web.security.return_to import extract_safe_path, safe_return_target

_HTML_ACCEPT = "text/html"
_HX_REQUEST = "HX-Request"
_FRAGMENT_SUFFIXES = ("/status", "/queue", "/search")


def _is_htmx(request: Request) -> bool:
    return request.headers.get(_HX_REQUEST, "").lower() == "true"


def _prefers_html(request: Request) -> bool:
    if _HTML_ACCEPT in request.headers.get("Accept", ""):
        return True
    mode = request.headers.get("Sec-Fetch-Mode", "").lower()
    dest = request.headers.get("Sec-Fetch-Dest", "").lower()
    return mode == "navigate" or dest == "document"


def _session_cookie_present(request: Request) -> bool:
    settings = getattr(request.app.state, "web_settings", None)
    if settings is None:
        return False
    return bool(request.cookies.get(settings.session_cookie_name))


def _requested_path(request: Request) -> str:
    path = request.url.path or "/"
    query = request.url.query
    return f"{path}?{query}" if query else path


def _is_fragment_path(path: str) -> bool:
    stripped = path.split("?", 1)[0].rstrip("/")
    return stripped.endswith(_FRAGMENT_SUFFIXES)


def _allowed_origins(request: Request) -> tuple[str, ...]:
    origins = [f"{request.url.scheme}://{request.url.netloc}"]
    settings = getattr(request.app.state, "web_settings", None)
    public_origin = getattr(settings, "public_origin", None)
    if public_origin:
        origins.append(public_origin)
    return tuple(origins)


def _browser_page(request: Request) -> str | None:
    allowed = _allowed_origins(request)
    for header in ("HX-Current-URL", "Referer"):
        path = extract_safe_path(request.headers.get(header), allowed_origins=allowed)
        if path:
            return path
    return None


def _return_target(request: Request) -> str:
    browser = _browser_page(request)
    if request.method.upper() != "GET":
        return browser or "/dashboard"
    if _is_htmx(request) and _is_fragment_path(request.url.path):
        return browser or "/dashboard"
    return safe_return_target(_requested_path(request))


def sign_in_location(request: Request, *, session_ended: bool) -> str:
    params: dict[str, str] = {"next": _return_target(request)}
    if session_ended:
        params["error"] = "session_expired"
    return "/?" + urlencode(params)


def reauthentication_response(request: Request, *, correlation_id: str) -> Response:
    """Send a signed-in user through sign-in again, then back."""
    params = {"next": _return_target(request), "reauth": "1"}
    settings = getattr(request.app.state, "web_settings", None)
    google_ready = bool(
        settings
        and settings.google_client_id
        and settings.google_client_secret
        and settings.google_redirect_uri
    )
    # Without Google (local development), show the sign-in page so the local
    # password form can renew the session.
    location = ("/auth/login?" if google_ready else "/?") + urlencode(params)
    if _is_htmx(request):
        # The client treats 401 as an authentication redirect (web/static/js/app.js).
        return Response(status_code=401, headers={"HX-Redirect": location})
    if _prefers_html(request):
        return RedirectResponse(url=location, status_code=303)
    return JSONResponse(
        status_code=403,
        content={
            "message": "Sign in again to continue.",
            "error_code": "auth.reauthentication_required",
            "correlation_id": correlation_id,
            "field_errors": [],
        },
    )


def unauthorized_response(request: Request, *, correlation_id: str) -> Response:
    session_ended = _session_cookie_present(request)
    location = sign_in_location(request, session_ended=session_ended)
    if _is_htmx(request):
        return Response(status_code=401, headers={"HX-Redirect": location})
    if _prefers_html(request):
        return RedirectResponse(url=location, status_code=303)
    return JSONResponse(
        status_code=401,
        content={
            "message": "Authentication is required.",
            "error_code": "auth.unauthorized",
            "correlation_id": correlation_id,
            "field_errors": [],
        },
    )
