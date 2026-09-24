"""Per-browser list view preferences (sort order, grouping) kept in a cookie.

Only allowlisted, non-sensitive view options are stored. Search terms and
filters are never persisted, so returning to a list shows every record.
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import parse_qsl, urlencode

from fastapi import Request, Response

from web.settings import WebSettings

POLICY_VIEW_COOKIE = "tni_policies_view"
CUSTOMER_VIEW_COOKIE = "tni_customers_view"
_MAX_AGE_SECONDS = 180 * 24 * 3600


def read_view_preferences(
    request: Request,
    cookie_name: str,
    allowed: Mapping[str, frozenset[str]],
) -> dict[str, str]:
    """Return the stored preferences that are still allowlisted values."""
    raw = request.cookies.get(cookie_name, "")
    stored = dict(parse_qsl(raw[:512], keep_blank_values=False))
    return {key: value for key, value in stored.items() if key in allowed and value in allowed[key]}


def remember_view_preferences(
    response: Response,
    cookie_name: str,
    values: Mapping[str, str],
    settings: WebSettings,
) -> None:
    response.set_cookie(
        key=cookie_name,
        value=urlencode(dict(values)),
        max_age=_MAX_AGE_SECONDS,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
        path="/database",
    )


def has_explicit_view_params(request: Request, keys: frozenset[str]) -> bool:
    return any(key in request.query_params for key in keys)
