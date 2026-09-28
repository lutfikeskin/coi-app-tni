"""Cancellation and No Loss generation through the shared service and page routes."""

from __future__ import annotations

import logging
from dataclasses import replace

from fastapi.testclient import TestClient

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.letter_documents import LETTER_KINDS, LetterDocumentService
from core.application.web_sessions import WebSessionService
from core.database import AppUser, AuditEvent, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.agent_support import seed_policies
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def test_service_generates_audits_and_validates(tmp_path):
    engine = init_db(str(tmp_path / "letters.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    for kind in ("cancellation", "no_loss"):
        with UnitOfWork(engine) as uow:
            letter = LetterDocumentService(uow.session, store).generate(kind, ids["auto"], {})
            uow.commit()
        assert letter.ok and letter.filename.endswith(".pdf")
        assert store.get(letter.preview_key)[:4] == b"%PDF"
    with UnitOfWork(engine) as uow:
        audits = {row.action for row in uow.session.query(AuditEvent).all()}
        missing = LetterDocumentService(uow.session, store).generate("cancellation", 999, {})
        blank = LetterDocumentService(uow.session, store).generate(
            "no_loss", ids["auto"], {"insured_name": ""}
        )
    assert {"cancellation.generated", "no_loss.generated"} <= audits
    assert missing.errors == ("That policy was not found.",)
    assert blank.errors == ("Insured name is required.",)


def test_generator_failures_hide_internal_details(tmp_path, monkeypatch, caplog):
    engine = init_db(str(tmp_path / "letters-fail.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    sentinel = "/srv/app/secret/templates/cancellation.pdf"

    class _Broken:
        def generate(self, payload):
            raise FileNotFoundError(f"No such file: {sentinel}")

    broken = replace(LETTER_KINDS["cancellation"], generator=_Broken)
    monkeypatch.setitem(LETTER_KINDS, "cancellation", broken)
    with caplog.at_level(logging.ERROR, logger="core.application.letter_documents"):
        with UnitOfWork(engine) as uow:
            letter = LetterDocumentService(uow.session, store).generate(
                "cancellation", ids["auto"], {}
            )
    assert not letter.ok
    (message,) = letter.errors
    assert sentinel not in message
    assert "FileNotFoundError" not in message
    assert message.startswith(
        "The Cancellation request could not be generated. Reference cancellation_"
    )
    reference = message.rsplit(" ", 1)[1].rstrip(".")
    failures = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert failures and failures[0].correlation_id == reference
    assert failures[0].exc_info is not None
    assert letter.preview_key == ""


def test_cancellation_preview_route_uses_the_service(tmp_path, monkeypatch):
    db_path = tmp_path / "letters-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    with UnitOfWork(engine) as uow:
        user = AppUser(email="ops@example.com", role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
    settings = WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", web.raw_token)
        response = client.post(
            "/cancellation/create/preview",
            data={
                "policy_id": str(ids["auto"]),
                "insured_name": "Rebber United Group LLC",
                "cancellation_date": "2026-10-01",
            },
            headers={"X-CSRF-Token": web.csrf_token},
        )
    assert response.status_code == 200
    assert "/cancellation/create/artifact/" in response.text
