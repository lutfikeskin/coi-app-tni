"""Shared Playwright assertions for web E2E tests."""

from __future__ import annotations

from playwright.sync_api import Page

FORBIDDEN_MARKERS = (
    "raw_model",
    "api_key",
    "GEMINI_API_KEY",
    "webhook",
    "storage_key",
    "SECRET_MODEL_TEXT",
)

ERROR_PAYLOAD_MARKERS = (
    "csrf.invalid_origin",
    "csrf.invalid",
    "auth.unauthorized",
    "auth.missing_capability",
)


_IGNORED_CONSOLE_SUBSTRINGS = (
    "favicon.ico",
    "Failed to load resource: the server responded with a status of 404",
    "Content Security Policy directive",
    "violates the following Content Security Policy",
)


def attach_console_collector(page: Page) -> list[str]:
    errors: list[str] = []

    def _on_console(msg) -> None:
        if msg.type != "error":
            return
        text = msg.text
        if any(fragment in text for fragment in _IGNORED_CONSOLE_SUBSTRINGS):
            return
        errors.append(text)

    page.on("console", _on_console)
    return errors


def assert_no_console_errors(errors: list[str]) -> None:
    assert not errors, f"Unexpected browser console errors: {errors}"


def assert_no_forbidden_markers(page: Page) -> None:
    body = page.content()
    for marker in FORBIDDEN_MARKERS:
        assert marker not in body, f"Forbidden marker leaked into page: {marker}"


def assert_no_csrf_json_error(page: Page) -> None:
    body = page.content()
    for marker in ERROR_PAYLOAD_MARKERS:
        assert marker not in body, f"Unexpected error payload visible: {marker}"
