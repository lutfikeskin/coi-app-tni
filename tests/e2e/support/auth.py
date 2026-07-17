"""Browser authentication helpers for web E2E tests."""

from __future__ import annotations

from playwright.sync_api import Page

from support.seed import LOCAL_PASSWORD


def login_with_password(page: Page, base_url: str, *, password: str = LOCAL_PASSWORD) -> None:
    """Sign in via the local development password form (always grants local admin)."""
    page.set_default_timeout(20_000)
    page.goto(f"{base_url}/")
    if "/dashboard" in page.url:
        return
    page.wait_for_selector("#password", state="visible")
    page.fill("#password", password)
    page.get_by_role("button", name="Sign in locally").click()
    page.wait_for_url("**/dashboard")


def login_as_admin(page: Page, base_url: str) -> None:
    login_with_password(page, base_url)


def inject_session_cookie(
    page: Page,
    *,
    base_url: str,
    raw_token: str,
) -> None:
    """Attach a pre-seeded web session cookie (used for non-admin operator coverage)."""
    from urllib.parse import urlsplit

    host = urlsplit(base_url).hostname or "127.0.0.1"
    page.context.add_cookies(
        [
            {
                "name": "coi_session",
                "value": raw_token,
                "domain": host,
                "path": "/",
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ]
    )


def login_as_operator(page: Page, base_url: str, *, raw_token: str) -> None:
    """Operator login: password form always creates admin, so inject a seeded session."""
    page.set_default_timeout(20_000)
    inject_session_cookie(page, base_url=base_url, raw_token=raw_token)
    page.goto(f"{base_url}/dashboard")
    page.wait_for_selector("h1", state="visible")
    assert "Dashboard" in page.content()
