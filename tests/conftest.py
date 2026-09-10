import os
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from sqlalchemy import func
from sqlalchemy.engine import make_url

from unittest.mock import patch

from core.database import AppEvent, AuditEvent, Base, create_engine, get_session
from core.db_config import engine_kwargs, is_postgres_url, resolve_database_url
from core.postgres_schema import verify_postgres_schema
from modules.extraction.extraction_types import ExtractionContext
from modules.extraction.identifier_protection import (
    STATUS_PROTECTED,
    IdentifierVault,
    ProtectionResult,
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "postgres: integration tests requiring DATABASE_URL PostgreSQL",
    )


def pytest_collection_modifyitems(config, items):
    if os.getenv("DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="DATABASE_URL not set")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def mock_db_session():
    """Creates an in-memory SQLite database for testing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    yield session
    session.close()


@pytest.fixture(scope="session")
def postgres_engine():
    """Connect to an explicitly configured, Alembic-current PostgreSQL test DB."""
    url = resolve_database_url()
    if not is_postgres_url(url):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    engine = create_engine(url, **engine_kwargs(url))
    verify_postgres_schema(engine)
    with engine.connect() as connection:
        baseline_event_id = connection.execute(func.max(AppEvent.id).select()).scalar_one()
        baseline_audit_id = connection.execute(func.max(AuditEvent.id).select()).scalar_one()
    try:
        yield engine
    finally:
        with engine.begin() as connection:
            if baseline_event_id is None:
                connection.execute(AppEvent.__table__.delete())
            else:
                connection.execute(
                    AppEvent.__table__.delete().where(AppEvent.id > baseline_event_id)
                )
            if baseline_audit_id is None:
                connection.execute(AuditEvent.__table__.delete())
            else:
                connection.execute(
                    AuditEvent.__table__.delete().where(AuditEvent.id > baseline_audit_id)
                )
        engine.dispose()


@pytest.fixture
def postgres_database_factory():
    """Create Alembic lifecycle databases through an explicit admin URL."""
    target_url_text = (os.getenv("DATABASE_URL") or "").strip()
    admin_url_text = (os.getenv("POSTGRES_ADMIN_URL") or "").strip()
    if not target_url_text or not is_postgres_url(target_url_text):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    if not admin_url_text or not is_postgres_url(admin_url_text):
        pytest.skip("POSTGRES_ADMIN_URL not set to a PostgreSQL administration database")

    target_url = make_url(target_url_text)
    if not target_url.username:
        pytest.skip("DATABASE_URL must identify the application role")
    admin_engine = create_engine(admin_url_text, isolation_level="AUTOCOMMIT")
    created: list[str] = []

    def create_database() -> str:
        database_name = f"coi_pytest_{uuid4().hex}"
        quote = admin_engine.dialect.identifier_preparer.quote_identifier
        with admin_engine.connect() as connection:
            connection.exec_driver_sql(
                f"CREATE DATABASE {quote(database_name)} OWNER {quote(target_url.username)}"
            )
        created.append(database_name)
        return target_url.set(database=database_name).render_as_string(hide_password=False)

    try:
        yield create_database
    finally:
        quote = admin_engine.dialect.identifier_preparer.quote_identifier
        with admin_engine.connect() as connection:
            for database_name in reversed(created):
                connection.exec_driver_sql(
                    f"DROP DATABASE IF EXISTS {quote(database_name)} WITH (FORCE)"
                )
        admin_engine.dispose()


def passthrough_protection(file_bytes: bytes, **_kwargs) -> ProtectionResult:
    """Protection stand-in for pipeline tests that use non-PDF placeholder bytes."""
    return ProtectionResult(
        status=STATUS_PROTECTED,
        protected_bytes=file_bytes,
        vault=IdentifierVault(),
        page_count=1,
    )


@pytest.fixture
def passthrough_identifier_protection():
    """Bypass PDF redaction so pipeline tests can drive fake document bytes.

    Real protection is exercised by tests/test_identifier_protection.py.
    """
    with patch(
        "modules.extraction.pipeline.protect_document",
        side_effect=passthrough_protection,
    ) as patched:
        yield patched


@pytest.fixture
def sample_bytes():
    """Returns dummy PDF bytes."""
    return b"%PDF-1.4 header dummy content"


@pytest.fixture
def mock_context(sample_bytes):
    """Returns a fresh ExtractionContext."""
    return ExtractionContext(
        file_bytes=sample_bytes,
        file_hash="dummy_hash_123",
    )


class StubPdfProcessor:
    """Minimal PdfProcessor stand-in for routing hint unit tests."""

    def __init__(self, text: str):
        self._text = text

    def extract_text(self, page_indices: list[int]) -> str:
        return self._text


@pytest.fixture
def stub_pdf_processor():
    def _factory(text: str) -> StubPdfProcessor:
        return StubPdfProcessor(text)

    return _factory
