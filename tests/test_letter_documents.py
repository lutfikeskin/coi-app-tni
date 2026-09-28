"""Cancellation and No Loss generation through the shared service and page routes."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.letter_documents import (
    LETTER_KINDS,
    LetterDocumentService,
    letter_preview_visible,
)
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.database import AppUser, AuditEvent, DocumentIssuance, LetterPreview, init_db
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
        with UnitOfWork(engine) as uow:
            loaded = LetterDocumentService(uow.session, store).load(kind, letter.preview_key)
        assert loaded is not None and loaded.pdf[:4] == b"%PDF"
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


def _actor(user_id: int) -> AuditActor:
    return AuditActor(user_id=user_id, email=f"user{user_id}@example.com", role="user")


def test_previews_are_owner_bound_and_expire(tmp_path):
    engine = init_db(str(tmp_path / "letters-owner.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    with UnitOfWork(engine) as uow:
        letter = LetterDocumentService(uow.session, store, actor=_actor(7)).generate(
            "cancellation", ids["auto"], {}
        )
        uow.commit()

    with UnitOfWork(engine) as uow:
        row = uow.session.query(LetterPreview).one()
        assert row.preview_uuid == letter.preview_key
        assert row.created_by_user_id == 7
        assert row.policy_id == ids["auto"]
        assert row.storage_key.startswith("letters/cancellation/")
        assert timedelta(minutes=59) < row.expires_at - row.created_at <= timedelta(hours=1)

        owner = LetterDocumentService(uow.session, store, actor=_actor(7))
        assert owner.load("cancellation", letter.preview_key) is not None
        # Another operator, the wrong kind, and a made-up id all look the same.
        assert (
            LetterDocumentService(uow.session, store, actor=_actor(8)).load(
                "cancellation", letter.preview_key
            )
            is None
        )
        assert owner.load("no_loss", letter.preview_key) is None
        assert owner.load("cancellation", "0" * 36) is None
        assert letter_preview_visible(
            uow.session, kind="cancellation", preview_uuid=letter.preview_key, user_id=7
        )
        assert not letter_preview_visible(
            uow.session, kind="cancellation", preview_uuid=letter.preview_key, user_id=8
        )

        row.expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.session.flush()
        assert owner.load("cancellation", letter.preview_key) is None
        assert not letter_preview_visible(
            uow.session, kind="cancellation", preview_uuid=letter.preview_key, user_id=7
        )


def test_download_records_one_issuance_from_the_stored_preview(tmp_path):
    engine = init_db(str(tmp_path / "letters-issuance.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    with UnitOfWork(engine) as uow:
        service = LetterDocumentService(uow.session, store, actor=_actor(3))
        letter = service.generate("no_loss", ids["auto"], {"insured_name": "Stored Name LLC"})
        loaded = service.load("no_loss", letter.preview_key)
        assert service.record_download(loaded) is True
        assert service.record_download(loaded) is False
        uow.commit()

    with UnitOfWork(engine) as uow:
        issuances = uow.session.query(DocumentIssuance).all()
        assert len(issuances) == 1
        assert issuances[0].document_kind == "no_loss_statement"
        assert issuances[0].policy_id == ids["auto"]
        assert issuances[0].holder_name == "Stored Name LLC"
        assert issuances[0].actor_user_id == 3
        assert issuances[0].correlation_id == letter.correlation_id
        downloads = uow.session.query(AuditEvent).filter_by(action="no_loss.downloaded").count()
        assert downloads == 1
        assert uow.session.query(LetterPreview).one().issued_at is not None


def test_purge_removes_expired_previews_and_their_bytes(tmp_path):
    engine = init_db(str(tmp_path / "letters-purge.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    with UnitOfWork(engine) as uow:
        service = LetterDocumentService(uow.session, store, actor=_actor(1))
        old = service.generate("cancellation", ids["auto"], {})
        fresh = service.generate("no_loss", ids["auto"], {})
        old_row = uow.session.query(LetterPreview).filter_by(preview_uuid=old.preview_key).one()
        old_row.expires_at = datetime.utcnow() - timedelta(minutes=5)
        old_key = old_row.storage_key
        uow.commit()

    with UnitOfWork(engine) as uow:
        deleted, errors = LetterDocumentService(uow.session, store).purge_expired()
        uow.commit()
    assert (deleted, errors) == (1, 0)
    with UnitOfWork(engine) as uow:
        remaining = [row.preview_uuid for row in uow.session.query(LetterPreview).all()]
    assert remaining == [fresh.preview_key]
    import pytest

    from core.application.artifact_storage import ArtifactNotFoundError

    with pytest.raises(ArtifactNotFoundError):
        store.get(old_key)


def _web_user(engine, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role="operator", status="approved")
        uow.session.add(user)
        uow.session.flush()
        web = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return int(user.id), web


def test_download_routes_ignore_query_metadata_and_refuse_other_operators(tmp_path, monkeypatch):
    db_path = tmp_path / "letters-routes.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    _, owner = _web_user(engine, "owner@example.com")
    _, other = _web_user(engine, "other@example.com")
    settings = WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", owner.raw_token)
        preview = client.post(
            "/no-loss/create/preview",
            data={"policy_id": str(ids["auto"]), "insured_name": "Rebber United Group LLC"},
            headers={"X-CSRF-Token": owner.csrf_token},
        )
        assert preview.status_code == 200
        import re

        href = re.search(r'href="(/no-loss/create/artifact/[^"]+/download)"', preview.text)
        assert href is not None and "?" not in href.group(1)
        download_url = href.group(1)

        # Query parameters are ignored: the issuance comes from the stored row.
        first = client.get(f"{download_url}?policy_id={ids['cargo']}&insured_name=Forged+Co")
        second = client.get(download_url)
        assert first.status_code == 200 and first.content.startswith(b"%PDF")
        assert first.headers["content-disposition"].startswith("attachment;")
        assert second.status_code == 200

        client.cookies.set("coi_session", other.raw_token)
        assert client.get(download_url).status_code == 404
        assert client.get(download_url.removesuffix("/download")).status_code == 404

    with UnitOfWork(engine) as uow:
        issuances = uow.session.query(DocumentIssuance).all()
        assert [(row.policy_id, row.holder_name) for row in issuances] == [
            (ids["auto"], "Rebber United Group LLC")
        ]
