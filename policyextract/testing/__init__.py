"""Provider-free helpers for testing code that uses the library.

* ``ReplayProvider`` replays recorded structured responses by request type,
  with no network, SDK or clock.
* ``build_text_pdf`` writes a deterministic one-page PDF with known text.
* ``replay_fixture`` returns one of the three shipped synthetic fixtures
  (``REPLAY_FIXTURE_NAMES``): a recorded response and the PDF lines it answers.
* ``demo_extraction()`` runs the Commercial Auto declarations fixture through an
  ``Extractor`` and returns a one-line summary; it needs no API key and opens no
  network connection::

      python -c "from policyextract.testing import demo_extraction; print(demo_extraction())"

Importing this package loads no pipeline and no provider SDK; ``demo_result``
loads the pipeline when it runs.
"""

from __future__ import annotations

from policyextract.testing.demo import DEMO_FIXTURE, demo_extraction, demo_result, summarize
from policyextract.testing.replay_fixtures import (
    REPLAY_FIXTURE_NAMES,
    ReplayFixture,
    replay_fixture,
    replay_fixture_text,
)
from policyextract.testing.replay_provider import (
    REPLAY_DOCUMENT_TOKEN,
    REPLAY_LATENCY_MS,
    REPLAY_TOKEN_USAGE,
    ReplayProvider,
)
from policyextract.testing.synthetic_pdf import build_text_pdf

__all__ = [
    "DEMO_FIXTURE",
    "REPLAY_DOCUMENT_TOKEN",
    "REPLAY_FIXTURE_NAMES",
    "REPLAY_LATENCY_MS",
    "REPLAY_TOKEN_USAGE",
    "ReplayFixture",
    "ReplayProvider",
    "build_text_pdf",
    "demo_extraction",
    "demo_result",
    "replay_fixture",
    "replay_fixture_text",
    "summarize",
]
