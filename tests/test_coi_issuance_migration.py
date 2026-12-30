"""Exercise the additive migration on each supported database, including old prints."""

from datetime import datetime

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from alembic import command
from core.database import (
    CoiIssuancePolicy,
    DocumentFingerprintPolicy,
    DocumentFingerprintRecord,
    DocumentIssuance,
    Policy,
    init_sqlite_db,
)

PREVIOUS = "b9c0d1e2f3a4"
REVISION = "c0d1e2f3a4b5"
TABLES = {"coi_issuance_policies", "document_fingerprint_policies"}


def _legacy_rows(engine):
    with Session(engine) as session:
        policy = Policy(policy_number="RENEWED")
        session.add(policy)
        session.flush()
        session.add(
            DocumentFingerprintRecord(
                tenant_id=2,
                document_kind="certificate_of_insurance",
                policy_id=policy.id,
                content_sha256="f" * 64,
                policy_number="ORIGINAL-1",
                policy_number_key="ORIGINAL1",
            )
        )
        for kind, pid in (
            ("certificate_of_insurance", policy.id),
            ("certificate_of_insurance", None),
            ("cancellation_request", policy.id),
        ):
            session.add(
                DocumentIssuance(
                    tenant_id=2,
                    policy_id=pid,
                    issued_at=datetime(2026, 1, 1),
                    holder_name="Example",
                    holder_name_key="example",
                    document_kind=kind,
                    delivery_channel="single_pdf",
                    content_sha256="f" * 64,
                )
            )
        session.commit()


def _check(engine):
    assert TABLES <= set(inspect(engine).get_table_names())
    with Session(engine) as session:
        line = session.scalars(select(CoiIssuancePolicy)).one()
        assert line.tenant_id == 2 and line.policy_id
        assert line.policy_number == "ORIGINAL-1" and line.policy_number_key == "ORIGINAL1"
        assert line.created_at == datetime(2026, 1, 1)
        assert (
            line.slot
            is line.insurer_letter
            is line.policy_version
            is line.policy_revision_id
            is None
        )
        assert line.limits_json == {}
        assert session.query(DocumentIssuance).count() == 3


def _roundtrip(engine):
    config = Config("alembic.ini")
    _legacy_rows(engine)
    command.upgrade(config, REVISION)
    _check(engine)
    command.downgrade(config, PREVIOUS)
    assert not TABLES.intersection(inspect(engine).get_table_names())
    with Session(engine) as session:
        assert session.query(DocumentIssuance).count() == 3


def test_sqlite_issuance_migration_and_compatibility(tmp_path, monkeypatch):
    path = tmp_path / "issuance.db"
    engine = init_sqlite_db(path)
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    with engine.begin() as connection:
        for model in (CoiIssuancePolicy, DocumentFingerprintPolicy):
            model.__table__.drop(connection)
    command.stamp(Config("alembic.ini"), PREVIOUS)
    _roundtrip(engine)
    engine.dispose()
    for _ in range(2):
        engine = init_sqlite_db(path)
        _check(engine)
        engine.dispose()


@pytest.mark.postgres
def test_postgres_issuance_migration(postgres_database_factory, monkeypatch):
    url = postgres_database_factory()
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(Config("alembic.ini"), PREVIOUS)
    engine = create_engine(url)
    try:
        _roundtrip(engine)
    finally:
        engine.dispose()
