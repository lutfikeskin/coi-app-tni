"""Evidence from generated PDFs, stored snapshots and real delivery transactions."""

import io
import re
import zipfile
from datetime import timedelta

import fitz
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session

from core.application.artifact_storage import InMemoryArtifactStore
from core.application.coi_composition import CoiCompositionService
from core.application.coi_coverage_overrides import CoiCoverageFormInput
from core.application.coi_sources import source_options
from core.application.document_issuances import holder_issuance_counts, issuance_history
from core.application.document_verification import DocumentVerificationService
from core.application.errors import ConflictError
from core.database import (
    AdditionalInterest,
    COIEmailOperation,
    CoiIssuancePolicy,
    DocumentFingerprintRecord,
    DocumentIssuance,
    Job,
    Policy,
    PolicyRevision,
    init_sqlite_db,
)
from tests.coi_slot_fixtures import seed_lines
from tests.test_web_coi import _patch_holders, _write_holders
from tests.test_web_coi_gmail import (
    _connect_gmail,
    _gmail_identity_session,
    _patch_gmail_transport,
    _settings,
)
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "audit.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    _patch_holders(monkeypatch, holders)
    engine = init_sqlite_db(path)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _coverage(service, primary):
    choices = source_options(service.portfolio, primary).defaults(primary)
    return CoiCoverageFormInput(
        slot_mode=True,
        slot_sources={slot: src.key for slot, src in choices.items()},
        line_overrides={"gl_addl_insd": "N", "auto_addl_insd": "Y"},
    )


def _deliver(service, job):
    content, _, _, artifact = service.load_ready_artifact_bytes(job.job_uuid)
    service.record_download(
        job_uuid=job.job_uuid, artifact_uuid=artifact, byte_count=len(content), content=content
    )
    return content


@pytest.mark.parametrize("own_name", [True, False])
def test_one_policy_and_own_name_use_the_same_issuance_rows(db, own_name):
    policies = seed_lines(db, slots=("auto", "gl") if own_name else ("auto",))
    svc = CoiCompositionService(db, InMemoryArtifactStore())
    out = svc.generate_single(
        policy_id=policies["auto"].id,
        holder_name="" if own_name else "Acme Logistics",
        holder_source="insured" if own_name else "",
        coi_type="Certificate Holder",
        idempotency_key="single",
    )
    _deliver(svc, out.job)
    db.expire_all()
    doc = db.query(DocumentIssuance).one()
    assert {line.slot for line in doc.coi_policies} == set(policies)
    assert db.query(AdditionalInterest).count() == (0 if own_name else 1)


