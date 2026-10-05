"""Generated-document fingerprints and the admin Verify Document check."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import datetime, timedelta

import fitz
import pypdf
from fastapi.testclient import TestClient

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.document_fingerprints import (
    DOCUMENT_ID_METADATA_KEY,
    fingerprint_pdf,
    read_document_id,
    record_fingerprint,
    stamp_document_id,
)
from core.application.document_verification import DocumentVerificationService
from core.application.letter_documents import LetterDocumentService
from core.audit import AuditActor
from core.database import (
    Artifact,
    DocumentFingerprintRecord,
    DocumentIssuance,
    Policy,
    init_db,
)
from core.platform.unit_of_work import UnitOfWork
from tests.agent_support import seed_policies
from tests.test_web_coi import _patch_holders, _seed_policy, _session, _settings, _write_holders
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter

ISSUED_LINES = (
    "CERTIFICATE OF LIABILITY INSURANCE",
    "Insured: Ada Lovelace",
    "Policy number: COI-WEB-1",
    "General aggregate: $1,000,000",
    "Certificate holder: Acme Logistics",
)


def _text_pdf(lines) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    for index, line in enumerate(lines):
        page.insert_text((72, 72 + index * 16), line)
    return doc.tobytes()


def _with_document_id(pdf: bytes, document_uid: str) -> bytes:
    writer = pypdf.PdfWriter(clone_from=io.BytesIO(pdf))
    writer.add_metadata({DOCUMENT_ID_METADATA_KEY: document_uid})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _produce(engine, pdf: bytes) -> int:
    """Record a generated certificate the way generation does; return its id."""
    policy_id = _seed_policy(engine)
    with UnitOfWork(engine) as uow:
        row = record_fingerprint(
            uow.session,
            pdf,
            document_kind="certificate_of_insurance",
            policy=uow.session.get(Policy, policy_id),
            holder_name="Acme Logistics",
            actor=AuditActor(user_id=None, email="operator@example.com", role="user"),
        )
        uow.commit()
        return int(row.id)


def _verify(engine, pdf: bytes, *, tenant_id: int = 1):
    with UnitOfWork(engine) as uow:
        return DocumentVerificationService(uow.session, tenant_id=tenant_id).verify(pdf)


def test_stamp_adds_a_readable_id_and_leaves_unparseable_bytes_alone():
    pdf = _text_pdf(ISSUED_LINES)
    stamped = stamp_document_id(pdf)
    assert read_document_id(stamped)
    assert read_document_id(stamp_document_id(pdf)) != read_document_id(stamped)
    fingerprint = fingerprint_pdf(stamped)
    assert fingerprint.sha256 == hashlib.sha256(stamped).hexdigest()
    assert "General aggregate: $1,000,000" in fingerprint.text.split("\n")

    broken = b"%PDF-1.4\n%not really a pdf"
    assert stamp_document_id(broken) == broken
    assert fingerprint_pdf(broken).text is None
    assert fingerprint_pdf(broken).document_uid is None


def test_verify_tells_genuine_edited_unknown_and_unreadable_copies_apart(tmp_path):
    engine = init_db(str(tmp_path / "verify.db"))
    issued = stamp_document_id(_text_pdf(ISSUED_LINES))
    fingerprint_id = _produce(engine, issued)

    genuine = _verify(engine, issued)
    assert genuine.status == "genuine"
    assert genuine.matched_by == "hash"
    assert genuine.issued.fingerprint_id == fingerprint_id
    assert genuine.issued.prepared_by == "operator@example.com"
    assert genuine.issued.delivery_count == 0
    assert genuine.issued.policy_number == "COI-WEB-1"

    edited_lines = [
        line.replace("$1,000,000", "$2,000,000") if "aggregate" in line else line
        for line in ISSUED_LINES
    ]
    # An editor that keeps the hidden id: found by id, the changed line is shown.
    edited = _with_document_id(_text_pdf(edited_lines), read_document_id(issued))
    result = _verify(engine, edited)
    assert result.status == "modified"
    assert result.matched_by == "document_id"
    assert [(c.issued, c.received) for c in result.changes] == [
        (("General aggregate: $1,000,000",), ("General aggregate: $2,000,000",))
    ]

    # An editor that drops the id: found by the policy number in the text.
    result = _verify(engine, _text_pdf(edited_lines))
    assert result.status == "modified"
    assert result.matched_by == "policy_number"
    assert result.issued.fingerprint_id == fingerprint_id
    assert len(result.changes) == 1

    # Same text, different bytes: not the delivered file, but nothing to list.
    resaved = _verify(engine, _text_pdf(ISSUED_LINES))
    assert resaved.status == "modified"
    assert resaved.changes == ()

    assert _verify(engine, _text_pdf(["An unrelated letter", "Policy XYZ-999"])).status == (
        "not_found"
    )
    blank = fitz.open()
    blank.new_page()
    assert _verify(engine, blank.tobytes()).status == "no_text"
    # Another tenant's documents are never matched.
    assert _verify(engine, issued, tenant_id=2).status == "not_found"


def test_copied_hidden_id_alone_never_proves_a_document_is_ours(tmp_path):
    engine = init_db(str(tmp_path / "forged-id.db"))
    issued = stamp_document_id(_text_pdf(ISSUED_LINES))
    _produce(engine, issued)
    # Metadata is writable: an unrelated PDF carrying a real id is still not ours.
    forged = _with_document_id(
        _text_pdf(["Quarterly newsletter", "Nothing to do with insurance"]),
        read_document_id(issued),
    )
    assert _verify(engine, forged).status == "not_found"
    # A copy with the id but no text cannot be corroborated either.
    blank = fitz.open()
    blank.new_page()
    assert _verify(engine, _with_document_id(blank.tobytes(), read_document_id(issued))).status == (
        "no_text"
    )


def test_policy_number_match_survives_policy_deletion(tmp_path):
    engine = init_db(str(tmp_path / "deleted-policy.db"))
    issued = stamp_document_id(_text_pdf(ISSUED_LINES))
    fingerprint_id = _produce(engine, issued)
    with UnitOfWork(engine) as uow:
        # What ON DELETE SET NULL leaves behind once the policy row is gone.
        row = uow.session.get(DocumentFingerprintRecord, fingerprint_id)
        assert row.policy_number == "COI-WEB-1"
        policy = uow.session.get(Policy, row.policy_id)
        row.policy_id = None
        policy.policy_number = "RENUMBERED-1"
        uow.commit()

    edited = [line.replace("Acme Logistics", "Someone Else") for line in ISSUED_LINES]
    result = _verify(engine, _text_pdf(edited))
    assert result.status == "modified"
    assert result.matched_by == "policy_number"
    assert result.issued.fingerprint_id == fingerprint_id
    assert result.issued.policy_number == "COI-WEB-1"


def test_policy_numbers_match_however_they_are_spaced_or_dashed(tmp_path):
    engine = init_db(str(tmp_path / "spaced-number.db"))
    policy_id = _seed_policy(engine)
    lines = [line.replace("COI-WEB-1", "ca 7713042 05") for line in ISSUED_LINES]
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(Policy, policy_id)
        policy.policy_number = "ca 7713042 05"  # kept as written
        row = record_fingerprint(
            uow.session,
            stamp_document_id(_text_pdf(lines)),
            document_kind="certificate_of_insurance",
            policy=policy,
        )
        uow.session.flush()
        issued_id = row.id
        uow.commit()

    # Re-saved without its hidden id, with the number printed another way.
    edited = [
        line.replace("ca 7713042 05", "CA-7713042-05").replace("Acme Logistics", "Someone Else")
        for line in lines
    ]
    result = _verify(engine, _text_pdf(edited))
    assert result.status == "modified"
    assert result.matched_by == "policy_number"
    assert result.issued.fingerprint_id == issued_id
    assert result.issued.policy_number == "ca 7713042 05"


def test_older_documents_stay_matchable_behind_many_newer_ones(tmp_path):
    engine = init_db(str(tmp_path / "many-candidates.db"))
    oldest = stamp_document_id(_text_pdf(ISSUED_LINES))
    oldest_id = _produce(engine, oldest)
    with UnitOfWork(engine) as uow:
        policy = uow.session.get(
            Policy, uow.session.get(DocumentFingerprintRecord, oldest_id).policy_id
        )
        for index in range(250):
            record_fingerprint(
                uow.session,
                _text_pdf(["Policy number: COI-WEB-1", f"Unrelated letter {index}"]),
                document_kind="no_loss_statement",
                policy=policy,
            )
        uow.commit()

    # The id is gone (re-saved elsewhere), so only the policy number can find it.
    edited = [line.replace("Acme Logistics", "Someone Else") for line in ISSUED_LINES]
    result = _verify(engine, _text_pdf(edited))
    assert result.status == "modified"
    assert result.issued.fingerprint_id == oldest_id


def _fake_text_generator(monkeypatch) -> None:
    class _TextGenerator:
        def generate_coi(self, policy_data, holder_data, desc_font_size=8):
            return _text_pdf(
                [
                    f"Insured: {policy_data.get('insured_name')}",
                    f"Certificate holder: {holder_data.get('name')}",
                ]
            )

    monkeypatch.setattr(
        "core.application.coi_composition.COIGenerator", lambda *args, **kwargs: _TextGenerator()
    )


def _generate(client, session, policy_id, holders, mode):
    workspace = client.get(f"/coi/create?policy_id={policy_id}&mode={mode}")
    key = re.search(r'name="idempotency_key" value="([^"]+)"', workspace.text).group(1)
    generated = client.post(
        "/coi/create/generate",
        data={
            "_csrf": session.csrf_token,
            "policy_id": str(policy_id),
            "holder": holders,
            "mode": mode,
            "idempotency_key": key,
        },
        follow_redirects=False,
    )
    assert generated.status_code == 303
    job = re.search(r"[?&]job=([^&]+)", generated.headers["location"]).group(1)
    download = client.get(f"/coi/create/jobs/{job}/artifact")
    assert download.status_code == 200
    return download.content


def _htmx(session) -> dict[str, str]:
    # The page posts through HTMX, which sends the CSRF token as a header.
    return {"HX-Request": "true", "X-CSRF-Token": session.csrf_token}


def test_coi_generation_records_fingerprints_and_admins_can_verify(monkeypatch, tmp_path):
    db_path = tmp_path / "coi-fingerprints.db"
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    _patch_holders(monkeypatch, holders)
    _fake_text_generator(monkeypatch)
    engine = init_db(str(db_path))
    operator = _session(engine)
    admin = _session(engine, role="admin", email="admin@example.com")
    other_admin = _session(engine, role="admin", email="second-admin@example.com")
    pending = _session(engine, role="pending", email="pending@example.com")
    policy_id = _seed_policy(engine)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        single = _generate(client, operator, policy_id, ["Acme Logistics"], "single")
        bulk = _generate(client, operator, policy_id, ["Acme Logistics", "Beta Brokers"], "bulk")

        with zipfile.ZipFile(io.BytesIO(bulk)) as archive:
            members = [archive.read(name) for name in archive.namelist()]
        delivered = [hashlib.sha256(pdf).hexdigest() for pdf in (single, *members)]
        with UnitOfWork(engine) as uow:
            # Every generated certificate is fingerprinted, each with its own id.
            prints = uow.session.query(DocumentFingerprintRecord).order_by(
                DocumentFingerprintRecord.id
            )
            assert [(r.holder_name, r.content_sha256) for r in prints] == list(
                zip(["Acme Logistics", "Acme Logistics", "Beta Brokers"], delivered, strict=True)
            )
            assert len({r.document_uid for r in prints}) == 3
            assert "Certificate holder: Beta Brokers" in prints[2].content_text
            # Deliveries link to those fingerprints by hash.
            rows = uow.session.query(DocumentIssuance).order_by(DocumentIssuance.id).all()
            assert [(r.holder_name, r.delivery_channel, r.content_sha256) for r in rows] == list(
                zip(
                    ["Acme Logistics", "Acme Logistics", "Beta Brokers"],
                    ["single_pdf", "bulk_zip", "bulk_zip"],
                    delivered,
                    strict=True,
                )
            )

        # Any signed-in user can verify; the old admin URL still lands here.
        legacy = client.get("/admin/document-verification", follow_redirects=False)
        assert legacy.status_code == 308
        assert legacy.headers["location"] == "/documents/verify"
        page = client.get("/documents/verify")
        assert page.status_code == 200
        assert "Check document" in page.text
        assert 'href="/documents/verify"' in page.text  # in the operator's navigation
        files = {"file": ("returned.pdf", single, "application/pdf")}
        genuine = client.post("/documents/verify", files=files, headers=_htmx(operator))
        assert genuine.status_code == 200, genuine.text[-600:]
        assert genuine.text.lstrip().startswith('<div id="verify-result"')
        assert "Genuine — unchanged" in genuine.text
        assert "Acme Logistics" in genuine.text
        assert "PDF download · 1 time" in genuine.text

        # The checked file opens in the browser's own viewer for its uploader only.
        assert 'id="verify-preview" class="verify-preview"' in genuine.text
        preview_href = re.search(r'<iframe src="([^"#]+)#navpanes=0"', genuine.text).group(1)
        assert preview_href.startswith("/documents/verify/preview/")
        preview = client.get(preview_href)
        assert preview.status_code == 200
        assert preview.content == single
        assert preview.headers["content-type"] == "application/pdf"
        assert preview.headers["content-disposition"].startswith("inline;")
        client.cookies.set("coi_session", admin.raw_token)
        assert client.get(preview_href).status_code == 404
        client.cookies.set("coi_session", other_admin.raw_token)
        assert client.get(preview_href).status_code == 404
        with UnitOfWork(engine) as uow:
            uow.session.query(Artifact).filter_by(kind="verify_preview_pdf").update(
                {"expires_at": datetime.utcnow() - timedelta(seconds=1)}
            )
            uow.commit()
        client.cookies.set("coi_session", operator.raw_token)
        assert client.get(preview_href).status_code == 404

        edited = _with_document_id(
            _text_pdf(["Insured: Ada Lovelace", "Certificate holder: Someone Else"]),
            read_document_id(single),
        )
        client.cookies.set("coi_session", admin.raw_token)
        changed = client.post(
            "/documents/verify",
            files={"file": ("edited.pdf", edited, "application/pdf")},
            headers=_htmx(admin),
        )
        assert "Changed after we issued it" in changed.text
        assert "Certificate holder: Someone Else" in changed.text

        not_pdf = client.post(
            "/documents/verify",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            headers=_htmx(admin),
        )
        assert not_pdf.status_code == 422
        assert "Only PDF documents are accepted." in not_pdf.text

        client.cookies.set("coi_session", pending.raw_token)
        assert client.get("/documents/verify").status_code in {302, 303, 401, 403}


def test_letter_is_verifiable_from_generation_even_if_saved_from_the_preview(tmp_path):
    engine = init_db(str(tmp_path / "letter-fingerprint.db"))
    ids = seed_policies(engine)
    store = InMemoryArtifactStore()
    actor = AuditActor(user_id=3, email="operator@example.com", role="user")
    with UnitOfWork(engine) as uow:
        service = LetterDocumentService(uow.session, store, actor=actor)
        letter = service.generate("no_loss", ids["auto"], {"insured_name": "Stored Name LLC"})
        pdf = service.load("no_loss", letter.preview_key).pdf
        uow.commit()

    assert read_document_id(pdf)
    # Saved from the preview viewer: never downloaded, still provably ours.
    with UnitOfWork(engine) as uow:
        row = uow.session.query(DocumentFingerprintRecord).one()
        assert row.content_sha256 == hashlib.sha256(pdf).hexdigest()
        assert row.document_uid == read_document_id(pdf)
        assert row.content_text
        result = DocumentVerificationService(uow.session, tenant_id=1).verify(pdf)
    assert result.status == "genuine"
    assert result.issued.document_kind == "no_loss_statement"
    assert result.issued.delivery_count == 0

    with UnitOfWork(engine) as uow:
        service = LetterDocumentService(uow.session, store, actor=actor)
        assert service.record_download(service.load("no_loss", letter.preview_key)) is True
        uow.commit()
    with UnitOfWork(engine) as uow:
        issuance = uow.session.query(DocumentIssuance).one()
        assert issuance.content_sha256 == hashlib.sha256(pdf).hexdigest()
        result = DocumentVerificationService(uow.session, tenant_id=1).verify(pdf)
    assert result.issued.delivery_count == 1
    assert result.issued.delivery_channels == ("single_pdf",)


def _pages_pdf(pages) -> bytes:
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page()
        for index, line in enumerate(lines):
            page.insert_text((72, 72 + index * 14), line)
    return doc.tobytes()


def test_text_reading_stops_once_full_with_the_same_result():
    from core.application.document_fingerprints import MAX_TEXT_CHARS, MAX_TEXT_PAGES

    pages = [[f"Page {page} line {line} " + "x" * 60 for line in range(45)] for page in range(12)]
    pdf = _pages_pdf(pages)
    # The previous rule: read the first pages in full, normalize, then truncate.
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    raw = "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_TEXT_PAGES])
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    expected = "\n".join(line for line in lines if line)[:MAX_TEXT_CHARS]

    fingerprint = fingerprint_pdf(pdf)
    assert fingerprint.text == expected
    assert len(fingerprint.text) == MAX_TEXT_CHARS
    assert fingerprint.page_count == 12


def test_verify_refuses_long_pdfs_before_comparing(tmp_path):
    import pytest

    from core.application.document_verification import MAX_VERIFY_PAGES
    from core.application.errors import UnsupportedMediaError

    engine = init_db(str(tmp_path / "long.db"))
    _produce(engine, stamp_document_id(_text_pdf(ISSUED_LINES)))
    long_pdf = _pages_pdf([list(ISSUED_LINES)] * (MAX_VERIFY_PAGES + 1))
    with pytest.raises(UnsupportedMediaError, match=f"up to {MAX_VERIFY_PAGES} pages"):
        _verify(engine, long_pdf)
    assert _verify(engine, _pages_pdf([list(ISSUED_LINES)] * MAX_VERIFY_PAGES)).status in {
        "modified",
        "not_found",
    }


def test_letter_only_policy_numbers_still_match_and_only_known_keys_are_queried(tmp_path):
    from core.application.document_verification import (
        DocumentVerificationService,
        policy_number_keys,
    )

    engine = init_db(str(tmp_path / "letter-only.db"))
    lines = [line.replace("COI-WEB-1", "TEST-MEMO") for line in ISSUED_LINES]
    issued_id = _produce(engine, stamp_document_id(_text_pdf(lines)))
    with UnitOfWork(engine) as uow:
        uow.session.get(DocumentFingerprintRecord, issued_id).policy_number_key = "TESTMEMO"
        uow.commit()
    assert "TESTMEMO" in policy_number_keys("Policy number: TEST-MEMO")

    edited = [line.replace("Acme Logistics", "Someone Else") for line in lines]
    result = _verify(engine, _text_pdf(edited))
    assert result.status == "modified"
    assert result.issued.fingerprint_id == issued_id

    crafted = "\n".join(" ".join(f"N{row}x{column}" for column in range(40)) for row in range(80))
    assert len(policy_number_keys(crafted)) > 1000
    with UnitOfWork(engine) as uow:
        service = DocumentVerificationService(uow.session, tenant_id=1)
        assert service._policy_number_condition(crafted) is None
        condition = service._policy_number_condition(crafted + "\nPolicy TEST-MEMO")
        assert list(condition.right.value) == ["TESTMEMO"]
        # Lookups are chunked by the document's keys, not the tenant's history.
        statements: list[str] = []
        from sqlalchemy import event

        bind = uow.session.get_bind()
        listener = lambda *args: statements.append(args[2])
        event.listen(bind, "before_cursor_execute", listener)
        try:
            service._policy_number_condition("Policy TEST-MEMO")
        finally:
            event.remove(bind, "before_cursor_execute", listener)
        assert len(statements) == 1 and " IN " in statements[0]


def test_verify_page_parses_off_the_event_loop_and_reports_long_pdfs(monkeypatch, tmp_path):
    import asyncio

    from core.application.document_verification import (
        MAX_VERIFY_PAGES,
        DocumentVerificationService,
    )

    db_path = tmp_path / "verify-thread.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    operator = _session(engine)
    original = DocumentVerificationService.verify
    loops: list[bool] = []

    def recording_verify(self, pdf):
        try:
            asyncio.get_running_loop()
            loops.append(True)
        except RuntimeError:
            loops.append(False)
        return original(self, pdf)

    monkeypatch.setattr(DocumentVerificationService, "verify", recording_verify)
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        checked = client.post(
            "/documents/verify",
            files={"file": ("returned.pdf", _text_pdf(ISSUED_LINES), "application/pdf")},
            headers=_htmx(operator),
        )
        assert checked.status_code == 200, checked.text[-600:]
        long_pdf = _pages_pdf([list(ISSUED_LINES)] * (MAX_VERIFY_PAGES + 1))
        refused = client.post(
            "/documents/verify",
            files={"file": ("long.pdf", long_pdf, "application/pdf")},
            headers=_htmx(operator),
        )
        assert refused.status_code == 422
        assert f"up to {MAX_VERIFY_PAGES} pages" in refused.text
    # No running event loop inside verify: it ran in a worker thread.
    assert loops == [False, False]
