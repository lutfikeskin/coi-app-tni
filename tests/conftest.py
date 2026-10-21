import os
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from unittest.mock import patch

from sqlalchemy import func
from sqlalchemy.engine import make_url

from core.database import AppEvent, AuditEvent, Base, create_engine, get_session
from core.db_config import engine_kwargs, is_postgres_url
from core.postgres_schema import verify_postgres_schema
from modules.extraction.extraction_types import ExtractionContext
from modules.extraction.identifier_protection import (
    STATUS_PROTECTED,
    IdentifierVault,
    ProtectionResult,
)

DISPOSABLE_DATABASE_PREFIX = "coi_pytest_"
DISPOSABLE_DATABASE_SUFFIX = "_test"
LOCAL_DATABASE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
POSTGRES_TESTS_ALLOW_ANY_VAR = "COI_POSTGRES_TESTS_ALLOW_ANY"
DISPOSABLE_DATABASE_RULE = (
    "PostgreSQL tests only run against a disposable database: the database name "
    f"must start with '{DISPOSABLE_DATABASE_PREFIX}' or end with "
    f"'{DISPOSABLE_DATABASE_SUFFIX}', or {POSTGRES_TESTS_ALLOW_ANY_VAR}=1 "
    "must be set explicitly. The administration URL may also be a local host "
    f"({', '.join(sorted(LOCAL_DATABASE_HOSTS))})."
)
# Exported by a developer's shell, these would send unit tests that build their
# own SQLite files (init_db(tmp_path / ...)) to a real database instead.
AMBIENT_DATABASE_VARS = ("DATABASE_URL", "SQLITE_DB_PATH")
# Values taken out of the environment at configure time, before any fixture of
# any scope runs; only PostgreSQL-marked tests and fixtures get them back.
_AMBIENT_DATABASE: dict[str, str] = {}


def ambient_database_url() -> str:
    return (_AMBIENT_DATABASE.get("DATABASE_URL") or "").strip()


def is_disposable_postgres_url(url_text: str, env=None, *, allow_local_host: bool = False) -> bool:
    """Return True when a test may mutate and clean up this database.

    A local host alone is not enough for a target database: a developer's
    local copy of production also lives on localhost. ``allow_local_host`` is
    for the administration URL, which only creates and drops the generated
    ``coi_pytest_*`` databases. Parse failures count as non-disposable so the
    caller's failure text can stay free of the URL itself.
    """
    source = os.environ if env is None else env
    if (source.get(POSTGRES_TESTS_ALLOW_ANY_VAR) or "").strip() == "1":
        return True
    try:
        url = make_url(url_text)
    except Exception:
        return False
    database = (url.database or "").strip()
    host = (url.host or "").strip().lower()
    if database.startswith(DISPOSABLE_DATABASE_PREFIX) or database.endswith(
        DISPOSABLE_DATABASE_SUFFIX
    ):
        return True
    if not allow_local_host:
        return False
    if host and host not in LOCAL_DATABASE_HOSTS:
        return False
    # A local (or absent) authority host is not enough: libpq also accepts
    # host= / hostaddr= in the query string and those override the authority,
    # so every such entry must be local or a socket path.
    query_hosts = []
    for key in ("host", "hostaddr"):
        value = url.query.get(key)
        values = value if isinstance(value, (tuple, list)) else ([value] if value else [])
        for item in values:
            # libpq accepts a comma-separated failover list; every entry counts.
            query_hosts.extend(part for part in str(item).split(",") if part.strip())
    return all(
        entry.strip().lower() in LOCAL_DATABASE_HOSTS or entry.strip().startswith("/")
        for entry in query_hosts
    )


def assert_disposable_postgres_url(
    url_text: str, *, setting: str, env=None, allow_local_host: bool = False
) -> None:
    """Fail the test unless the URL is disposable; the message names the rule only."""
    if not is_disposable_postgres_url(url_text, env, allow_local_host=allow_local_host):
        pytest.fail(f"{setting} refused: {DISPOSABLE_DATABASE_RULE}", pytrace=False)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "postgres: integration tests requiring DATABASE_URL PostgreSQL",
    )
    # Session-scoped fixtures (the browser suite's seed among them) run before
    # any function-scoped guard, so hide an exported database here.
    for name in AMBIENT_DATABASE_VARS:
        value = os.environ.pop(name, None)
        if value is not None:
            _AMBIENT_DATABASE[name] = value


def pytest_collection_modifyitems(config, items):
    if ambient_database_url():
        return
    skip = pytest.mark.skip(reason="DATABASE_URL not set")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolate_from_ambient_database(request, monkeypatch):
    """Only PostgreSQL-marked tests see DATABASE_URL; the rest stay on SQLite."""
    if request.node.get_closest_marker("postgres") is None:
        for name in AMBIENT_DATABASE_VARS:
            monkeypatch.delenv(name, raising=False)
    else:
        for name, value in _AMBIENT_DATABASE.items():
            monkeypatch.setenv(name, value)


@pytest.fixture(autouse=True)
def _clear_gmail_access_token_cache():
    from core.gmail_credentials import _ACCESS_TOKENS

    _ACCESS_TOKENS.clear()
    yield
    _ACCESS_TOKENS.clear()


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
    url = ambient_database_url()
    if not is_postgres_url(url):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    assert_disposable_postgres_url(url, setting="DATABASE_URL")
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
    target_url_text = ambient_database_url()
    admin_url_text = (os.getenv("POSTGRES_ADMIN_URL") or "").strip()
    if not target_url_text or not is_postgres_url(target_url_text):
        pytest.skip("DATABASE_URL not set to PostgreSQL")
    if not admin_url_text or not is_postgres_url(admin_url_text):
        pytest.skip("POSTGRES_ADMIN_URL not set to a PostgreSQL administration database")
    assert_disposable_postgres_url(target_url_text, setting="DATABASE_URL")
    assert_disposable_postgres_url(
        admin_url_text, setting="POSTGRES_ADMIN_URL", allow_local_host=True
    )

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
