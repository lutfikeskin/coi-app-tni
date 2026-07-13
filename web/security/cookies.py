"""Central browser session cookie issuance and deletion."""

from __future__ import annotations

from fastapi import Response

from web.settings import WebSettings


def set_session_cookie(response: Response, raw_token: str, settings: WebSettings) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        max_age=settings.session_absolute_hours * 3600,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, settings: WebSettings) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
        path="/",
    )