def test_generation_freezes_revision_roles_and_every_lookup_key(db):
    policies = seed_lines(db)
    auto, gl, cargo = policies.values()
    versions = {p.id: p.version for p in policies.values()}
    revisions = {
        p.id: db.query(PolicyRevision).filter_by(policy_term_id=p.policy_term_id).one().id
        for p in policies.values()
    }
    svc = CoiCompositionService(db, InMemoryArtifactStore())
    out = svc.generate_single(
        policy_id=auto.id,
        holder_name="Acme Logistics",
        coverage=_coverage(svc, auto),
        idempotency_key="combined",
    )
    verify = DocumentVerificationService(db, tenant_id=1)
    assert verify.lookup_by_policy_number("demo gl")[0].delivery_count == 0
    content = _deliver(svc, out.job)
    db.flush()
    db.expire_all()
    issuance = db.query(DocumentIssuance).one()
    assert issuance.policy_id == auto.id
    assert [(r.slot, r.insurer_letter) for r in issuance.coi_policies] == [
        ("gl", "A"),
        ("auto", "B"),
        ("cargo", "C"),
    ]
    for row in issuance.coi_policies:
        source = policies[row.slot]
        assert row.policy_revision_id == revisions[source.id]
        assert row.policy_version == versions[source.id] == source.version - 1
        assert row.policy_number == source.policy_number
        assert row.carrier_name == source.carrier_name
        assert row.naic_number == source.naic_number
        assert (row.effective_date, row.expiration_date) == (
            source.effective_date,
            source.expiration_date,
        )
        assert holder_issuance_counts(db, source.id) == [("acme logistics", 1)]
    assert {i.policy_id: i.interest_type for i in db.query(AdditionalInterest)} == {
        auto.id: "Additional Insured",
        gl.id: "Certificate Holder",
        cargo.id: "Additional Insured",
    }
    assert issuance_history(db, tenant_id=2, policy_ids=[gl.id]).count() == 0
    assert DocumentVerificationService(db, tenant_id=2).lookup_by_policy_number("DEMO-GL") == ()
    gl_line = issuance.coi_policies[0]
    assert (gl_line.addl_insd, gl_line.subr_wvd) == ("N", "Y")
    assert gl_line.limits_json["gl_occurrence_limit"] == "$500,000"
    before = verify.verify(content).issued.policies
    gl.carrier_name = "Renewal Mutual"
    gl.policy_number = "NEW-GL"
    gl.expiration_date += timedelta(days=365)
    gl.coverages[0].per_occurrence = 999_999
    db.flush()
    db.expire_all()
    assert verify.verify(content).issued.policies == before
    db.delete(gl)
    db.flush()
    db.expire_all()
    assert gl_line.policy_id is None
    assert gl_line.policy_number == "DEMO-GL" and gl_line.carrier_name == "Carrier B"
    assert gl_line.limits_json["gl_occurrence_limit"] == "$500,000"
    genuine = verify.verify(content)
    assert genuine.status == "genuine" and genuine.issued.delivery_count == 1
    assert genuine.issued.policies[0].policy_id is None
    assert genuine.issued.policies[0].carrier_name == "Carrier B"
    numbers = {"DEMO-GL", "DEMO-CARGO", "DEMO-AUTO"}
    for number in numbers:
        lookup = verify.lookup_by_policy_number(number.lower().replace("-", " "))
        assert len(lookup) == 1 and lookup[0].policies == genuine.issued.policies
        # Strip metadata and remove the other numbers: only this key can locate the PDF.
        with fitz.open(stream=content, filetype="pdf") as edited:
            edited.set_metadata({})
            page = edited[0]
            for other in numbers - {number}:
                for rect in page.search_for(other):
                    page.add_redact_annot(rect)
            page.apply_redactions()
            copy = edited.tobytes()
        result = verify.verify(copy)
        assert result.status == "modified" and result.matched_by == "policy_number"
        assert result.issued.fingerprint_id == genuine.issued.fingerprint_id


def _bulk_roundtrip(db, holders):
    policies = seed_lines(db)
    auto, gl, cargo = policies.values()
    service = CoiCompositionService(db, InMemoryArtifactStore(), holders_path=holders)
    args = {
        "policy_id": auto.id,
        "holder_names": ["Acme Logistics", "Beta Brokers"],
        "coverage": _coverage(service, auto),
        "idempotency_key": "batch",
    }
    batch = service.generate_bulk(**args).job
    content = _deliver(service, batch)
    db.flush()
    db.expire_all()
    verify = DocumentVerificationService(db, tenant_id=1)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert len(archive.namelist()) == 2
        for member, holder in zip(archive.namelist(), args["holder_names"], strict=True):
            pdf = archive.read(member)
            text = " ".join(PdfReader(io.BytesIO(pdf)).pages[0].extract_text().split())
            assert all(
                value in text
                for value in (
                    holder,
                    "DEMO-AUTO",
                    "DEMO-GL",
                    "DEMO-CARGO",
                    "$150,000",
                    "$500,000",
                    "$1,250,000",
                )
            )
            checked = verify.verify(pdf)
            assert checked.status == "genuine" and checked.issued.delivery_count == 1
            assert checked.issued.holder_name == holder
            assert [line.insurer_letter for line in checked.issued.policies] == ["A", "B", "C"]
    deliveries = db.query(DocumentIssuance).filter_by(policy_id=auto.id).all()
    assert (
        len(deliveries)
        == db.query(DocumentFingerprintRecord).filter_by(policy_id=auto.id).count()
        == 2
    )
    assert sum(len(issuance.coi_policies) for issuance in deliveries) == 6
    for issuance in deliveries:
        assert {line.policy_id for line in issuance.coi_policies} == {auto.id, gl.id, cargo.id}
    for policy in policies.values():
        assert len(policy.additional_interests) == 2
        assert {i.interest_type for i in policy.additional_interests} == {
            "Certificate Holder" if policy == gl else "Additional Insured"
        }
    recent, count, last_year = service.portfolio.query.certificate_history(
        tuple(p.id for p in policies.values()), tenant_id=1
    )
    assert len(recent) == count == last_year == 2
    assert len(verify.lookup_by_policy_number("DEMO-CARGO")) == 2
    assert service.generate_bulk(**args).job.job_uuid == batch.job_uuid
    cargo.version += 1
    with pytest.raises(ConflictError):
        service.generate_bulk(**args)
    with pytest.raises(ConflictError):
        service.generate_bulk(**{**args, "idempotency_key": "new-batch"})


