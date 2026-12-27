"""Inline documents, the ``decide`` operation and decision-based routing. No network."""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("google.genai", reason="google-genai (the 'gemini' extra) is not installed")

from policyextract.config import ExtractorConfig
from policyextract.decision_routing import (
    DECISION_MIN_CONFIDENCE,
    DECISION_MODEL,
    DECISION_SIGNAL,
    classify_by_decision,
)
from policyextract.errors import ProviderBudgetExceeded
from policyextract.pipeline.runner import ExtractionPipeline
from policyextract.prompting.decision_questions import CLASSIFICATION_QUESTIONS
from policyextract.prompting.schemas import CLASSIFICATION_SCHEMA
from policyextract.providers import gemini
from policyextract.providers.base import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionRequest,
    DecisionResult,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    TokenUsage,
)
from policyextract.testing import ReplayProvider, build_text_pdf

PDF = b"%PDF-1.4 synthetic document"


class Meter:
    """Records reservations and how each one ended."""

    def __init__(self, *, refuse: bool = False) -> None:
        self.refuse = refuse
        self.settled: list[dict] = []
        self.released = 0

    def reserve(self, **_kwargs):
        return None if self.refuse else "reservation"

    def settle(self, _reservation, **kwargs) -> None:
        self.settled.append(kwargs)

    def release(self, _reservation) -> None:
        self.released += 1


def _client(answers=None, *, error: Exception | None = None):
    client = MagicMock()
    client.files.upload.return_value = SimpleNamespace(
        name="files/synthetic", uri="https://files.invalid/synthetic"
    )
    client.models.generate_content.return_value = SimpleNamespace(
        text="{}", usage_metadata=None, response_id=None
    )
    client.decisions.create.return_value = SimpleNamespace(
        answers=answers or {"kind": SimpleNamespace(choice="a", confidence=0.97)},
        usage=SimpleNamespace(total_input_tokens=845),
    )
    client.decisions.create.side_effect = error
    return client


def _question_request(document, **kwargs) -> DecisionRequest:
    return DecisionRequest(
        model=DECISION_MODEL,
        questions={"kind": ChoiceQuestion("Which?", {"a": "First.", "b": "Second."})},
        document=document,
        **kwargs,
    )


# --- inline documents -------------------------------------------------------------------


def test_inline_document_never_touches_the_files_api() -> None:
    client = _client()
    provider = gemini.GeminiProvider(client=client, inline_documents=True)

    document = provider.upload_document(PDF)
    provider.generate_structured(
        StructuredGenerationRequest(
            model="m", prompt="extract", response_schema={"type": "OBJECT"}, document=document
        )
    )
    part, prompt = client.models.generate_content.call_args.kwargs["contents"]
    assert (part.inline_data.data, part.inline_data.mime_type) == (PDF, "application/pdf")
    assert prompt == "extract"
    assert provider.provider_file_name(document) is None

    provider.delete_document(document)
    provider.delete_document(document)
    assert provider._documents == {}
    client.files.upload.assert_not_called()
    client.files.delete.assert_not_called()


def test_a_document_over_the_inline_limit_is_uploaded_and_deleted(monkeypatch) -> None:
    monkeypatch.setattr(gemini, "INLINE_DOCUMENT_MAX_BYTES", len(PDF) - 1)
    client = _client()
    provider = gemini.GeminiProvider(client=client, inline_documents=True)

    provider.delete_document(provider.upload_document(PDF))

    client.files.upload.assert_called_once()
    client.files.delete.assert_called_once_with(name="files/synthetic")


def test_documents_are_uploaded_unless_inline_is_asked_for() -> None:
    client = _client()
    gemini.GeminiProvider(client=client).upload_document(PDF)
    client.files.upload.assert_called_once()


# --- decide -----------------------------------------------------------------------------


