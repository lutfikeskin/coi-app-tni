import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from core.database import Base, create_engine, get_session
from modules.extraction.extraction_types import ExtractionContext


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
