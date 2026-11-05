"""Which origins may drive this app, and a guard for GETs that change state.

The CSRF middleware checks ``Origin`` on unsafe methods. A few GET routes also
record something (the first download of a letter is its issuance), and a
SameSite=Lax cookie rides along on a cross-site top-level GET. Those routes
use :func:`require_same_origin_navigation`.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from core.application.errors import ForbiddenError
from web.settings import WebSettings

# Fetch Metadata values a cross-site page cannot produce: a navigation from one
# of our own pages, or one the user started (address bar, bookmark).
_FIRST_PARTY_FETCH_SITES = frozenset({"same-origin", "none"})


def normalize_origin(origin: str) -> str:
    return origin.rstrip("/")


def _origin_from_url_parts(scheme: str, hostname: str | None, port: int | None) -> str:
    if not hostname:
        return ""
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        return normalize_origin(f"{scheme}://{hostname}:{port}")
    return normalize_origin(f"{scheme}://{hostname}")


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
    aliases = {normalize_origin(origin)}
    if parsed.hostname == "localhost":
        aliases.add(normalize_origin(f"{parsed.scheme}://127.0.0.1{port_suffix}"))
    elif parsed.hostname == "127.0.0.1":
        aliases.add(normalize_origin(f"{parsed.scheme}://localhost{port_suffix}"))
    return aliases


def allowed_origins(request: Request, settings: WebSettings) -> set[str | None]:
    """Origins treated as this app; ``None`` stands for a request without one."""
    allowed: set[str | None] = {None, normalize_origin(settings.public_origin)}
    if settings.is_production:
        return allowed
    for origin in (
        _request_base_origin(request),
        normalize_origin(settings.public_origin),
    ):
        if origin:
            allowed.update(_dev_origin_aliases(origin))
    return allowed


def _referer_origin(referer: str) -> str:
    try:
        parsed = urlsplit(referer)
        port = parsed.port
    except ValueError:
        return "invalid"
    if not parsed.scheme or not parsed.hostname:
        return "invalid"
    return _origin_from_url_parts(parsed.scheme, parsed.hostname, port)


def first_party_navigation(request: Request, settings: WebSettings) -> bool:
    """True unless the request shows signs of being started by another site.

    Every supported browser sends ``Sec-Fetch-Site``; only ``same-origin`` and
    ``none`` pass (``same-site`` is refused: a sibling subdomain is not this
    app). Without that header (an old browser, or a script holding the session
    cookie) an ``Origin`` or ``Referer`` naming another origin is refused and a
    request carrying neither is allowed. Pages send ``Referrer-Policy:
    same-origin``, so our own links keep their ``Referer``.
    """
    fetch_site = request.headers.get("Sec-Fetch-Site")
    if fetch_site is not None:
        return fetch_site.strip().lower() in _FIRST_PARTY_FETCH_SITES
    allowed = allowed_origins(request, settings)
    origin = request.headers.get("Origin")
    if origin is not None and normalize_origin(origin) not in allowed:
        return False
    referer = request.headers.get("Referer")
    return not referer or _referer_origin(referer) in allowed


def require_same_origin_navigation(request: Request) -> None:
    """Dependency for GET routes that change state: refuse cross-site starts."""
    if not first_party_navigation(request, request.app.state.web_settings):
        raise ForbiddenError(
            "Start this download from the app: open the preview and choose Download PDF.",
            error_code="csrf.cross_site_navigation",
        )