def test_decide_sends_the_document_and_reports_usage() -> None:
    client, meter = _client(), Meter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, inline_documents=True)

    result = provider.decide(_question_request(provider.upload_document(PDF), last_page=2))

    assert result.answers == {"kind": ChoiceAnswer("a", 0.97)}
    assert result.usage == TokenUsage(input_tokens=845, total_tokens=845)
    assert result.model == DECISION_MODEL
    sent = client.decisions.create.call_args.kwargs
    assert sent["api_version"] == "v1beta"
    (block,) = sent["input"]
    assert base64.b64decode(block["data"]) == PDF
    assert block["processing"]["page_options"] == {
        "start_page": 1,
        "end_page": 2,
        "content_layers": ["page_image", "page_text"],
    }
    assert sent["questions"]["kind"] == {
        "type": "choice",
        "instructions": "Which?",
        "criteria": {"a": "First.", "b": "Second."},
    }
    assert [s["status"] for s in meter.settled] == ["success"]


def test_decide_refers_to_an_uploaded_document_by_uri() -> None:
    client = _client()
    provider = gemini.GeminiProvider(client=client)
    provider.decide(_question_request(provider.upload_document(PDF)))
    assert client.decisions.create.call_args.kwargs["input"] == [
        {
            "type": "document",
            "mime_type": "application/pdf",
            "uri": "https://files.invalid/synthetic",
        }
    ]


def test_decide_settles_a_failed_call_once_and_does_not_retry() -> None:
    client, meter = _client(error=RuntimeError("503 unavailable")), Meter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, inline_documents=True)

    with pytest.raises(RuntimeError):
        provider.decide(_question_request(provider.upload_document(PDF)))

    assert client.decisions.create.call_count == 1
    assert [s["status"] for s in meter.settled] == ["failure"]


def test_decide_settles_usage_unavailable_when_usage_missing() -> None:
    client = _client()
    client.decisions.create.return_value = SimpleNamespace(
        answers={"kind": SimpleNamespace(choice="a", confidence=0.97)},
        usage=None,
    )
    meter = Meter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, inline_documents=True)

    result = provider.decide(_question_request(provider.upload_document(PDF)))

    assert result.usage is None
    assert [s["status"] for s in meter.settled] == ["usage_unavailable"]
    assert meter.released == 0


@pytest.mark.parametrize(
    "usage_factory",
    [
        pytest.param(lambda usage_cls: None, id="absent"),
        pytest.param(lambda usage_cls: usage_cls(), id="empty-sdk-usage"),
        pytest.param(lambda usage_cls: usage_cls(total_tokens=500), id="total-only-missing-input"),
        pytest.param(
            lambda usage_cls: usage_cls(total_input_tokens=0, total_tokens=500),
            id="zero-input-positive-total",
        ),
        pytest.param(lambda usage_cls: usage_cls(total_input_tokens=0), id="zero-input"),
        pytest.param(lambda usage_cls: usage_cls(total_input_tokens=-10), id="negative-input"),
    ],
)
def test_decide_incomplete_or_empty_sdk_usage_retains_reservation(usage_factory) -> None:
    from google.genai._gaos.types.interactions.usage import Usage

    from policyextract.hooks import InMemoryBudgetMeter

    sdk_usage = usage_factory(Usage)
    client = _client()
    client.decisions.create.return_value = SimpleNamespace(
        answers={"kind": SimpleNamespace(choice="a", confidence=0.97)},
        usage=sdk_usage,
    )
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={DECISION_MODEL: {"input": 0.10 / 1_000_000, "output": 0.0}},
    )
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, inline_documents=True)

    result = provider.decide(_question_request(provider.upload_document(PDF)))

    assert result.usage is None
    assert meter.spent_usd == pytest.approx(0.10)


def test_decide_complete_sdk_usage_settles_exact_input_cost() -> None:
    from google.genai._gaos.types.interactions.usage import Usage

    from policyextract.hooks import InMemoryBudgetMeter

    client = _client()
    client.decisions.create.return_value = SimpleNamespace(
        answers={"kind": SimpleNamespace(choice="a", confidence=0.97)},
        usage=Usage(total_input_tokens=845, total_tokens=845),
    )
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={DECISION_MODEL: {"input": 0.10 / 1_000_000, "output": 0.0}},
    )
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, inline_documents=True)

    result = provider.decide(_question_request(provider.upload_document(PDF)))

    assert result.usage == TokenUsage(input_tokens=845, total_tokens=845)
    assert meter.spent_usd == pytest.approx(845 * 0.10 / 1_000_000)


