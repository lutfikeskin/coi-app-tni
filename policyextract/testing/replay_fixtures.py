"""The three synthetic replay fixtures, shipped as package resources.

Each fixture is a recorded structured response written by hand (carrier
"Example Mutual", insured "Example Trucking LLC" or "Pat Example", the public
example VIN ``1HGCM82633A004352``) and the lines of the synthetic PDF it answers.
Nothing in them comes from a real policy. The response files live in
``policyextract/testing/fixtures/``; the product and document type a fixture
pins are read from its own ``classification`` block.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files

_SYNTHETIC_VIN = "1HGCM82633A004352"
_ONE_SHOT = "universal_one_shot"
_CERTIFICATE = "coi_summary"


@dataclass(frozen=True)
class ReplayFixture:
    """One recorded response and the synthetic PDF lines it answers.

    ``request_type`` is the provider request the response answers; ``product``
    and ``document_type`` are the values a caller pins so that no classifier
    request is needed (``Extractor.extract(..., product=..., document_type=...)``).
    """

    name: str
    file_name: str
    request_type: str
    pdf_lines: tuple[str, ...]
    response_text: str
    product: str
    document_type: str

    def responses(self) -> dict[str, list[str]]:
        """The mapping ``ReplayProvider`` takes: one response for one request."""
        return {self.request_type: [self.response_text]}


# name -> (request type, PDF lines), in the order the fixtures were frozen.
_FIXTURES: dict[str, tuple[str, tuple[str, ...]]] = {
    "commercial_auto_dec": (
        _ONE_SHOT,
        (
            "COMMERCIAL AUTO POLICY DECLARATIONS",
            "Example Mutual Insurance Company",
            "Policy Number CA-0000001",
            "Named Insured Example Trucking LLC",
            "100 Example Street, Springfield, IL 62701",
            "Policy Period 2026-01-01 to 2027-01-01",
            "Combined Single Limit 1,000,000",
            "Uninsured Motorist Bodily Injury 100,000 / 300,000",
            "Comprehensive Deductible 1,000",
            f"VIN {_SYNTHETIC_VIN}",
        ),
    ),
    "commercial_auto_coi": (
        _CERTIFICATE,
        (
            "CERTIFICATE OF LIABILITY INSURANCE",
            "Commercial Auto",
            "Example Mutual Insurance Company",
            "Policy Number CA-0000001",
            "Insured Example Trucking LLC",
            "Certificate Holder Example Holder Inc",
        ),
    ),
    "personal_auto_dec": (
        _ONE_SHOT,
        (
            "PERSONAL AUTO POLICY DECLARATIONS",
            "Example Mutual Insurance Company",
            "Policy Number PA-0000001",
            "Named Insured Pat Example",
            "Bodily Injury 100,000 / 300,000",
            "Collision Deductible 500",
        ),
    ),
}

REPLAY_FIXTURE_NAMES: tuple[str, ...] = tuple(_FIXTURES)


def replay_fixture_text(file_name: str) -> str:
    """The text of a shipped fixture file, for example ``"commercial_auto_dec.json"``."""
    if file_name not in {f"{name}.json" for name in _FIXTURES}:
        raise KeyError(f"no shipped replay fixture named {file_name!r}")
    resource = files("policyextract.testing").joinpath("fixtures", file_name)
    return resource.read_text(encoding="utf-8")


def replay_fixture(name: str) -> ReplayFixture:
    """The fixture ``name`` (one of ``REPLAY_FIXTURE_NAMES``)."""
    if name not in _FIXTURES:
        raise KeyError(f"no shipped replay fixture named {name!r}")
    request_type, pdf_lines = _FIXTURES[name]
    file_name = f"{name}.json"
    text = replay_fixture_text(file_name)
    classification = json.loads(text)["classification"]
    return ReplayFixture(
        name=name,
        file_name=file_name,
        request_type=request_type,
        pdf_lines=pdf_lines,
        response_text=text,
        product=classification["policy_type"],
        document_type=classification["document_type"],
    )


__all__ = [
    "REPLAY_FIXTURE_NAMES",
    "ReplayFixture",
    "replay_fixture",
    "replay_fixture_text",
]
