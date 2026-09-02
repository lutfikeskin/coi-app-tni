"""Capture sanitized Streamlit and web visual-parity reference screenshots.

The script uses the deterministic browser-test seed, starts both local frontends,
and writes ignored artifacts under output/playwright/streamlit-parity/.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import shutil
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import Page, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
E2E_DIR = ROOT / "tests" / "e2e"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(E2E_DIR))

from support.seed import LOCAL_PASSWORD, POLICY_NUMBER, seed_e2e_database  # noqa: E402


WEB_PAGES = {
    "dashboard": "/dashboard",
    "process-policies": "/policies/process",
    "database": "/database/policies",
    "customers": "/database/customers",
    "reports": "/database/reports",
    "create-coi": f"/coi/create?query={POLICY_NUMBER}",
    "bitrix": "/admin/bitrix-premiums",
    "telemetry": "/admin/telemetry",
    "evaluation-corpus": "/admin/evaluation-corpus",
    "audit": "/admin/audit-log",
    "settings": "/admin/settings",
}
STREAMLIT_PAGES = (
    "Dashboard",
    "Process Policies",
    "Database",
    "Create COI",
    "Bitrix Premiums",
    "Telemetry",
    "Audit Log",
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait(url: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except (URLError, OSError, TimeoutError):
            time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}")


def _shot(page: Page, path: Path) -> None:
    page.wait_for_timeout(350)
    page.screenshot(path=str(path), full_page=True)


def _capture_web(page: Page, base_url: str, output: Path) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{base_url}/")
    _shot(page, output / "web-auth-1440.png")
    page.locator("#password").fill(LOCAL_PASSWORD)
    page.get_by_role("button", name="Sign in locally").click()
    page.wait_for_url("**/dashboard")

    create_coi_url = f"{base_url}{WEB_PAGES['create-coi']}"
    for name, route in WEB_PAGES.items():
        page.goto(f"{base_url}{route}")
        page.wait_for_selector("h1", state="visible")
        if name == "create-coi":
            page.locator("#create-coi-query").click()
            option = page.locator(
                "#create-coi-search-results .coi-combobox-option",
                has_text=POLICY_NUMBER,
            ).first
            option.wait_for(state="visible")
            option.click()
            page.locator(".coi-selected-policy-summary").wait_for(state="visible")
            create_coi_url = page.url
        _shot(page, output / f"web-{name}-1440.png")

    for width, height, suffix in ((768, 759, "768"), (375, 812, "375")):
        page.set_viewport_size({"width": width, "height": height})
        page.goto(f"{base_url}/dashboard")
        _shot(page, output / f"web-dashboard-{suffix}.png")
    page.set_viewport_size({"width": 768, "height": 759})
    page.goto(f"{base_url}/dashboard")
    page.evaluate("document.documentElement.style.zoom = '2'")
    _shot(page, output / "web-dashboard-200-percent.png")

    for width, height, suffix in ((768, 759, "768"), (375, 812, "375")):
        page.set_viewport_size({"width": width, "height": height})
        page.goto(create_coi_url)
        page.get_by_role("heading", name="Create COI", exact=True).wait_for()
        _shot(page, output / f"web-create-coi-{suffix}.png")
    page.set_viewport_size({"width": 768, "height": 759})
    page.goto(create_coi_url)
    page.evaluate("document.documentElement.style.zoom = '2'")
    _shot(page, output / "web-create-coi-200-percent.png")


def _wait_for_streamlit_navigation(page: Page, label: str) -> None:
    """Wait past the component click and the Streamlit rerun it initiates."""
    page.locator('[data-testid="stAppViewContainer"]').wait_for(state="visible")
    page.locator('[data-testid="stStatusWidget"]').wait_for(
        state="hidden", timeout=15_000
    )
    if label == "Create COI":
        page.get_by_role("heading", name="Create COI", exact=True).wait_for(
            state="visible", timeout=15_000
        )
        page.get_by_text("Policy Database", exact=True).wait_for(
            state="hidden", timeout=15_000
        )
    page.wait_for_timeout(500)


def _capture_streamlit(page: Page, base_url: str, output: Path) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(base_url)
    password = page.get_by_role("textbox", name="Password")
    password.wait_for(state="visible")
    _shot(page, output / "streamlit-auth-1440.png")
    password.fill(LOCAL_PASSWORD)
    page.get_by_role("button", name="Continue").click()
    page.wait_for_function(
        "() => !document.querySelector('input[aria-label=\"Password\"]')"
    )
    page.wait_for_timeout(1200)
    menu_frame = next(
        (
            frame
            for frame in page.frames
            if frame != page.main_frame
            and frame.get_by_text("Dashboard", exact=True).count()
        ),
        None,
    )
    if menu_frame is None:
        raise RuntimeError("Streamlit navigation component did not become available")

    for label in STREAMLIT_PAGES:
        menu_frame.get_by_text(label, exact=True).click()
        _wait_for_streamlit_navigation(page, label)
        _shot(page, output / f"streamlit-{label.lower().replace(' ', '-')}-1440.png")

    menu_frame.get_by_text("Dashboard", exact=True).click()
    for width, height, suffix in ((768, 759, "768"), (375, 812, "375")):
        page.set_viewport_size({"width": width, "height": height})
        _shot(page, output / f"streamlit-dashboard-{suffix}.png")
    page.set_viewport_size({"width": 768, "height": 759})
    page.evaluate("document.documentElement.style.zoom = '2'")
    _shot(page, output / "streamlit-dashboard-200-percent.png")

    page.evaluate("document.documentElement.style.zoom = '1'")
    menu_frame.get_by_text("Create COI", exact=True).click()
    _wait_for_streamlit_navigation(page, "Create COI")
    for width, height, suffix in ((768, 759, "768"), (375, 812, "375")):
        page.set_viewport_size({"width": width, "height": height})
        _shot(page, output / f"streamlit-create-coi-{suffix}.png")
    page.set_viewport_size({"width": 768, "height": 759})
    page.evaluate("document.documentElement.style.zoom = '2'")
    _shot(page, output / "streamlit-create-coi-200-percent.png")


def main() -> int:
    output = ROOT / "output" / "playwright" / "streamlit-parity"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="coi-visual-parity-") as temporary:
        work = Path(temporary)
        database = work / "parity.db"
        artifact_dir = work / "artifacts"
        secrets_file = work / "parity-secrets.toml"
        secrets_file.write_text(
            f'APP_PASSWORD = "{LOCAL_PASSWORD}"\n', encoding="utf-8"
        )
        shutil.copytree(ROOT / "assets", work / "assets")
        seed_e2e_database(db_path=database, artifact_dir=artifact_dir)
        web_port, streamlit_port = _free_port(), _free_port()
        web_url = f"http://127.0.0.1:{web_port}"
        streamlit_url = f"http://127.0.0.1:{streamlit_port}"
        env = os.environ.copy()
        env.update(
            {
                "APP_ENV": "development",
                "APP_PASSWORD": LOCAL_PASSWORD,
                "SQLITE_DB_PATH": str(database),
                "WEB_PUBLIC_ORIGIN": web_url,
                "WEB_LOCAL_ADMIN_EMAIL": "local-admin@localhost",
                "WEB_ARTIFACT_DIR": str(artifact_dir),
                "WEB_EXTRACTION_JOBS_INLINE": "1",
                "WEB_REPORT_JOBS_INLINE": "1",
                "PYTHONPATH": str(ROOT),
            }
        )
        env.pop("DATABASE_URL", None)
        commands = (
            [sys.executable, "-m", "uvicorn", "web.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(web_port)],
            [sys.executable, "-m", "streamlit", "run", str(ROOT / "app.py"), "--server.headless=true", f"--server.port={streamlit_port}", "--server.address=127.0.0.1", "--browser.gatherUsageStats=false", f"--secrets.files={secrets_file}"],
        )
        processes = [
            subprocess.Popen(commands[0], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT),
            subprocess.Popen(commands[1], cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT),
        ]
        try:
            _wait(f"{web_url}/health/live")
            _wait(streamlit_url)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge", headless=True)
                try:
                    _capture_web(browser.new_page(), web_url, output)
                    _capture_streamlit(browser.new_page(), streamlit_url, output)
                finally:
                    browser.close()
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
        print(f"Captured sanitized parity references in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