def test_decide_gives_the_budget_back_when_nothing_was_sent() -> None:
    client, meter = _client(), Meter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)
    with pytest.raises(KeyError):
        provider.decide(_question_request(OpaqueDocumentReference("gone")))
    client.decisions.create.assert_not_called()
    assert (meter.released, meter.settled) == (1, [])


def test_decide_is_refused_without_budget() -> None:
    client = _client()
    provider = gemini.GeminiProvider(
        client=client, usage_meter=Meter(refuse=True), inline_documents=True
    )
    with pytest.raises(ProviderBudgetExceeded):
        provider.decide(_question_request(provider.upload_document(PDF)))
    client.decisions.create.assert_not_called()


def test_the_sdk_client_makes_one_attempt_on_v1beta(monkeypatch) -> None:
    """Unset, the SDK retries decisions.create up to five times and defaults to v1."""
    built = MagicMock()
    monkeypatch.setattr(gemini.genai, "Client", built)
    gemini.GeminiProvider("synthetic-key")
    options = built.call_args.kwargs["http_options"]
    assert options.retry_options.attempts == 1
    assert options.api_version == "v1beta"


def test_the_real_sdk_request_reaches_the_beta_endpoint_once(monkeypatch) -> None:
    """The fallback hides a rejected request, so check what the SDK really sends."""
    seen: list[tuple[str, dict]] = []
    replies = [
        (200, {"answers": {"kind": {"type": "choice", "choice": "a", "confidence": 0.9}}}),
        (503, {"error": {"code": 503, "message": "synthetic"}}),
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["content-length"]))
            seen.append((self.path, json.loads(body)))
            status, reply = replies[min(len(seen), len(replies)) - 1]
            payload = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    # Not HTTPServer: it looks up its host name, which can take half a minute.
    server = TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    try:
        provider = gemini.GeminiProvider("synthetic-key", inline_documents=True)
        document = provider.upload_document(PDF)
        assert provider.decide(_question_request(document, last_page=2)).answers == {
            "kind": ChoiceAnswer("a", 0.9)
        }
        with pytest.raises(Exception, match="503"):
            provider.decide(_question_request(document))
    finally:
        server.shutdown()
        server.server_close()

    assert [path for path, _ in seen] == ["/v1beta/decisions"] * 2
    sent = seen[0][1]
    assert sent["model"] == DECISION_MODEL
    assert base64.b64decode(sent["input"][0]["data"]) == PDF
    assert sent["input"][0]["processing"]["page_options"]["end_page"] == 2


# --- routing ----------------------------------------------------------------------------


def test_questions_offer_exactly_the_classifier_values() -> None:
    for key, question in CLASSIFICATION_QUESTIONS.items():
        assert set(question.options) == set(CLASSIFICATION_SCHEMA["properties"][key]["enum"])


class DecidingProvider(ReplayProvider):
    """A replay provider that also answers closed questions."""

    def __init__(self, responses, *, document=("quote", 0.99), policy=("commercial_auto", 0.99)):
        super().__init__(responses)
        self.answers = {
            "document_type": ChoiceAnswer(*document),
            "policy_type": ChoiceAnswer(*policy),
        }
        self.error: Exception | None = None
        self.decisions: list[DecisionRequest] = []

    def decide(self, request: DecisionRequest) -> DecisionResult:
        self.decisions.append(request)
        if self.error is not None:
            raise self.error
        return DecisionResult(
            answers=self.answers,
            usage=TokenUsage(input_tokens=100, total_tokens=100),
            model=request.model,
        )


_LLM_QUOTE = '{"document_type": "quote", "policy_type": "bop", "confidence": "high", "signals": []}'


def _run(provider, *, enabled=True, **config):
    pipeline = ExtractionPipeline(
        provider, config=ExtractorConfig(decision_routing=enabled, **config)
    )
    return pipeline.run(build_text_pdf(["Synthetic page without routing hints"]))


def test_a_certain_decision_replaces_the_routing_model() -> None:
    provider = DecidingProvider({})
    data, usage, error = _run(provider)
    assert error is None
    assert provider.requests == []
    assert data["classification"]["document_type"] == "quote"
    assert data["classification"]["policy_type"] == "commercial_auto"
    assert data["classification"]["signals"] == [DECISION_SIGNAL]
    assert usage["prompt_tokens"] == 100


