"""Rust strangler smoke: local login → dashboard with shared static assets.

Runs against `tni-web` (prefers :8081) while the default Python E2E suite keeps
using uvicorn via `conftest.py`. This module **overrides** the session `base_url`
fixture so pytest-playwright's `page` does not boot the Python server.

Coexistence: develop the full app with Python on :8080; this smoke only starts Rust.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect
from support.assertions import assert_no_console_errors, attach_console_collector
from support.auth import login_with_password
from support.rust_server import start_rust_web, stop_rust_web
from support.seed import LOCAL_PASSWORD

pytestmark = [pytest.mark.e2e, pytest.mark.e2e_rust]


@pytest.fixture(scope="session")
def rust_e2e_env(tmp_path_factory: pytest.TempPathFactory):
    work = tmp_path_factory.mktemp("rust-web-e2e")
    prefer = 8081
    raw = (os.environ.get("E2E_RUST_PORT") or "").strip()
    if raw:
        prefer = int(raw)
    handle = start_rust_web(work=work, prefer_port=prefer)
    try:
        yield handle
    finally:
        stop_rust_web(handle)


@pytest.fixture(scope="session")
def base_url(rust_e2e_env) -> str:
    """Override conftest uvicorn `base_url` so `page` targets Rust only."""

    return str(rust_e2e_env["base_url"])


def test_rust_local_login_dashboard_and_static(page, base_url: str):
    """PC-00-style local login against Rust, plus shared /static CSS check."""

    errors = attach_console_collector(page)
    page.set_default_timeout(30_000)
    page.goto(f"{base_url}/")
    expect(page.get_by_text("Customer Account Hub", exact=True)).to_be_visible()
    expect(page.locator("#password")).to_be_visible()
    expect(page.get_by_role("button", name="Sign in locally")).to_be_visible()

    css = page.request.get(f"{base_url}/static/css/tokens.css")
    assert css.status == 200, css.status
    assert "text/css" in (css.headers.get("content-type") or "")

    login_with_password(page, base_url, password=LOCAL_PASSWORD)
    page.wait_for_url("**/dashboard")
    expect(page.get_by_role("heading", name="Dashboard")).to_be_visible()
    expect(page.locator(".rail")).to_be_visible()
    shell_css = page.request.get(f"{base_url}/static/css/shell.css")
    assert shell_css.status == 200, shell_css.status
    assert_no_console_errors(errors)


def test_rust_process_policies_empty_shell(page, base_url: str):
    """High-value ported page: Process Policies empty/degraded shell on Rust :8081."""

    errors = attach_console_collector(page)
    page.set_default_timeout(30_000)
    login_with_password(page, base_url, password=LOCAL_PASSWORD)
    page.goto(f"{base_url}/policies/process")
    expect(page.get_by_role("heading", name="Process Policies")).to_be_visible()
    expect(page.get_by_text("Waiting for uploads", exact=False)).to_be_visible()
    css = page.request.get(f"{base_url}/static/css/process-policies.css")
    assert css.status == 200, css.status
    assert_no_console_errors(errors)
