"""The in-app assistant is optional: TNI Ops works with every assistant module deleted.

The check runs in a fresh interpreter that refuses to import any module named in
core/platform/plugins.py's AGENT_OWNED, the way a deleted assistant would. A new
direct import of the assistant anywhere in the core fails this test.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from core.platform.plugins import AGENT_OWNED, optional_module

ROOT = Path(__file__).resolve().parents[1]

WITHOUT_AGENT = textwrap.dedent(
    """
    import importlib.abc
    import sys

    from core.platform.plugins import AGENT_OWNED


    class Deleted(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            if any(fullname == m or fullname.startswith(m + ".") for m in AGENT_OWNED):
                raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
            return None


    sys.meta_path.insert(0, Deleted())

    from fastapi.testclient import TestClient

    from core.application.web_sessions import WebSessionService
    from core.database import AppUser, Base, init_db
    from core.platform.unit_of_work import UnitOfWork
    from web.app import create_app
    from web.security.rate_limit import MemoryRateLimiter
    from web.settings import WebSettings

    tables = set(Base.metadata.tables)
    assert not any(t.startswith(("agent_", "bitrix_bot_")) for t in tables), tables

    engine = init_db(sys.argv[1])
    with UnitOfWork(engine) as uow:
        user = AppUser(email="admin@example.com", role="admin", status="approved")
        uow.session.add(user)
        uow.session.flush()
        session = WebSessionService(uow.session).create(int(user.id))
        uow.commit()

    settings = WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        assert client.app.state.runtime.agent is None
        client.cookies.set("coi_session", session.raw_token)
        page = client.get("/dashboard")
        assert page.status_code == 200, page.status_code
        assert 'id="agent-panel"' not in page.text
        assert "/admin/assistant" not in page.text
        assert client.get("/database").status_code == 200
        assert client.get("/agent/sessions").status_code == 404
        assert client.get("/admin/assistant").status_code == 404

    from worker.tasks import cleanup_expired_artifacts

    payload = cleanup_expired_artifacts()
    assert not any(key.startswith(("agent_", "bitrix_inbox")) for key in payload), payload

    from core.platform.production import validate_production_environment

    production = {
        "APP_ENV": "production",
        "DATABASE_URL": "postgresql+psycopg2://app:secret@database/app?sslmode=require",
        "REDIS_URL": "rediss://redis:6379/0",
        "WEB_S3_BUCKET": "private-artifacts",
        "WEB_S3_ENDPOINT_URL": "https://storage.example.test",
        "WEB_FORWARDED_ALLOW_IPS": "127.0.0.1",
        "TELEMETRY_HASH_SALT": "unit-test-salt-0123456789abcdef0123456789",
        "MALWARE_SCANNER_URL": "tcp://clamd.internal:3310",
    }
    # No assistant, so no AI key is required even with the flag left on.
    validate_production_environment(
        {**production, "SERVICE_ROLE": "web", "AGENT_ENABLED": "true"}, role="web"
    )
    try:
        validate_production_environment({**production, "SERVICE_ROLE": "bitrix-bot"}, role="bitrix-bot")
    except ValueError as exc:
        assert "needs the in-app assistant" in str(exc), exc
    else:
        raise AssertionError("bitrix-bot started without the assistant")

    loaded = [m for m in sys.modules if any(m == o or m.startswith(o + ".") for o in AGENT_OWNED)]
    assert not loaded, loaded
    print("ok without the assistant")
    """
)


def test_the_application_works_with_the_assistant_deleted(tmp_path):
    db_path = tmp_path / "no-agent.db"
    env = {
        **_clean_environment(),
        "SQLITE_DB_PATH": str(db_path),
        "APP_ENV": "development",
        # Even switched on, an absent assistant is simply not there.
        "AGENT_ENABLED": "true",
        "WEB_EXTRACTION_JOBS_INLINE": "true",
        "WEB_REPORT_JOBS_INLINE": "true",
    }
    result = subprocess.run(
        [sys.executable, "-c", WITHOUT_AGENT, str(db_path)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert "ok without the assistant" in result.stdout


def _clean_environment() -> dict[str, str]:
    import os

    # The parent's settings (a real DATABASE_URL, a provider key) must not leak in.
    drop = ("DATABASE_URL", "REDIS_URL", "SERVICE_ROLE")
    return {key: value for key, value in os.environ.items() if key not in drop}


def test_a_deleted_assistant_module_is_absent_but_a_missing_dependency_is_an_error():
    assert optional_module("core.application.agent.not_installed") is None
    with pytest.raises(ModuleNotFoundError):
        optional_module("a_package_that_is_not_installed")


def test_every_assistant_module_is_listed_as_owned():
    """A new assistant package outside these names would not be skipped when deleted."""

    for path in (
        "core.application.agent.daily_summary",
        "core.application.bitrix_bot.dispatcher",
        "integrations.agent.pydantic_runtime",
        "integrations.fmcsa.client",
        "web.routes.assistant_admin",
        "worker.bitrix_bot",
    ):
        assert any(path == o or path.startswith(o + ".") for o in AGENT_OWNED), path
