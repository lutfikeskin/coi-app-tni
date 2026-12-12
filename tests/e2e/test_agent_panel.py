"""In-app assistant panel in a real browser, driven by a scripted fake model."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

import pytest
from playwright.sync_api import expect
from support.assertions import attach_console_collector

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def agent_server(tmp_path_factory):
    sys.path.insert(0, str(ROOT))
    from core.application.web_sessions import WebSessionService
    from core.database import AppUser, CoiHolder, init_db
    from core.platform.unit_of_work import UnitOfWork
    from tests.agent_support import seed_policies

    work = tmp_path_factory.mktemp("agent-e2e")
    db_path = work / "agent.db"
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    with UnitOfWork(engine) as uow:
        user = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.add(
            CoiHolder(
                tenant_id=1,
                name="HH EXPRESS INC",
                name_key="hh express inc",
                address="6741 Ringgold Rd, Ste C",
                city="Chattanooga",
                state="TN",
                zip="37412",
                email="",
            )
        )
        uow.session.flush()
        token = WebSessionService(uow.session).create(int(user.id)).raw_token
        uow.commit()
    engine.dispose()
    port = _port()
    base_url = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "APP_ENV": "development",
        "SQLITE_DB_PATH": str(db_path),
        "WEB_PUBLIC_ORIGIN": base_url,
        "AGENT_ENABLED": "true",
        "AGENT_MODEL": "fake",
        "WEB_MUTATION_RATE_LIMIT": "1000",
    }
    # The spawned server must not inherit production services or provider keys.
    for name in list(env):
        if name in {"DATABASE_URL", "REDIS_URL", "GEMINI_API_KEY"} or name.startswith(
            ("WEB_S3_", "BITRIX_", "GOOGLE_", "GMAIL_", "TELEMETRY_")
        ):
            env.pop(name, None)
    log = (work / "server.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "tests/e2e/support/agent_server.py"), str(port)],
        cwd=str(ROOT),
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 45
    while time.time() < deadline:
        try:
            with urlopen(f"{base_url}/health/live", timeout=2):
                break
        except OSError:
            time.sleep(0.25)
    yield {"base_url": base_url, "token": token, "ids": ids}
    process.terminate()
    process.wait(timeout=10)
    log.close()


@pytest.fixture
def agent_page(page, agent_server):
    page.set_default_timeout(20_000)
    page.context.add_cookies(
        [
            {
                "name": "coi_session",
                "value": agent_server["token"],
                "domain": "127.0.0.1",
                "path": "/",
            }
        ]
    )
    return page


def _ask(page, text):
    page.fill("#agent-input", text)
    page.keyboard.press("Enter")


def test_answer_streams_and_the_panel_survives_boosted_navigation(agent_page, agent_server):
    errors = attach_console_collector(agent_page)
    agent_page.goto(f"{agent_server['base_url']}/dashboard")
    agent_page.click("#agent-launcher")
    _ask(agent_page, "Find Rebber's policies")
    answer = agent_page.locator(".agent-message.is-assistant:not(.is-streaming)").last
    expect(answer).to_contain_text("Found 2 policies")
    expect(answer.locator("strong")).to_have_text("2 policies")
    source = agent_page.locator(".agent-source", has_text="9300217157").first
    expect(source).to_be_visible()
    source.click()
    agent_page.wait_for_url("**/database/policies/*")
    expect(agent_page.locator("#agent-panel")).to_be_visible()
    expect(agent_page.locator(".agent-message.is-user")).to_have_count(1)
    expect(agent_page.locator("#agent-context")).to_be_visible()
    agent_page.reload()
    expect(agent_page.locator("#agent-panel")).to_be_visible()
    expect(agent_page.locator(".agent-message.is-assistant").last).to_contain_text(
        "Found 2 policies"
    )
    assert not errors


def test_coi_card_enables_after_the_reply_and_generates_once(agent_page, agent_server):
    agent_page.goto(f"{agent_server['base_url']}/dashboard")
    if agent_page.locator("#agent-panel").is_hidden():
        agent_page.click("#agent-launcher")
    agent_page.click("#agent-new")
    _ask(agent_page, "Prepare a COI for 9300217157 to HH Express")
    button = agent_page.locator(".agent-action button", has_text="Generate COI")
    expect(button).to_be_visible()
    expect(button).to_be_disabled()
    expect(button).to_be_enabled(timeout=15_000)
    expect(agent_page.locator(".agent-action dd.agent-action-long")).to_be_visible()
    button.click()
    expect(
        agent_page.locator(".agent-action .agent-action-status", has_text="Done.")
    ).to_be_visible()
    expect(agent_page.locator(".agent-source", has_text="View COI PDF")).to_be_visible()
    expect(agent_page.locator(".agent-source", has_text="Download COI")).to_be_visible()


def test_text_streamed_before_a_refusal_does_not_stay_as_an_answer(agent_page, agent_server):
    agent_page.goto(f"{agent_server['base_url']}/dashboard")
    if agent_page.locator("#agent-panel").is_hidden():
        agent_page.click("#agent-launcher")
    agent_page.click("#agent-new")
    _ask(agent_page, "Decline this one")
    partial = agent_page.locator(".agent-message.is-assistant", has_text="start of an answer")
    expect(partial).to_be_visible()
    expect(agent_page.locator(".agent-error-line").last).to_have_text(
        "The AI service declined to answer this request."
    )
    expect(partial).to_have_count(0)


def test_a_card_replaced_in_the_same_reply_is_marked_at_once(agent_page, agent_server):
    agent_page.goto(f"{agent_server['base_url']}/dashboard")
    if agent_page.locator("#agent-panel").is_hidden():
        agent_page.click("#agent-launcher")
    agent_page.click("#agent-new")
    _ask(agent_page, "Prepare that certificate twice")
    cards = agent_page.locator(".agent-action")
    expect(cards).to_have_count(2)
    replaced = cards.first.locator(".agent-action-status", has_text="Replaced by a newer")
    expect(replaced).to_be_visible()
    expect(cards.first.locator("button")).to_have_count(0)
    expect(cards.last.locator("button", has_text="Generate COI")).to_be_enabled(timeout=15_000)


def test_escape_dismisses_history_before_closing_panel(agent_page, agent_server):
    errors = attach_console_collector(agent_page)
    agent_page.goto(f"{agent_server['base_url']}/dashboard")
    if agent_page.locator("#agent-panel").is_hidden():
        agent_page.click("#agent-launcher")
    expect(agent_page.locator("#agent-panel")).to_be_visible()

    history_toggle = agent_page.locator("#agent-history-toggle")
    history_nav = agent_page.locator("#agent-history")
    history_toggle.click()
    expect(history_nav).to_be_visible()
    expect(history_toggle).to_have_attribute("aria-expanded", "true")

    # First Escape closes the history drawer only and keeps the assistant open.
    agent_page.keyboard.press("Escape")
    expect(history_nav).to_be_hidden()
    expect(history_toggle).to_have_attribute("aria-expanded", "false")
    expect(history_toggle).to_be_focused()
    expect(agent_page.locator("#agent-panel")).to_be_visible()

    # Second Escape closes the panel and returns focus to the launcher.
    agent_page.keyboard.press("Escape")
    expect(agent_page.locator("#agent-panel")).to_be_hidden()
    expect(agent_page.locator("#agent-launcher")).to_be_focused()
    assert not errors
