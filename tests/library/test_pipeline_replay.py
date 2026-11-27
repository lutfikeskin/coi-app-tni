"""End-to-end replay oracle for the extraction pipeline.

Each case runs the real ``ExtractionPipeline`` (sandboxed PDF read, routing,
prompt and schema selection, parsing, assembly, normalization, validation,
optional targeted verification, cache save and cleanup) on a synthetic PDF,
against ``ReplayProvider`` returning a recorded synthetic response. The
SHA-256 of the result payload, with volatile keys removed, is frozen. A later
code move that changes the payload in any way changes the hash.

All values are synthetic. No network, provider SDK or real document is used.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import socket
from dataclasses import dataclass
from pathlib import Path

import pypdf
import pytest

from core.application.usage_service import UsageService
from core.platform.pdf_sandbox import read_pdf
from modules.extraction.document_routing import routing_needs_llm_classifier
from modules.extraction.extraction_contract import EXTRACTION_MODEL
from modules.extraction.pdf_ops import PdfProcessor
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.products.commercial_auto.verification import (
    TARGETED_VERIFICATION_REQUEST_TYPE,
)
from modules.extraction.provider import OpaqueDocumentReference, StructuredGenerationRequest
from modules.extraction.validation import derive_system_review_from_payload
from tests.library.support.replay_provider import (
    REPLAY_DOCUMENT_TOKEN,
    ReplayProvider,
)
from tests.library.support.synthetic_pdf import build_text_pdf

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "replay"
SYNTHETIC_VIN = "1HGCM82633A004352"

# Keys removed at any depth before hashing. Extend only with a key proven to
# differ between two runs of identical input, and record the evidence in the
# ExecPlan's Surprises & Discoveries.
_VOLATILE_KEYS = frozenset(
    {
        "correlation_id",
        "duration_ms",
        "latency_ms",
        "cache_version",
        "created_at",
        "started_at",
        "finished_at",
        "extraction_run_id",
        "timestamp",
    }
)

# Frozen replay hashes. If one changes, the pipeline output changed: find out
# why before updating it, and never update it inside a "pure move".
EXPECTED_COMMERCIAL_AUTO_DEC_HASH = (
    "af061bc984433104cdae7ff79817fe0212d3a591ab9d2833dcffa909bd57914b"
)
EXPECTED_COMMERCIAL_AUTO_COI_HASH = (
    "46dd82752293224e6235dd2df3781e2daf08c339043773506aa5b4126cd17963"
)
EXPECTED_PERSONAL_AUTO_DEC_HASH = "7a6163335d72f3484a30db8a4c9670ef7ad4b3de2665bdd5c70a89b650a41339"
EXPECTED_INVALID_VIN_HASH = "0dfc0294f43495e1c436f85c454c52800fa93ba086daab6ee2a23536b80fa154"


@dataclass(frozen=True)
class ReplayCase:
    fixture: str
    request_type: str
    user_policy_type: str
    user_document_type: str
    pdf_lines: tuple[str, ...]


COMMERCIAL_AUTO_DEC = ReplayCase(
    fixture="commercial_auto_dec.json",
    request_type="universal_one_shot",
    user_policy_type="commercial_auto",
    user_document_type="declarations_page",
    pdf_lines=(
        "COMMERCIAL AUTO POLICY DECLARATIONS",
        "Example Mutual Insurance Company",
        "Policy Number CA-0000001",
        "Named Insured Example Trucking LLC",
        "100 Example Street, Springfield, IL 62701",
        "Policy Period 2026-01-01 to 2027-01-01",
        "Combined Single Limit 1,000,000",
        "Uninsured Motorist Bodily Injury 100,000 / 300,000",
        "Comprehensive Deductible 1,000",
        f"VIN {SYNTHETIC_VIN}",
    ),
)

COMMERCIAL_AUTO_COI = ReplayCase(
    fixture="commercial_auto_coi.json",
    request_type="coi_summary",
    user_policy_type="commercial_auto",
    user_document_type="certificate_of_insurance",
    pdf_lines=(
        "CERTIFICATE OF LIABILITY INSURANCE",
        "Commercial Auto",
        "Example Mutual Insurance Company",
        "Policy Number CA-0000001",
        "Insured Example Trucking LLC",
        "Certificate Holder Example Holder Inc",
    ),
)

PERSONAL_AUTO_DEC = ReplayCase(
    fixture="personal_auto_dec.json",
    request_type="universal_one_shot",
    user_policy_type="personal_auto",
    user_document_type="declarations_page",
    pdf_lines=(
        "PERSONAL AUTO POLICY DECLARATIONS",
        "Example Mutual Insurance Company",
        "Policy Number PA-0000001",
        "Named Insured Pat Example",
        "Bodily Injury 100,000 / 300,000",
        "Collision Deductible 500",
    ),
)

INVALID_VIN_VERIFICATION_FIXTURE = "commercial_auto_vin_unresolved_verification.json"


def _strip_volatile(value):
    """Return a copy of ``value`` without any ``_VOLATILE_KEYS`` key, at any depth."""
    if isinstance(value, dict):
        return {
            key: _strip_volatile(item) for key, item in value.items() if key not in _VOLATILE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_strip_volatile(item) for item in value]
    return value


def _replay_hash(data: dict) -> str:
    canonical = json.dumps(_strip_volatile(data), sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _fixture_text(name: str) -> str:
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


@pytest.fixture
def replay_env(monkeypatch, tmp_path):
    """Isolate the local result cache and refuse any network connection."""
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(tmp_path / "extraction-cache"))

    def _no_network(*_args, **_kwargs):
        raise AssertionError("replay tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    return tmp_path


def _run_replay(session, case: ReplayCase, responses: dict[str, list[str]]):
    pdf = build_text_pdf(list(case.pdf_lines))
    provider = ReplayProvider(responses)
    pipeline = ExtractionPipeline(
        session=session,
        provider=provider,
        # The real service on the test SQLite session: the pipeline reads only
        # its pricing table, so costs in the payload are the production ones.
        usage_service=UsageService(session),
    )
    data, usage, error = pipeline.run(
        pdf,
        force_refresh=True,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
    )
    return pdf, provider, data, usage, error


def _assert_single_extraction_call(provider: ReplayProvider, case: ReplayCase, pdf: bytes):
    document = OpaqueDocumentReference(REPLAY_DOCUMENT_TOKEN)
    extraction_requests = provider.requests_of_type(case.request_type)
    assert len(extraction_requests) == 1
    request = extraction_requests[0]
    assert isinstance(request, StructuredGenerationRequest)
    assert request.model == EXTRACTION_MODEL
    assert request.request_type == case.request_type
    assert request.document == document
    # The user's product choice skips the classifier entirely.
    assert not routing_needs_llm_classifier(case.user_policy_type, None, None)
    assert provider.requests_of_type("classification") == []
    assert provider.uploaded == [pdf]
    # Cleanup ran exactly once for the one uploaded document.
    assert provider.deleted == [document]
    assert provider.unused_responses() == {}


def _assert_clean_replay(session, case: ReplayCase, expected_hash: str):
    pdf, provider, data, usage, error = _run_replay(
        session, case, {case.request_type: [_fixture_text(case.fixture)]}
    )

    assert error is None
    assert data is not None
    assert data["validation"]["summary"]["total_count"] == 0
    review = derive_system_review_from_payload(data)
    assert review.disposition == "PASS"
    assert review.reason_codes == ()
    assert data["classification"]["policy_type"] == case.user_policy_type
    assert data["classification"]["document_type"] == case.user_document_type

    _assert_single_extraction_call(provider, case, pdf)
    assert provider.requests_of_type(TARGETED_VERIFICATION_REQUEST_TYPE) == []
    assert len(provider.requests) == 1

    assert usage["prompt_tokens"] == 1000
    assert usage["output_tokens"] == 200
    assert usage["total_tokens"] == 1200
    assert usage["llm_retries"] == 0
    assert usage["source"] == "api"

    assert _replay_hash(data) == expected_hash
    return data


# --- synthetic PDF self-tests ---------------------------------------------


def test_synthetic_pdf_text_is_extracted_by_pypdf():
    lines = [
        "COMMERCIAL AUTO POLICY DECLARATIONS",
        "Parentheses (stay) literal",
        "Back\\slash and ) unbalanced (",
        "Example Mutual Insurance Company",
    ]
    pdf = build_text_pdf(lines)

    reader = pypdf.PdfReader(io.BytesIO(pdf), strict=True)
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    for line in lines:
        assert line in text


def test_synthetic_pdf_is_accepted_by_the_app_pdf_sandbox():
    lines = list(COMMERCIAL_AUTO_DEC.pdf_lines)
    pdf = build_text_pdf(lines)

    document = read_pdf(pdf)
    assert document.page_count == 1
    assert len(document.pages) == 1
    for line in lines:
        assert line in document.pages[0].text

    processor = PdfProcessor(pdf)
    assert processor.get_page_count() == 1
    assert "commercial auto policy declarations" in processor.early_page_text_lower()


def test_synthetic_pdf_is_byte_deterministic():
    lines = list(PERSONAL_AUTO_DEC.pdf_lines)
    assert build_text_pdf(lines) == build_text_pdf(lines)
    assert build_text_pdf(lines) != build_text_pdf(lines + ["extra"])


# --- replay provider self-test --------------------------------------------


def test_replay_provider_names_the_exhausted_request_type():
    provider = ReplayProvider({"classification": ["{}"]})
    request = StructuredGenerationRequest(
        model=EXTRACTION_MODEL,
        prompt="synthetic",
        response_schema={"type": "OBJECT"},
        request_type="classification",
    )
    first = provider.generate_structured(request)
    assert first.text == "{}"
    assert first.usage.total_tokens == 1200
    assert first.latency_ms == 5
    assert first.model == EXTRACTION_MODEL
    with pytest.raises(AssertionError, match="classification"):
        provider.generate_structured(request)
    with pytest.raises(AssertionError, match="universal_one_shot"):
        provider.generate_structured(
            StructuredGenerationRequest(
                model=EXTRACTION_MODEL,
                prompt="synthetic",
                response_schema={"type": "OBJECT"},
                request_type="universal_one_shot",
            )
        )
    assert len(provider.requests) == 3
    assert provider.retries_for("any") == 0
    assert provider.last_call_retries() == 0


# --- pipeline replay oracles ----------------------------------------------


def test_commercial_auto_declarations_replay_hash_is_frozen(mock_db_session, replay_env):
    data = _assert_clean_replay(
        mock_db_session, COMMERCIAL_AUTO_DEC, EXPECTED_COMMERCIAL_AUTO_DEC_HASH
    )
    assert data["policy_data_source"] == "full_policy"
    assert [row["coverage_code"] for row in data["coverages"]] == [
        "AUTO_LIAB_CSL",
        "UM_BI",
        "COMP",
    ]
    assert data["vehicles"][0]["vin"] == SYNTHETIC_VIN
    # One vehicle, valid identifiers, no ambiguous coverage: not eligible.
    assert data["verification"]["status"] == "not_eligible"
    assert data["verification"]["call_count"] == 0


def test_commercial_auto_certificate_replay_hash_is_frozen(mock_db_session, replay_env):
    data = _assert_clean_replay(
        mock_db_session, COMMERCIAL_AUTO_COI, EXPECTED_COMMERCIAL_AUTO_COI_HASH
    )
    assert data["policy_data_source"] == "coi_summary"
    assert data["coi_summary"]["policies"][0]["policy_number"] == "CA-0000001"
    assert data["verification"]["status"] == "not_eligible"
    assert data["verification"]["call_count"] == 0


def test_personal_auto_declarations_replay_hash_is_frozen(mock_db_session, replay_env):
    data = _assert_clean_replay(mock_db_session, PERSONAL_AUTO_DEC, EXPECTED_PERSONAL_AUTO_DEC_HASH)
    assert data["policy_data_source"] == "full_policy"
    assert [row["coverage_code"] for row in data["coverages"]] == [
        "AUTO_LIAB_BI",
        "AUTO_LIAB_PD",
        "COLL",
    ]
    # The generic Personal Auto profile has no targeted verification hook.
    assert "verification" not in data


def test_invalid_vin_replay_blocks(mock_db_session, replay_env):
    case = COMMERCIAL_AUTO_DEC
    extraction = _fixture_text(case.fixture).replace(SYNTHETIC_VIN, "INVALIDVIN")
    assert "INVALIDVIN" in extraction
    pdf, provider, data, _usage, error = _run_replay(
        mock_db_session,
        case,
        {
            case.request_type: [extraction],
            # INVALID_VIN makes the field eligible for the one verifier pass;
            # the recorded verifier cannot see the VIN and changes nothing.
            TARGETED_VERIFICATION_REQUEST_TYPE: [_fixture_text(INVALID_VIN_VERIFICATION_FIXTURE)],
        },
    )

    assert error is None
    assert data is not None
    review = derive_system_review_from_payload(data)
    assert review.disposition == "BLOCK"
    assert "INVALID_VIN" in review.reason_codes
    assert data["validation"]["summary"]["reason_code_counts"]["INVALID_VIN"] == 1

    _assert_single_extraction_call(provider, case, pdf)
    verification_requests = provider.requests_of_type(TARGETED_VERIFICATION_REQUEST_TYPE)
    assert len(verification_requests) == 1
    assert verification_requests[0].model == EXTRACTION_MODEL
    assert verification_requests[0].document == OpaqueDocumentReference(REPLAY_DOCUMENT_TOKEN)
    assert data["verification"]["status"] == "no_correction"
    assert data["verification"]["call_count"] == 1
    assert data["verification"]["unresolved_count"] == 1
    assert data["vehicles"][0]["vin"] == "INVALIDVIN"

    assert _replay_hash(data) == EXPECTED_INVALID_VIN_HASH


def test_replay_hash_detects_payload_change(mock_db_session, replay_env):
    case = COMMERCIAL_AUTO_DEC
    changed = copy.deepcopy(json.loads(_fixture_text(case.fixture)))
    csl = changed["coverages"][0]
    assert csl["coverage_code"] == "AUTO_LIAB_CSL"
    csl["limits"]["combined_single_limit"] = 2_000_000

    _pdf, _provider, data, _usage, error = _run_replay(
        mock_db_session, case, {case.request_type: [json.dumps(changed)]}
    )

    assert error is None
    assert data["coverages"][0]["limits"]["combined_single_limit"] == 2_000_000
    assert _replay_hash(data) != EXPECTED_COMMERCIAL_AUTO_DEC_HASH


def test_strip_volatile_removes_listed_keys_at_any_depth():
    payload = {
        "keep": 1,
        "duration_ms": 9,
        "nested": [{"latency_ms": 3, "value": "x"}, {"timestamp": "t"}],
        "inner": {"correlation_id": "c", "deep": {"created_at": "d", "kept": True}},
    }
    assert _strip_volatile(payload) == {
        "keep": 1,
        "nested": [{"value": "x"}, {}],
        "inner": {"deep": {"kept": True}},
    }
