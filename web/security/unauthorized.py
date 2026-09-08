"""Browser vs machine handling for unauthenticated requests."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from web.security.return_to import safe_return_target

_HTML_ACCEPT = "text/html"
_HX_REQUEST = "HX-Request"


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


def sign_in_location(request: Request, *, session_ended: bool) -> str:
    next_target = safe_return_target(_requested_path(request))
    params: dict[str, str] = {"next": next_target}
    if session_ended:
        params["error"] = "session_expired"
    return "/?" + urlencode(params)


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