@pytest.mark.parametrize(
    "answers",
    [
        {"document": ("quote", DECISION_MIN_CONFIDENCE - 0.01)},
        {"policy": ("commercial_auto", DECISION_MIN_CONFIDENCE - 0.01)},
        {"document": ("unknown", 0.99)},
        {"policy": ("unknown", 0.99)},
        {"document": (None, 0.99)},
        {"document": ("binder", 0.99)},
    ],
)
def test_an_uncertain_decision_asks_the_routing_model(answers) -> None:
    provider = DecidingProvider({"classification": [_LLM_QUOTE]}, **answers)
    data, usage, _ = _run(provider)
    assert [r.request_type for r in provider.requests] == ["classification"]
    assert data["classification"]["policy_type"] == "bop"
    # Both calls count toward the run.
    assert usage["prompt_tokens"] == 1100


def test_a_failed_decision_asks_the_routing_model() -> None:
    provider = DecidingProvider({"classification": [_LLM_QUOTE]})
    provider.error = RuntimeError("synthetic outage")
    data, _, error = _run(provider)
    assert error is None
    assert data["classification"]["policy_type"] == "bop"


def test_a_large_document_goes_straight_to_the_routing_model(monkeypatch) -> None:
    monkeypatch.setattr("policyextract.pipeline.runner.DECISION_MAX_DOCUMENT_BYTES", 10)
    provider = DecidingProvider({"classification": [_LLM_QUOTE]})
    data, _, _ = _run(provider)
    assert provider.decisions == []
    assert data["classification"]["policy_type"] == "bop"


class SoftLimit(Exception):
    pass


def test_the_soft_time_limit_is_never_swallowed() -> None:
    provider = DecidingProvider({"classification": [_LLM_QUOTE]})
    provider.error = SoftLimit()
    with pytest.raises(SoftLimit):
        _run(provider, reraise=(SoftLimit,))
    assert provider.requests == []


def test_a_budget_refusal_does_not_fall_through_to_a_second_call() -> None:
    provider = DecidingProvider({"classification": [_LLM_QUOTE]})
    provider.error = ProviderBudgetExceeded("synthetic refusal")
    data, _, error = _run(provider)
    assert data is None and error
    assert provider.requests == []


def test_routing_is_unchanged_when_disabled_or_unsupported() -> None:
    disabled = DecidingProvider({"classification": [_LLM_QUOTE]})
    _run(disabled, enabled=False)
    assert disabled.decisions == []

    unsupported = ReplayProvider({"classification": [_LLM_QUOTE]})
    data, _, error = _run(unsupported)
    assert error is None and data["classification"]["policy_type"] == "bop"
    assert classify_by_decision(unsupported, uploaded_file=None) is None


def test_the_extractor_counts_a_decision_as_a_provider_call() -> None:
    from policyextract import Extractor

    result = Extractor(DecidingProvider({}), config=ExtractorConfig(decision_routing=True)).extract(
        build_text_pdf(["Synthetic page without routing hints"])
    )
    assert result.usage.provider_calls == 1
    assert result.routing.product_source == "classifier"


def test_the_extractor_reports_a_refused_decision_as_a_budget_error() -> None:
    from policyextract import Extractor

    provider = DecidingProvider({})
    provider.error = ProviderBudgetExceeded("synthetic refusal")
    with pytest.raises(ProviderBudgetExceeded):
        Extractor(provider, config=ExtractorConfig(decision_routing=True)).extract(
            build_text_pdf(["Synthetic page without routing hints"])
        )


def test_the_run_records_that_a_decision_routed_it() -> None:
    from policyextract.hooks import NullObserver

    class Steps(NullObserver):
        def __init__(self) -> None:
            self.sources: list[str] = []

        def run_reference(self, run) -> int:
            return 1

        def step(self, run, name, status, *, metadata=None, duration_ms=None) -> None:
            if name == "routing":
                self.sources.append(metadata["routing_source"])

    observer = Steps()
    ExtractionPipeline(
        DecidingProvider({}),
        observer=observer,
        config=ExtractorConfig(decision_routing=True),
    ).run(build_text_pdf(["Synthetic page without routing hints"]))
    assert observer.sources == ["decision"]
