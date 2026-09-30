"""Database and artifact seeding for browser E2E tests."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

from pypdf import PdfWriter
from sqlalchemy import create_engine, func, select

from core import business_time
from core.application.artifact_storage_fs import FileSystemArtifactStore
from core.application.extraction_jobs import ExtractionJobExecutor, ExtractionJobService
from core.application.malware_scan import AllowAllMalwareScanner
from core.application.notifications import NotificationService
from core.application.web_sessions import WebSessionService
from core.audit import AuditActor
from core.database import (
    Account,
    AccountPartyRole,
    AppUser,
    Base,
    CoiHolder,
    Coverage,
    Customer,
    DocumentIssuance,
    ExtractionRun,
    Party,
    Policy,
    Vehicle,
    init_db,
)
from core.db_config import engine_kwargs
from core.history_model import PolicyHistory
from core.platform.unit_of_work import UnitOfWork
from core.postgres_schema import verify_postgres_schema

LOCAL_PASSWORD = "development-secret"
LOCAL_ADMIN_EMAIL = "local-admin@localhost"
OPERATOR_EMAIL = "operator@example.com"
ADMIN_EMAIL = "admin@example.com"
POLICY_NUMBER = "E2E-COI-1"


@dataclass(frozen=True)
class E2ESeed:
    db_path: Path
    artifact_dir: Path
    policy_id: int
    customer_id: int
    assignment_select_policy_id: int
    assignment_create_policy_id: int
    assignment_create_original_account_id: int
    cancellation_policy_id: int
    operator_session_token: str
    operator_csrf_token: str
    admin_session_token: str
    admin_csrf_token: str
    review_job_uuid: str
    scanned_job_uuid: str = ""


def blank_pdf(*, width: int = 72, height: int = 72, pages: int = 1) -> bytes:
    buffer = BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=height)
    writer.write(buffer)
    return buffer.getvalue()


def _create_session(engine, *, email: str, role: str, name: str):
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=email).one_or_none()
        now = datetime.utcnow()
        if user is None:
            user = AppUser(
                email=email,
                name=name,
                domain=email.rsplit("@", 1)[-1],
                role=role,
                status="approved",
                approved_by="E2E_SEED",
                approved_at=now,
                created_at=now,
            )
            uow.session.add(user)
            uow.session.flush()
        else:
            user.role = role
            user.status = "approved"
        created = WebSessionService(uow.session).create(int(user.id), now=now)
        uow.commit()
        return created


def seed_e2e_database(
    *,
    db_path: Path,
    artifact_dir: Path,
    database_url: str | None = None,
) -> E2ESeed:
    """Create users, a sample policy/customer, and a succeeded extraction job."""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    if database_url:
        engine = create_engine(database_url, **engine_kwargs(database_url))
        verify_postgres_schema(engine)
        with engine.connect() as connection:
            populated = [
                table.name
                for table in Base.metadata.sorted_tables
                if table.name not in {"data_migration_runs", "data_migration_row_maps"}
                and connection.execute(select(func.count()).select_from(table)).scalar_one()
            ]
        if populated:
            engine.dispose()
            raise RuntimeError(
                f"E2E_DATABASE_URL must reference a fresh database; populated tables: {populated}"
            )
    else:
        engine = init_db(str(db_path))
    store = FileSystemArtifactStore(artifact_dir)

    with UnitOfWork(engine) as uow:
        # Focused Create COI tests pick "the first holder"; give them one.
        uow.session.add(
            CoiHolder(
                tenant_id=1,
                name="Baseline Holder Co",
                name_key="baseline holder co",
                address="1 Seed Street",
                city="Austin",
                state="TX",
                zip="78701",
                email="certs@baseline.example",
            )
        )
        customer_party = Party(
            tenant_id=1,
            party_type="person",
            legal_name="Ada Lovelace",
            display_name="Ada Lovelace",
            status="active",
        )
        customer = Customer(
            full_name="Ada Lovelace",
            primary_email="ada@example.com",
            primary_phone="555-0100",
            party=customer_party,
        )
        uow.session.add(customer)
        uow.session.flush()
        customer_id = int(customer.id)

        today = business_time.today()
        policy = Policy(
            policy_number=POLICY_NUMBER,
            insured_name="Ada Lovelace",
            business_name="Analytical Engines LLC",
            carrier_name="Example Mutual",
            underwriter_name="Example UW",
            naic_number="12345",
            policy_type="commercial_auto",
            status="active",
            premium="$1,000.00",
            insured_address="1 Analytical Way",
            insured_city="London",
            insured_state_code="EN",
            insured_zip="EC1A",
            effective_date=today - timedelta(days=30),
            expiration_date=today + timedelta(days=335),
            customer_id=customer_id,
            updated_at=datetime(2026, 7, 15, 12, 0),
        )
        policy.vehicles.append(Vehicle(year=2024, make="Volvo", model="VNL", vin="1" * 17))
        # An auto liability limit, so the certificate's coverages validate.
        policy.coverages.append(
            Coverage(
                coverage_code="AUTO_LIAB_CSL",
                family="auto_liability",
                type="Auto Liability",
                combined_single_limit=1_000_000,
            )
        )
        uow.session.add(policy)
        uow.session.flush()
        policy_id = int(policy.id)
        uow.session.add_all(
            [
                PolicyHistory(
                    policy_id=policy_id,
                    timestamp=datetime(2026, 7, 17, 12, 0),
                    source="Manual_Edit",
                    event_type="MANUAL_EDIT",
                    policy_version=2,
                    changes=[
                        {"field": "premium", "old_value": "$900.00", "new_value": "$1,000.00"}
                    ],
                ),
                PolicyHistory(
                    policy_id=policy_id,
                    timestamp=datetime(2026, 7, 16, 12, 0),
                    source="Extraction",
                    event_type="POLICY_UPDATED",
                    policy_version=1,
                    changes=[
                        {
                            "field": "carrier_name",
                            "old_value": "Old Mutual",
                            "new_value": "Example Mutual",
                        }
                    ],
                ),
            ]
        )

        assignment_policy_ids = []
        assignment_account_ids = []
        for suffix, named_insured in (
            ("SELECT", "Selection Example LLC"),
            ("CREATE", "Creation Example LLC"),
        ):
            organization = Party(
                tenant_id=1,
                party_type="organization",
                legal_name=named_insured,
                display_name=named_insured,
                status="active",
            )
            account = Account(
                tenant_id=1,
                account_type="commercial",
                display_name=named_insured,
                status="active",
            )
            account.roles.append(
                AccountPartyRole(
                    tenant_id=1,
                    party=organization,
                    role_code="named_insured",
                    is_primary=True,
                )
            )
            assignment_policy = Policy(
                policy_number=f"E2E-ASSIGN-{suffix}",
                insured_name=named_insured,
                business_name=named_insured,
                carrier_name="Example Mutual",
                policy_type="commercial_auto",
                account_type="commercial",
                status="active",
                effective_date=today - timedelta(days=10),
                expiration_date=today + timedelta(days=355),
                customer_id=None,
                account=account,
                updated_at=datetime(2026, 7, 16, 12, 0),
            )
            uow.session.add(assignment_policy)
            uow.session.flush()
            assignment_policy_ids.append(int(assignment_policy.id))
            assignment_account_ids.append(int(account.id))
        # A policy with a cancellation request letter, owned by the cancellation test.
        cancellation_policy = Policy(
            policy_number="E2E-CANCEL-1",
            insured_name="Cancel Candidate LLC",
            carrier_name="Example Mutual",
            policy_type="commercial_auto",
            status="active",
            # Assigned, so it stays out of the Needs assignment queue other tests empty.
            customer_id=customer_id,
            effective_date=today - timedelta(days=10),
            expiration_date=today + timedelta(days=355),
            updated_at=datetime(2026, 7, 16, 12, 0),
        )
        uow.session.add(cancellation_policy)
        uow.session.flush()
        uow.session.add(
            DocumentIssuance(
                tenant_id=1,
                issued_at=datetime(2026, 9, 1, 12, 0),
                policy_id=cancellation_policy.id,
                holder_name="Example Mutual",
                holder_name_key="example mutual",
                document_kind="cancellation_request",
                delivery_channel="download",
            )
        )
        cancellation_policy_id = int(cancellation_policy.id)
        uow.commit()

    operator = _create_session(engine, email=OPERATOR_EMAIL, role="user", name="E2E Operator")
    admin = _create_session(engine, email=ADMIN_EMAIL, role="admin", name="E2E Administrator")
    # Pre-create the local-admin user so password login reuses a known admin row.
    _create_session(
        engine,
        email=LOCAL_ADMIN_EMAIL,
        role="admin",
        name="Local administrator",
    )

    # One notification for the password-login admin, for the bell's popover.
    with UnitOfWork(engine) as uow:
        local_admin = uow.session.query(AppUser).filter_by(email=LOCAL_ADMIN_EMAIL).one()
        NotificationService(uow.session).notify(
            recipients=[int(local_admin.id)],
            kind="policy.canceled",
            title="Policy E2E-NTF canceled",
            body="E2E Fleet LLC. Canceled by the carrier: Non-payment.",
            link_path=f"/database/policies/{cancellation_policy_id}",
            dedupe_key="e2e-notification-1",
        )
        uow.commit()

    pdf = blank_pdf(pages=2)
    sha = hashlib.sha256(pdf).hexdigest()
    # Own the review job as the local-admin user so password login can open it.
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=LOCAL_ADMIN_EMAIL).one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="e2e-review.pdf",
            content_type="application/pdf",
            sha256=sha,
            idempotency_key="e2e-review-seed-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    def fake_process_pdf(content, api_key, **kwargs):
        session = kwargs["session"]
        correlation_id = kwargs["correlation_id"]
        run = ExtractionRun(
            correlation_id=correlation_id,
            document_sha256=sha,
            status="succeeded",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            completed_at=datetime.now(UTC).replace(tzinfo=None),
            steps_json=[],
        )
        session.add(run)
        session.flush()
        payload = {
            "document_type": "policy",
            "classification": {
                "policy_type": "commercial_auto",
                "document_type": "policy_declaration",
            },
            "policy": {
                "insured_name": "Ada Lovelace",
                "policy_number": "E2E-SAVE-1",
                "carrier_name": "Example Mutual",
                "effective_date": "2026-01-01",
                "expiration_date": "2027-01-01",
            },
            "field_evidence": {
                "insured_name": [{"page_number": 2, "matched_text": "Ada Lovelace"}],
            },
            "coverages": [],
            "vehicles": [],
            "drivers": [],
            "_extraction_run_id": int(run.id),
            "_source_document_sha256": sha,
        }
        return (payload, {"source": "e2e"}, None)

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="e2e-test-key",
        process_pdf=fake_process_pdf,
    )
    assert executor.execute(job_uuid) is True, "Failed to seed succeeded extraction job"

    # Sanity: result artifact must exist on disk for the live server to load.
    assert store.get(f"extractions/{job_uuid}/result.json")
    scanned_job_uuid = _seed_withheld_scan_job(engine, store)

    # Release this process's SQLite handles so uvicorn is not blocked by locks.
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            connection.exec_driver_sql("PRAGMA busy_timeout = 60000")
    engine.dispose()

    return E2ESeed(
        db_path=db_path,
        artifact_dir=artifact_dir,
        policy_id=policy_id,
        customer_id=customer_id,
        assignment_select_policy_id=assignment_policy_ids[0],
        assignment_create_policy_id=assignment_policy_ids[1],
        assignment_create_original_account_id=assignment_account_ids[1],
        cancellation_policy_id=cancellation_policy_id,
        operator_session_token=operator.raw_token,
        operator_csrf_token=operator.csrf_token,
        admin_session_token=admin.raw_token,
        admin_csrf_token=admin.csrf_token,
        review_job_uuid=job_uuid,
        scanned_job_uuid=scanned_job_uuid,
    )


def _seed_withheld_scan_job(engine, store) -> str:
    """An operator's scanned upload that identifier protection kept from the provider."""
    from unittest.mock import patch

    from modules.extraction import identifier_protection as ip

    pdf = blank_pdf()
    with UnitOfWork(engine) as uow:
        user = uow.session.query(AppUser).filter_by(email=OPERATOR_EMAIL).one()
        actor = AuditActor(user_id=int(user.id), email=user.email, role=user.role)
        created = ExtractionJobService(uow.session, store, actor=actor).create_process_pdf_job(
            content=pdf,
            filename="e2e-scan.pdf",
            content_type="application/pdf",
            sha256=hashlib.sha256(pdf).hexdigest(),
            idempotency_key="e2e-scan-seed-1",
        )
        uow.commit()
        job_uuid = str(created.snapshot.job_id)

    def blocked_process_pdf(content, api_key, **kwargs):
        return (
            {
                "document_type": "unknown",
                "extractable": False,
                "message": "The scanned document was not sent to the AI provider.",
                "classification": {"document_type": "unknown", "policy_type": "unknown"},
                "identifier_protection": {
                    "status": ip.STATUS_BLOCKED,
                    "reason_code": ip.REASON_NO_TEXT_LAYER,
                    "scanned_policy": ip.SCANNED_WITHHOLD,
                    "withheld_reasons": {ip.WITHHELD_REASON_NO_TEXT_LAYER: 1},
                    "pages_withheld": [1],
                    "notes": ["1 of 1 pages are scanned images."],
                },
            },
            {"source": "e2e"},
            None,
        )

    executor = ExtractionJobExecutor(
        engine,
        store,
        malware_scanner=AllowAllMalwareScanner(),
        api_key="e2e-test-key",
        process_pdf=blocked_process_pdf,
    )
    # The approval flag is recorded when the run finishes; OCR must count as
    # installed even where the optional OCR engine is absent.
    with patch.object(ip, "ocr_available", return_value=True):
        assert executor.execute(job_uuid) is True, "Failed to seed the withheld scan job"
    return job_uuid


def dump_seed_meta(seed: E2ESeed, path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "policy_id": seed.policy_id,
                "customer_id": seed.customer_id,
                "assignment_select_policy_id": seed.assignment_select_policy_id,
                "assignment_create_policy_id": seed.assignment_create_policy_id,
                "review_job_uuid": seed.review_job_uuid,
                "policy_number": POLICY_NUMBER,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
