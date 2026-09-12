"""Small helpers for negotiating HTMX 2 and HTMX 4 responses."""

from __future__ import annotations

from starlette.requests import Request

HTMX_VARY_HEADERS = (
    "HX-Request, HX-Request-Type, HX-Target, HX-Boosted, "
    "HX-History-Restore-Request"
)


def is_htmx_request(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


def hx_target_id(request: Request) -> str:
    """Return the target id from legacy ids, #ids, or HTMX 4 tag#id values."""
    raw = (request.headers.get("HX-Target") or "").strip()
    if "#" in raw:
        return raw.rsplit("#", 1)[1]
    return raw


def wants_partial_page(request: Request) -> bool:
    """Whether a page route should select its fragment representation."""
    if not is_htmx_request(request):
        return False
    if request.headers.get("HX-History-Restore-Request", "").lower() == "true":
        return False
    if request.headers.get("HX-Boosted", "").lower() == "true":
        return False
    return request.headers.get("HX-Request-Type", "").lower() != "full"


def wants_fragment_response(request: Request) -> bool:
    """Preserve mutation fragments while negotiating page GET representations."""
    if request.method != "GET":
        return is_htmx_request(request)
    return wants_partial_page(request)

