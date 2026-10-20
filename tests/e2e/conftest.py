"""Session-scoped live FastAPI server and Playwright fixtures for browser E2E."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest

_E2E_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _E2E_DIR.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_E2E_DIR) not in sys.path:
    sys.path.insert(0, str(_E2E_DIR))

from support.auth import inject_session_cookie, login_as_admin, login_as_operator
from support.seed import LOCAL_PASSWORD, seed_e2e_database
from support.server_env import server_env

REPO_ROOT = _REPO_ROOT


@pytest.fixture(scope="session")
def browser_channel():
    """Prefer system Edge on Windows; set PLAYWRIGHT_BROWSER_CHANNEL to override.

    Use PLAYWRIGHT_BROWSER_CHANNEL=none with a bundled Chromium install
    (`python -m playwright install chromium`) when Edge is unavailable.
    """
    explicit = (os.environ.get("PLAYWRIGHT_BROWSER_CHANNEL") or "").strip().lower()
    if explicit in {"", "auto"}:
        return "msedge" if os.name == "nt" else None
    if explicit in {"none", "bundled", "chromium"}:
        return None
    return explicit


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_health(base_url: str, *, timeout_seconds: float = 45.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urlopen(f"{base_url}/health/live", timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, OSError, TimeoutError) as exc:
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"Web server did not become ready at {base_url}: {last_error}")


@pytest.fixture(scope="session")
def e2e_env(tmp_path_factory: pytest.TempPathFactory):
    work = tmp_path_factory.mktemp("web-e2e")
    db_path = work / "e2e.db"
    artifact_dir = work / "artifacts"
    holders_path = work / "coi_holders.json"
    # The certificate-holder library lives in the database; the browser tests
    # seed their own holders, so the file library starts empty.
    holders_path.write_text("[]", encoding="utf-8")
    e2e_database_url = (os.environ.get("E2E_DATABASE_URL") or "").strip() or None
    seed = seed_e2e_database(
        db_path=db_path,
        artifact_dir=artifact_dir,
        database_url=e2e_database_url,
    )
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    # Allowlisted inheritance only: the developer shell or CI runner must not
    # hand the server its S3, Redis, provider, or CRM configuration.
    env = server_env(
        APP_ENV="development",
        APP_PASSWORD=LOCAL_PASSWORD,
        WEB_PUBLIC_ORIGIN=base_url,
        WEB_EXTRACTION_JOBS_INLINE="1",
        WEB_REPORT_JOBS_INLINE="1",
        WEB_ARTIFACT_DIR=str(artifact_dir),
        COI_HOLDERS_PATH=str(holders_path),
        WEB_LOCAL_ADMIN_EMAIL="local-admin@localhost",
        WEB_MUTATION_RATE_LIMIT="1000",
        # Inbox triage stays off; the mailbox name scopes its review page.
        INBOX_TRIAGE_MAILBOX="sales@example.com",
    )
    if e2e_database_url:
        env["DATABASE_URL"] = e2e_database_url
    else:
        env["SQLITE_DB_PATH"] = str(db_path)

    python = sys.executable
    log_path = work / "uvicorn.log"
    log_handle = log_path.open("wb")
    process = subprocess.Popen(
        [
            python,
            "-m",
            "uvicorn",
            "web.app:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        _wait_for_health(base_url)
    except Exception:
        log_handle.flush()
        process.kill()
        process.wait(timeout=10)
        log_handle.close()
        raise RuntimeError(
            f"Failed to start E2E server.\n{log_path.read_text(encoding='utf-8', errors='replace')[-8000:]}"
        ) from None

    yield {
        "base_url": base_url,
        "seed": seed,
        "process": process,
        "db_path": db_path,
        "database_url": e2e_database_url or f"sqlite:///{db_path}",
        "artifact_dir": artifact_dir,
        "log_path": log_path,
    }

    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log_handle.close()


@pytest.fixture(scope="session")
def base_url(e2e_env) -> str:
    return e2e_env["base_url"]


@pytest.fixture(scope="session")
def e2e_seed(e2e_env):
    return e2e_env["seed"]


@pytest.fixture
def admin_page(page, base_url):
    page.set_default_timeout(20_000)
    login_as_admin(page, base_url)
    return page


@pytest.fixture
def operator_page(page, base_url, e2e_seed):
    page.set_default_timeout(20_000)
    login_as_operator(page, base_url, raw_token=e2e_seed.operator_session_token)
    return page


@pytest.fixture
def fresh_page(page, base_url):
    """Unauthenticated page rooted at the E2E origin."""
    page.set_default_timeout(20_000)
    page.goto(f"{base_url}/")
    return page


# Re-export for tests that need cookie injection without full login helpers.
__all__ = [
    "admin_page",
    "base_url",
    "e2e_env",
    "e2e_seed",
    "fresh_page",
    "inject_session_cookie",
    "operator_page",
]
