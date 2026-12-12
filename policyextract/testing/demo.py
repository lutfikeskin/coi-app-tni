"""A no-key, no-network demonstration run of the public API.

``demo_extraction()`` runs the shipped Commercial Auto declarations fixture
through an ``Extractor`` backed by a ``ReplayProvider`` and returns a one-line
summary. It needs no API key, opens no network connection and writes nothing to
disk (no result cache is configured).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from policyextract.testing.replay_fixtures import replay_fixture
from policyextract.testing.replay_provider import ReplayProvider
from policyextract.testing.synthetic_pdf import build_text_pdf

if TYPE_CHECKING:
    from policyextract.hooks import UsageMeter
    from policyextract.result import ExtractionResult

DEMO_FIXTURE = "commercial_auto_dec"


def demo_result(*, usage_meter: UsageMeter | None = None) -> ExtractionResult:
    """Run the demo fixture and return the full ``ExtractionResult``.

    ``usage_meter`` is passed to the ``Extractor`` (default: the extractor's own,
    which prices nothing). Raises ``RuntimeError`` if the run asked the provider
    for anything other than the one recorded response.
    """
    from policyextract.api import Extractor

    fixture = replay_fixture(DEMO_FIXTURE)
    provider = ReplayProvider(fixture.responses())
    result = Extractor(provider, usage_meter=usage_meter).extract(
        build_text_pdf(list(fixture.pdf_lines)),
        product=fixture.product,
        document_type=fixture.document_type,
    )
    if provider.unexpected or provider.unused_responses():
        raise RuntimeError(
            "the demo run did not use exactly its recorded response: "
            f"unexpected={provider.unexpected} unused={provider.unused_responses()}"
        )
    return result


def summarize(result: ExtractionResult) -> str:
    """``disposition=... product=... document_type=... coverages=N provider_calls=N``."""
    coverages = result.payload.get("coverages")
    return " ".join(
        (
            f"disposition={result.disposition.value}",
            f"product={result.routing.product}",
            f"document_type={result.routing.document_type}",
            f"coverages={len(coverages) if isinstance(coverages, list) else 0}",
            f"provider_calls={result.usage.provider_calls}",
        )
    )


def demo_extraction() -> str:
    """Run the demo and return its one-line summary."""
    return summarize(demo_result())


__all__ = ["DEMO_FIXTURE", "demo_extraction", "demo_result", "summarize"]
