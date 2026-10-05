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


def test_download_refuses_requests_another_site_started(tmp_path, monkeypatch):
    """The first download issues the letter (a cancellation also moves the
    policy to Pending Cancellations), so a cross-site start records nothing."""
    import re

    db_path = tmp_path / "letters-cross-site.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    _, owner = _web_user(engine, "owner@example.com")
    settings = WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", owner.raw_token)
        preview = client.post(
            "/cancellation/create/preview",
            data={"policy_id": str(ids["auto"]), "insured_name": "Rebber United Group LLC"},
            headers={"X-CSRF-Token": owner.csrf_token},
        )
        href = re.search(r'href="(/cancellation/create/artifact/[^"]+/download)"', preview.text)
        assert href is not None
        download_url = href.group(1)

        for headers in (
            {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"},
            {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate"},
            # A browser without Fetch Metadata: the Referer or Origin gives it away.
            {"Referer": "https://evil.example/page"},
            {"Origin": "https://evil.example"},
            {"Referer": "not a url"},
        ):
            refused = client.get(download_url, headers=headers)
            assert refused.status_code == 403, headers
            assert refused.json()["error_code"] == "csrf.cross_site_navigation"
            assert b"%PDF" not in refused.content

        with UnitOfWork(engine) as uow:
            assert uow.session.query(DocumentIssuance).count() == 0
            assert uow.session.query(LetterPreview).one().issued_at is None
            assert (
                uow.session.query(AuditEvent).filter_by(action="cancellation.downloaded").count()
                == 0
            )

        # The Download PDF link on our own page, and a URL typed by the user.
        same_origin = client.get(
            download_url,
            headers={
                "Sec-Fetch-Site": "same-origin",
                "Referer": "http://testserver/cancellation/create",
            },
        )
        typed = client.get(download_url, headers={"Sec-Fetch-Site": "none"})
        assert same_origin.status_code == 200 and same_origin.content.startswith(b"%PDF")
        assert typed.status_code == 200
        # The inline preview only reads, so it needs no guard.
        inline = client.get(
            download_url.removesuffix("/download"), headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert inline.status_code == 200

    with UnitOfWork(engine) as uow:
        assert uow.session.query(DocumentIssuance).count() == 1
        assert uow.session.query(LetterPreview).one().issued_at is not None


def test_first_party_navigation_rules():
    from starlette.requests import Request

    from web.security.origins import first_party_navigation

    production = WebSettings(
        environment="production",
        public_origin="https://ops.example.com",
        allowed_hosts=("ops.example.com",),
    )

    def request(headers: dict[str, str]) -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "scheme": "https",
                "server": ("ops.example.com", 443),
                "path": "/no-loss/create/artifact/x/download",
                "query_string": b"",
                "headers": [
                    (name.lower().encode("latin-1"), value.encode("latin-1"))
                    for name, value in headers.items()
                ],
            }
        )

    allowed = (
        {},
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        {"Sec-Fetch-Site": "Same-Origin"},
        {"Referer": "https://ops.example.com/no-loss/create"},
        {"Origin": "https://ops.example.com"},
        # Fetch Metadata wins: a same-origin request is not judged by Referer.
        {"Sec-Fetch-Site": "same-origin", "Referer": "https://ops.example.com/"},
    )
    refused = (
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": ""},
        {"Referer": "https://ops.example.com.evil.example/"},
        {"Referer": "http://ops.example.com/"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site", "Referer": "https://ops.example.com/"},
    )
    for headers in allowed:
        assert first_party_navigation(request(headers), production), headers
    for headers in refused:
        assert not first_party_navigation(request(headers), production), headers


def test_preview_returns_the_panel_to_htmx_and_the_whole_page_to_a_native_submit(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "letters-native.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    ids = seed_policies(engine)
    _, owner = _web_user(engine, "owner@example.com")
    settings = WebSettings(
        environment="development", public_origin="http://testserver", allowed_hosts=("testserver",)
    )
    with TestClient(create_app(settings, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", owner.raw_token)
        for path, panel in (
            ("/no-loss/create/preview", "create-no-loss-preview-panel"),
            ("/cancellation/create/preview", "create-cancellation-preview-panel"),
        ):
            data = {
                "policy_id": str(ids["auto"]),
                "insured_name": "Rebber United Group LLC",
                "cancellation_date": "2026-10-01",
                "_csrf": owner.csrf_token,
            }
            fragment = client.post(path, data=data, headers={"HX-Request": "true"})
            assert fragment.status_code == 200
            assert "<html" not in fragment.text and "/download" in fragment.text
            # Without HTMX (or JavaScript) the form posts natively: a whole page.
            page = client.post(path, data=data)
            assert page.status_code == 200
            assert "<html" in page.text and f'id="{panel}"' in page.text
            assert "/download" in page.text
            # The page keeps what was submitted and a button to preview again.
            assert 'value="Rebber United Group LLC"' in page.text
            assert "Refresh preview" in page.text
            assert 'value="2026-10-01"' in page.text
        edited = client.post(
            "/no-loss/create/preview",
            data={
                "policy_id": str(ids["auto"]),
                "insured_name": "Edited Insured LLC",
                "removal": "on",
                "cancellation_date": "2026-11-15",
                "_csrf": owner.csrf_token,
            },
        )
        assert 'value="Edited Insured LLC"' in edited.text
        assert 'value="2026-11-15"' in edited.text
        assert 'value="on"\n          data-enable-target="no-loss-cancellation-date" checked' in (
            edited.text
        )