def test_bulk_snapshots_and_stale_sibling(db, tmp_path):
    _bulk_roundtrip(db, tmp_path / "holders.json")


@pytest.mark.postgres
def test_postgres_bulk_snapshots(postgres_engine, tmp_path):
    holders = tmp_path / "holders.json"
    _write_holders(holders)
    with postgres_engine.connect() as connection, connection.begin() as tx:
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            _bulk_roundtrip(session, holders)
        tx.rollback()


@pytest.mark.parametrize("first", ["draft", "download"])
def test_repeat_download_and_gmail_reuse_only_this_delivery(db, monkeypatch, first):
    auto, gl = seed_lines(db, slots=("auto", "gl")).values()
    coverage = _coverage(CoiCompositionService(db, InMemoryArtifactStore()), auto)
    ids = [auto.id, gl.id]
    versions = [auto.version, gl.version]
    db.commit()
    user_id, login = _gmail_identity_session(db.get_bind())
    _connect_gmail(db.get_bind(), user_id)
    _patch_gmail_transport(monkeypatch)
    form = {
        "_csrf": login.csrf_token,
        "policy_id": str(ids[0]),
        "holder": "Acme Logistics",
        "idempotency_key": "combined-repeat",
        "gl_addl_insd": "N",
        **{f"{slot}_source": key for slot, key in coverage.slot_sources.items()},
    }
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", login.raw_token)
        preview = client.post("/coi/create/preview", data=form)
        form["preview_fingerprint"] = re.search(
            r'name="preview_fingerprint" value="([^"]+)"', preview.text
        ).group(1)

        def deliver(action):
            return client.post("/coi/create/generate", data={**form, "delivery_action": action})

        pdfs = []
        for action in [first, "download" if first == "draft" else "draft"] * 2:
            response = deliver(action)
            assert response.status_code == 200
            if action == "draft":
                assert "Draft created" in response.text
            else:
                pdfs.append(response.content)
        assert pdfs[0] == pdfs[1] and pdfs[0].startswith(b"%PDF")
        assert db.query(Job).filter_by(job_type="coi.generate_pdf").count() == 1
        assert db.query(COIEmailOperation).count() == 1
        assert db.query(DocumentIssuance).count() == 3
        assert db.query(CoiIssuancePolicy).count() == 6
        assert [db.get(Policy, pid).version for pid in ids] == [v + 1 for v in versions]
        gl.version += 1
        db.commit()
        assert deliver("download").status_code == deliver("draft").status_code == 409


def test_lienholder_follows_the_damage_policy_only(db):
    from tests.test_coi_sources import seed_portfolio

    damage, ntl, gl = seed_portfolio(db)
    service = CoiCompositionService(db, InMemoryArtifactStore())
    out = service.generate_single(
        policy_id=gl.id,
        holder_name="Acme Logistics",
        coi_type="Lienholder",
        vehicle_ids=[damage.vehicles[0].id],
        idempotency_key="lien",
    )
    _deliver(service, out.job)
    assert {i.policy_id: i.interest_type for i in db.query(AdditionalInterest)} == {
        damage.id: "Lienholder",
        ntl.id: "Additional Insured",
        gl.id: "Additional Insured",
    }


def test_history_uses_anchor_only_when_no_slot_snapshot_exists(db):
    auto, gl = seed_lines(db, slots=("auto", "gl")).values()
    service = CoiCompositionService(db, InMemoryArtifactStore())
    coverage = _coverage(service, auto)
    coverage.slot_sources.pop("auto")
    out = service.generate_single(
        policy_id=auto.id,
        holder_name="Acme Logistics",
        coverage=coverage,
        idempotency_key="gl-only",
    )
    _deliver(service, out.job)
    assert issuance_history(db, tenant_id=1, policy_ids=[auto.id]).count() == 0
    assert issuance_history(db, tenant_id=1, policy_ids=[gl.id]).count() == 1
    assert (
        DocumentVerificationService(db, tenant_id=1).lookup_by_policy_number(auto.policy_number)
        == ()
    )
    assert not db.query(AdditionalInterest).filter_by(policy_id=auto.id).count()
    db.add(
        DocumentIssuance(
            policy_id=auto.id,
            holder_name="Legacy",
            holder_name_key="legacy",
            delivery_channel="single_pdf",
        )
    )
    db.flush()
    assert issuance_history(db, tenant_id=1, policy_ids=[auto.id]).one().holder_name == "Legacy"
