"""The library Gemini provider with a fake SDK client (Milestone 3c).

No test here reaches the network: every provider gets an injected fake client, and
the tests that build the SDK client patch ``genai.Client`` first. ``time`` is
replaced on the provider module only, so backoff sleeps are recorded, not slept,
without touching the process-wide ``time.sleep``. All data is synthetic.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time as real_time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("google.genai", reason="google-genai (the 'gemini' extra) is not installed")

from policyextract._redaction import error_summary
from policyextract.errors import (
    ExtractionError,
    ProviderBudgetExceeded,
    ProviderError,
)
from policyextract.hooks import InMemoryBudgetMeter
from policyextract.providers import gemini
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    TokenUsage,
)

_MODEL = "synthetic-model"
_USAGE = SimpleNamespace(
    prompt_token_count=11,
    cached_content_token_count=7,
    candidates_token_count=5,
    total_token_count=16,
)


class Retryable(Exception):
    """A synthetic error the provider's markers treat as retryable."""

    def __init__(self) -> None:
        super().__init__("503 temporarily unavailable")


class Permanent(Exception):
    """A synthetic error the provider does not retry."""

    def __init__(self) -> None:
        super().__init__("invalid argument")


def _response(*, usage=_USAGE, text='{"ok": true}'):
    return SimpleNamespace(text=text, usage_metadata=usage, response_id="resp-1")


class FakeClient:
    def __init__(self, response=None) -> None:
        self.uploaded = SimpleNamespace(name="files/synthetic-upload")
        self.files = MagicMock()
        self.files.upload.return_value = self.uploaded
        self.models = MagicMock()
        self.models.generate_content.return_value = response or _response()


class RecordingMeter:
    """A UsageMeter that admits every call and records what the provider asked."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: list[tuple[str, object, dict]] = []
        self.issued = 0

    def _record(self, name: str, reservation: object, kwargs: dict) -> None:
        with self._lock:
            self.calls.append((name, reservation, kwargs))

    def reserve(self, *, model, request_type, correlation_id):
        with self._lock:
            self.issued += 1
            reservation = f"reservation-{self.issued}"
        self._record(
            "reserve",
            reservation,
            {"model": model, "request_type": request_type, "correlation_id": correlation_id},
        )
        return reservation

    def settle(self, reservation, **kwargs) -> None:
        self._record("settle", reservation, kwargs)

    def release(self, reservation) -> None:
        self._record("release", reservation, {})

    def refused(self, **kwargs) -> None:
        self._record("refused", None, kwargs)

    def pricing(self, model):
        raise AssertionError("the provider must never ask the meter for pricing")

    def names(self) -> list[str]:
        return [name for name, _, _ in self.calls]


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Record backoff sleeps on the provider module only."""
    recorded: list[float] = []
    real_time = gemini.time
    monkeypatch.setattr(
        gemini,
        "time",
        SimpleNamespace(sleep=recorded.append, perf_counter=real_time.perf_counter),
    )
    return recorded


def _request(**kwargs) -> StructuredGenerationRequest:
    return StructuredGenerationRequest(
        model=kwargs.pop("model", _MODEL),
        prompt=kwargs.pop("prompt", "extract this"),
        response_schema=kwargs.pop("response_schema", {"type": "OBJECT"}),
        **kwargs,
    )


# --- shared provider across threads -----------------------------------------------------

_THREADS = 8
_CALLS_PER_THREAD = 20
_SHARED_CORRELATION = "corr-shared"


def _failures_for(thread_index: int) -> int:
    """Retryable failures before each of this thread's calls succeeds (0, 1 or 2)."""
    return thread_index % 3


def _correlation_for(thread_index: int) -> str:
    # The first half of the threads share one correlation id; the rest have their own.
    if thread_index < _THREADS // 2:
        return _SHARED_CORRELATION
    return f"corr-thread-{thread_index}"


class PerThreadFlakyModels:
    """Fails each call ``_failures_for(thread)`` times with a retryable error, then succeeds.

    The thread index travels in the prompt, and the remaining failures of the call in
    progress are thread-local, so every thread sees the same deterministic sequence
    whatever the interleaving.
    """

    def __init__(self) -> None:
        self._state = threading.local()
        self._lock = threading.Lock()
        self.attempts = 0

    def generate_content(self, *, model, contents, config):
        with self._lock:
            self.attempts += 1
        thread_index = int(contents[-1].removeprefix("thread-"))
        remaining = getattr(self._state, "remaining", None)
        if remaining is None:
            remaining = _failures_for(thread_index)
        if remaining > 0:
            self._state.remaining = remaining - 1
            raise Retryable()
        self._state.remaining = None
        return _response()


def test_eight_threads_sharing_one_provider_count_retries_exactly(sleeps) -> None:
    client = SimpleNamespace(files=MagicMock(), models=PerThreadFlakyModels())
    meter = RecordingMeter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)
    start = threading.Barrier(_THREADS)
    finished = threading.Barrier(_THREADS)
    last_retries: dict[int, int] = {}
    errors: list[BaseException] = []

    def worker(thread_index: int) -> None:
        try:
            start.wait(timeout=30)
            for _ in range(_CALLS_PER_THREAD):
                provider.generate_structured(
                    _request(
                        prompt=f"thread-{thread_index}",
                        correlation_id=_correlation_for(thread_index),
                    )
                )
            # Every thread has made all its calls before any reads its last count, so
            # a provider-wide "most recent call" value would be the same for all.
            finished.wait(timeout=30)
            last_retries[thread_index] = provider.last_call_retries()
        except BaseException as exc:  # surfaced by the assertion below
            errors.append(exc)
            start.abort()
            finished.abort()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(_THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not any(thread.is_alive() for thread in threads)
    assert not errors, errors
    expected: dict[str, int] = {}
    for index in range(_THREADS):
        correlation = _correlation_for(index)
        expected[correlation] = expected.get(correlation, 0) + (
            _CALLS_PER_THREAD * _failures_for(index)
        )
    assert {correlation: provider.retries_for(correlation) for correlation in expected} == (
        expected
    )
    assert expected[_SHARED_CORRELATION] == 60
    assert sum(expected.values()) == 140
    assert provider.retries_for("corr-never-used") == 0
    assert last_retries == {index: _failures_for(index) for index in range(_THREADS)}
    assert provider.last_call_retries() == 0  # this thread made no call
    total_calls = _THREADS * _CALLS_PER_THREAD
    assert client.models.attempts == total_calls + 140
    assert len(sleeps) == 140
    # Exponential backoff with bounded positive jitter: attempt 0 in [1.0, 1.5], attempt 1 in [1.5, 2.25].
    assert all(1.0 <= delay <= 2.25 for delay in sleeps)
    assert any(1.0 <= delay <= 1.5 for delay in sleeps)
    assert any(1.5 <= delay <= 2.25 for delay in sleeps)
    assert meter.names().count("reserve") == total_calls
    settled = [kwargs for name, _, kwargs in meter.calls if name == "settle"]
    assert len(settled) == total_calls
    assert {kwargs["status"] for kwargs in settled} == {"success"}


class _YieldingCounts(dict):
    """Yields the thread between reading and writing a count, widening any race."""

    def get(self, key, default=None):
        value = super().get(key, default)
        real_time.sleep(0.001)
        return value


def test_retry_totals_lose_no_update_when_threads_interleave(sleeps) -> None:
    client = SimpleNamespace(files=MagicMock(), models=PerThreadFlakyModels())
    provider = gemini.GeminiProvider(client=client)
    provider._retries_by_correlation = _YieldingCounts()
    start = threading.Barrier(_THREADS)
    errors: list[BaseException] = []
    calls_per_thread = 5

    def worker() -> None:
        try:
            start.wait(timeout=30)
            for _ in range(calls_per_thread):
                # thread-1 fails once per call, so every call adds one retry.
                provider.generate_structured(
                    _request(prompt="thread-1", correlation_id=_SHARED_CORRELATION)
                )
        except BaseException as exc:  # surfaced by the assertion below
            errors.append(exc)
            start.abort()

    threads = [threading.Thread(target=worker) for _ in range(_THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not any(thread.is_alive() for thread in threads)
    assert not errors, errors
    assert provider.retries_for(_SHARED_CORRELATION) == _THREADS * calls_per_thread


def test_last_call_retries_is_the_calling_threads_most_recent_call(sleeps) -> None:
    client = FakeClient()
    client.models.generate_content.side_effect = [Retryable(), _response()]
    provider = gemini.GeminiProvider(client=client)
    assert provider.last_call_retries() == 0

    provider.generate_structured(_request(correlation_id="corr-a"))

    assert provider.last_call_retries() == 1
    seen_elsewhere: list[int] = []
    other = threading.Thread(target=lambda: seen_elsewhere.append(provider.last_call_retries()))
    other.start()
    other.join(timeout=10)
    assert seen_elsewhere == [0]

    client.models.generate_content.side_effect = None
    provider.generate_structured(_request(correlation_id="corr-a"))
    assert provider.last_call_retries() == 0
    assert provider.retries_for("corr-a") == 1


_FRESH_PROCESS_SHARING_SCRIPT = textwrap.dedent(
    """
    import sys
    import threading
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    # A tiny switch interval makes the threads interleave inside the SDK's first
    # schema builds, where the race lives.
    sys.setswitchinterval(1e-6)

    from google.genai import types

    from policyextract.providers import gemini
    from policyextract.providers.base import StructuredGenerationRequest

    sdk_types = (types.HttpOptions, types.ThinkingConfig, types.GenerateContentConfig)
    print("fresh", [t.__pydantic_complete__ for t in sdk_types])
    class Models:
        def __init__(self):
            self.lock = threading.Lock()
            self.calls = 0

        def generate_content(self, *, model, contents, config):
            with self.lock:
                self.calls += 1
            return SimpleNamespace(text="{}", usage_metadata=None, response_id="resp-1")

    client = SimpleNamespace(files=MagicMock(), models=Models())
    provider = gemini.GeminiProvider(client=client)
    print("built", [t.__pydantic_complete__ for t in sdk_types])

    threads_count = 8
    start = threading.Barrier(threads_count)
    errors = []

    def worker():
        start.wait(timeout=30)
        for _ in range(3):
            try:
                provider.generate_structured(
                    StructuredGenerationRequest(
                        model="synthetic-model",
                        prompt="extract this",
                        response_schema={"type": "OBJECT"},
                    )
                )
            except Exception as exc:
                errors.append(type(exc).__name__ + ": " + str(exc)[:200])

    threads = [threading.Thread(target=worker) for _ in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    print("alive", sum(thread.is_alive() for thread in threads))
    print("calls", client.models.calls)
    print("errors", errors)
    """
)


def test_threads_share_a_new_provider_from_its_first_call_in_a_fresh_process() -> None:
    # google-genai builds each request type's schema on first use, and threads that
    # build one at the same time fail with AttributeError. The provider builds them
    # before its first request, so a fresh process with eight threads on one new
    # provider gets no error. Each run is a new interpreter, so the types start unbuilt.
    repo_root = Path(__file__).resolve().parents[2]
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["PYTHONPATH"] = str(repo_root)
    for _ in range(3):
        result = subprocess.run(
            [sys.executable, "-c", _FRESH_PROCESS_SHARING_SCRIPT],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        output = result.stdout + result.stderr
        assert result.returncode == 0, output
        lines = dict(line.split(" ", 1) for line in result.stdout.splitlines())
        assert lines["built"] == "[True, True, True]", output
        assert lines["alive"] == "0", output
        assert lines["calls"] == "24", output
        assert lines["errors"] == "[]", output


# --- budget refusal -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("daily_budget_usd", "message"),
    [
        (None, "STOPS: API Daily Quota Exceeded. Processing halted to prevent billing."),
        (2.5, "STOPS: API Daily Quota Exceeded ($2.5). Processing halted to prevent billing."),
    ],
)
def test_budget_refusal_sends_nothing_and_raises_provider_budget_exceeded(
    daily_budget_usd, message, sleeps
) -> None:
    client = FakeClient()
    meter = InMemoryBudgetMeter(0, 0.01)
    provider = gemini.GeminiProvider(
        client=client, usage_meter=meter, daily_budget_usd=daily_budget_usd
    )

    with pytest.raises(ProviderBudgetExceeded) as raised:
        provider.generate_structured(_request(correlation_id="corr-refused"))

    error = raised.value
    assert type(error).__name__ == "GeminiTransportError"
    assert type(error) is gemini.GeminiTransportError
    assert isinstance(error, ProviderError)
    assert isinstance(error, ExtractionError)
    assert str(error) == message
    client.files.upload.assert_not_called()
    client.models.generate_content.assert_not_called()
    assert sleeps == []
    assert provider.retries_for("corr-refused") == 0
    assert provider.last_call_retries() == 0
    assert meter.spent_usd == 0.0


def test_budget_refusal_is_reported_to_the_meter_once() -> None:
    client = FakeClient()

    class RefusingMeter(RecordingMeter):
        def reserve(self, **kwargs):
            self._record("reserve", None, kwargs)

    meter = RefusingMeter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, daily_budget_usd=1.25)

    with pytest.raises(gemini.GeminiTransportError):
        provider.generate_structured(
            _request(request_type="classification", correlation_id="corr-refused")
        )

    assert meter.names() == ["reserve", "refused"]
    assert meter.calls[1][2] == {
        "model": _MODEL,
        "request_type": "classification",
        "correlation_id": "corr-refused",
        "message": (
            "STOPS: API Daily Quota Exceeded ($1.25). Processing halted to prevent billing."
        ),
    }
    client.models.generate_content.assert_not_called()


def test_budget_refusal_works_with_a_meter_that_has_no_refused_method(sleeps) -> None:
    # A host meter written to the four-method protocol of Milestones 3a and 3b.
    class FourMethodMeter:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def reserve(self, *, model, request_type, correlation_id) -> object | None:
            self.calls.append("reserve")  # no reservation: the budget is spent
            return None

        def settle(self, reservation, **kwargs) -> None:
            self.calls.append("settle")

        def release(self, reservation) -> None:
            self.calls.append("release")

        def pricing(self, model):
            raise AssertionError("the provider must never ask the meter for pricing")

    client = FakeClient()
    meter = FourMethodMeter()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter, daily_budget_usd=1.25)

    with pytest.raises(ProviderBudgetExceeded) as raised:
        provider.generate_structured(_request(correlation_id="corr-refused"))

    assert type(raised.value) is gemini.GeminiTransportError
    assert str(raised.value) == (
        "STOPS: API Daily Quota Exceeded ($1.25). Processing halted to prevent billing."
    )
    assert meter.calls == ["reserve"]
    client.models.generate_content.assert_not_called()
    assert sleeps == []


# --- client construction and request configuration ----------------------------------------


def test_request_timeout_reaches_the_sdk_client_http_options(monkeypatch) -> None:
    created: list[dict] = []

    def fake_client(**kwargs):
        created.append(kwargs)
        return FakeClient()

    monkeypatch.setattr(gemini.genai, "Client", fake_client)
    # The library never reads the environment, so the application's variable is ignored.
    monkeypatch.setenv("GEMINI_REQUEST_TIMEOUT_SECONDS", "45")

    gemini.GeminiProvider("synthetic-key", request_timeout_seconds=7)
    gemini.GeminiProvider("synthetic-key", request_timeout_seconds=0.5)
    gemini.GeminiProvider("synthetic-key")

    assert [kwargs["api_key"] for kwargs in created] == ["synthetic-key"] * 3
    assert [kwargs["http_options"].timeout for kwargs in created] == [7_000, 500, 120_000]


@pytest.mark.parametrize("seconds", [0, 0.0, 0.0004, -5, float("nan"), float("inf")])
@pytest.mark.parametrize("injected", [False, True], ids=["sdk-client", "injected-client"])
def test_a_request_timeout_without_a_deadline_is_refused(monkeypatch, seconds, injected) -> None:
    # google-genai treats a timeout of 0 ms as "no timeout", so 0 or anything that
    # rounds to 0 ms would send calls with no deadline at all.
    def fail(**kwargs):
        raise AssertionError("no SDK client may be built for a refused timeout")

    monkeypatch.setattr(gemini.genai, "Client", fail)
    client = FakeClient() if injected else None

    with pytest.raises(ValueError, match="request_timeout_seconds must be finite and at least"):
        gemini.GeminiProvider("synthetic-key", request_timeout_seconds=seconds, client=client)


def test_a_one_millisecond_request_timeout_is_kept(monkeypatch) -> None:
    created: list[dict] = []

    def fake_client(**kwargs):
        created.append(kwargs)
        return FakeClient()

    monkeypatch.setattr(gemini.genai, "Client", fake_client)

    gemini.GeminiProvider("synthetic-key", request_timeout_seconds=0.001)

    assert [kwargs["http_options"].timeout for kwargs in created] == [1]


def test_an_injected_client_is_used_as_is_and_no_client_needs_a_key(monkeypatch) -> None:
    def fail(**kwargs):
        raise AssertionError("an injected client must not be replaced")

    monkeypatch.setattr(gemini.genai, "Client", fail)
    injected = FakeClient()

    assert gemini.GeminiProvider(client=injected)._client is injected
    with pytest.raises(TypeError, match="api_key is required when client is not injected"):
        gemini.GeminiProvider()


def test_request_config_carries_output_cap_and_system_instruction_without_temperature() -> None:
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client, max_output_tokens=1234)
    document = provider.upload_document(b"%PDF-1.4 synthetic")

    result = provider.generate_structured(
        _request(
            document=document,
            prompt="classify",
            thinking_level="low",
            response_schema={"type": "OBJECT", "required": ("policy_type",)},
        )
    )

    kwargs = client.models.generate_content.call_args.kwargs
    config = kwargs["config"]
    assert kwargs["model"] == _MODEL
    assert kwargs["contents"] == [client.uploaded, "classify"]
    assert config.max_output_tokens == 1234
    assert config.temperature is None
    assert config.system_instruction == gemini.SYSTEM_INSTRUCTION
    assert config.response_mime_type == "application/json"
    assert config.thinking_config.thinking_level.value.lower() == "low"
    assert result.text == '{"ok": true}'
    assert result.provider_request_id == "resp-1"
    assert result.usage == TokenUsage(
        input_tokens=11, cached_input_tokens=7, output_tokens=5, total_tokens=16, thoughts_tokens=0
    )


def test_default_output_cap_is_the_library_default() -> None:
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client)

    provider.generate_structured(_request())

    assert client.models.generate_content.call_args.kwargs["config"].max_output_tokens == 32768


# --- document upload and cleanup ------------------------------------------------------------


def test_upload_streams_bytes_in_memory_with_pdf_mime_type() -> None:
    import io

    client = FakeClient()
    seen: list[tuple[object, bytes, object]] = []

    def upload(*, file, config=None):
        seen.append((file, file.read(), config))
        return client.uploaded

    client.files.upload.side_effect = upload
    provider = gemini.GeminiProvider(client=client)

    document = provider.upload_document(b"%PDF-1.4 synthetic")

    assert isinstance(document, OpaqueDocumentReference)
    assert document.token.startswith("document_")
    [(stream, content, config)] = seen
    assert isinstance(stream, io.BytesIO)
    assert content == b"%PDF-1.4 synthetic"
    assert config.mime_type == "application/pdf"
    assert provider.provider_file_name(document) == "files/synthetic-upload"


def test_upload_retries_transient_errors_with_fresh_stream_and_fails_on_permanent(sleeps) -> None:
    client = FakeClient()
    seen_bytes: list[bytes] = []

    def flaky_upload(*, file, config=None):
        seen_bytes.append(file.read())
        if len(seen_bytes) < 3:
            raise Retryable()
        return client.uploaded

    client.files.upload.side_effect = flaky_upload
    provider = gemini.GeminiProvider(client=client)

    document = provider.upload_document(b"%PDF-1.4 synthetic")
    assert seen_bytes == [b"%PDF-1.4 synthetic"] * 3
    assert len(sleeps) == 2
    assert 1.0 <= sleeps[0] <= 1.5
    assert 1.5 <= sleeps[1] <= 2.25
    assert provider.provider_file_name(document) == "files/synthetic-upload"

    # Permanent error is not retried and stores no reference.
    client2 = FakeClient()
    client2.files.upload.side_effect = Permanent()
    provider2 = gemini.GeminiProvider(client=client2)
    with pytest.raises(Permanent):
        provider2.upload_document(b"%PDF-1.4 synthetic")
    assert client2.files.upload.call_count == 1
    assert provider2._documents == {}


def test_delete_retries_retryable_errors_then_drops_the_reference(sleeps) -> None:
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client)
    document = provider.upload_document(b"%PDF-1.4 synthetic")
    client.files.delete.side_effect = [Retryable(), Retryable(), None]

    provider.delete_document(document)

    assert client.files.delete.call_count == 3
    assert all(
        call.kwargs == {"name": "files/synthetic-upload"}
        for call in client.files.delete.call_args_list
    )
    assert sleeps == [0.5, 1.0]
    assert provider.provider_file_name(document) is None
    # A second delete of the dropped reference is a no-op.
    provider.delete_document(document)
    assert client.files.delete.call_count == 3


def test_delete_keeps_the_reference_when_retries_run_out(sleeps) -> None:
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client)
    document = provider.upload_document(b"%PDF-1.4 synthetic")
    client.files.delete.side_effect = Retryable()

    with pytest.raises(Retryable):
        provider.delete_document(document)

    assert client.files.delete.call_count == 3
    assert sleeps == [0.5, 1.0]
    assert provider.provider_file_name(document) == "files/synthetic-upload"


def test_delete_does_not_retry_a_permanent_error(sleeps) -> None:
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client)
    document = provider.upload_document(b"%PDF-1.4 synthetic")
    client.files.delete.side_effect = Permanent()

    with pytest.raises(Permanent):
        provider.delete_document(document)

    assert client.files.delete.call_count == 1
    assert sleeps == []
    assert provider.provider_file_name(document) == "files/synthetic-upload"


# --- settle and release on the meter ------------------------------------------------------


def test_success_with_usage_settles_the_reservation() -> None:
    meter = RecordingMeter()
    provider = gemini.GeminiProvider(client=FakeClient(), usage_meter=meter)

    provider.generate_structured(_request(request_type="extraction", correlation_id="corr-ok"))

    assert meter.names() == ["reserve", "settle"]
    assert meter.calls[0][2] == {
        "model": _MODEL,
        "request_type": "extraction",
        "correlation_id": "corr-ok",
    }
    _, reservation, kwargs = meter.calls[1]
    assert reservation == "reservation-1"
    latency_ms = kwargs.pop("latency_ms")
    assert isinstance(latency_ms, int) and latency_ms >= 0
    assert kwargs == {
        "model": _MODEL,
        "usage": TokenUsage(
            input_tokens=11, cached_input_tokens=7, output_tokens=5, total_tokens=16
        ),
        "request_type": "extraction",
        "correlation_id": "corr-ok",
        "status": "success",
    }


def test_success_without_usage_settles_as_usage_unavailable() -> None:
    meter = RecordingMeter()
    client = FakeClient(response=_response(usage=None))
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)

    result = provider.generate_structured(_request(correlation_id="corr-free"))

    assert result.usage is None
    assert meter.names() == ["reserve", "settle"]
    _, reservation, kwargs = meter.calls[1]
    assert reservation == "reservation-1"
    assert kwargs["status"] == "usage_unavailable"
    assert kwargs["usage"] is None
    assert kwargs["correlation_id"] == "corr-free"


def test_failure_settles_with_the_error_summary_and_reraises_the_same_error(sleeps) -> None:
    meter = RecordingMeter()
    client = FakeClient()
    failure = Permanent()
    client.models.generate_content.side_effect = failure
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)

    with pytest.raises(Permanent) as raised:
        provider.generate_structured(_request(correlation_id="corr-bad"))

    assert raised.value is failure
    assert sleeps == []
    assert meter.names() == ["reserve", "settle"]
    _, reservation, kwargs = meter.calls[1]
    assert reservation == "reservation-1"
    assert kwargs["status"] == "failure"
    assert kwargs["usage"] is None
    assert kwargs["error_message"] == error_summary(failure)
    assert provider.retries_for("corr-bad") == 0


def test_exhausted_retries_settle_once_as_a_failure(sleeps) -> None:
    meter = RecordingMeter()
    client = FakeClient()
    client.models.generate_content.side_effect = Retryable()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)

    with pytest.raises(Retryable):
        provider.generate_structured(_request(correlation_id="corr-flaky"))

    assert client.models.generate_content.call_count == 3
    assert len(sleeps) == 2
    assert 1.0 <= sleeps[0] <= 1.5
    assert 1.5 <= sleeps[1] <= 2.25
    assert meter.names() == ["reserve", "settle"]
    assert meter.calls[1][2]["status"] == "failure"
    assert provider.retries_for("corr-flaky") == 2
    assert provider.last_call_retries() == 2


def test_failure_before_the_provider_call_releases_the_reservation() -> None:
    meter = RecordingMeter()
    client = FakeClient()
    provider = gemini.GeminiProvider(client=client, usage_meter=meter)
    unknown = OpaqueDocumentReference("document_never_uploaded")

    with pytest.raises(KeyError):
        provider.generate_structured(_request(document=unknown))

    client.models.generate_content.assert_not_called()
    assert meter.names() == ["reserve", "release"]
    assert meter.calls[1][1] == "reservation-1"


# --- thoughts tokens, finish_reason, model_version, and hardened retry rules ---------------


def test_extracts_thoughts_tokens_finish_reason_block_reason_and_model_version() -> None:
    from google.genai import types

    usage = SimpleNamespace(
        prompt_token_count=100,
        cached_content_token_count=20,
        candidates_token_count=30,
        thoughts_token_count=45,
        total_token_count=175,
    )
    response = SimpleNamespace(
        text='{"partial":',
        usage_metadata=usage,
        response_id="resp-meta",
        model_version="gemini-3.1-flash-lite-001",
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
        prompt_feedback=SimpleNamespace(
            block_reason=types.BlockedReason.BLOCKED_REASON_UNSPECIFIED
        ),
    )
    meter = RecordingMeter()
    provider = gemini.GeminiProvider(client=FakeClient(response=response), usage_meter=meter)

    result = provider.generate_structured(_request(correlation_id="corr-meta"))

    assert result.usage == TokenUsage(
        input_tokens=100,
        cached_input_tokens=20,
        output_tokens=30,
        total_tokens=175,
        thoughts_tokens=45,
    )
    assert result.finish_reason == "MAX_TOKENS"
    assert result.block_reason is None
    assert result.model_version == "gemini-3.1-flash-lite-001"
    assert meter.calls[1][2]["usage"].thoughts_tokens == 45


def test_extracts_prompt_feedback_block_reason_when_candidates_empty() -> None:
    from google.genai import types

    response = SimpleNamespace(
        text=None,
        usage_metadata=_USAGE,
        response_id="resp-blocked",
        model_version="gemini-3.5-flash-lite-001",
        candidates=[],
        prompt_feedback=SimpleNamespace(block_reason=types.BlockedReason.SAFETY),
    )
    provider = gemini.GeminiProvider(client=FakeClient(response=response))

    result = provider.generate_structured(_request())

    assert result.text == ""
    assert result.finish_reason is None
    assert result.block_reason == "SAFETY"
    assert result.model_version == "gemini-3.5-flash-lite-001"


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503, 504])
def test_api_error_retryable_status_codes_are_retried(code: int) -> None:
    from google.genai import errors as genai_errors

    provider = gemini.GeminiProvider(client=FakeClient())
    exc = genai_errors.APIError(code, {"error": {"message": "synthetic"}})
    assert provider._is_retryable_error(exc) is True


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_api_error_client_status_codes_are_not_retried(code: int) -> None:
    from google.genai import errors as genai_errors

    provider = gemini.GeminiProvider(client=FakeClient())
    # Even if message mentions a retryable token, 4xx APIError (other than 408/429) is permanent.
    exc = genai_errors.APIError(code, {"error": {"message": "bad request mentioning 500 timeout"}})
    assert provider._is_retryable_error(exc) is False


def test_httpx2_and_httpx_transport_errors_are_retryable() -> None:
    import httpx2

    provider = gemini.GeminiProvider(client=FakeClient())
    samples: list[Exception] = [
        httpx2.ConnectError("connection reset"),
        httpx2.ReadTimeout("read deadline"),
        httpx2.RemoteProtocolError("server closed"),
    ]
    try:
        import httpx
    except ModuleNotFoundError:
        # Isolated wheel venv installs google-genai (httpx2) without httpx; exercise the
        # httpx MRO branch with a synthetic TransportError class from module "httpx".
        httpx_transport = type("TransportError", (Exception,), {"__module__": "httpx"})
        samples.append(httpx_transport("connection reset"))
    else:
        samples.extend(
            (
                httpx.ConnectError("connection reset"),
                httpx.ReadTimeout("read deadline"),
            )
        )
    for exc in samples:
        assert provider._is_retryable_error(exc) is True, type(exc)


# --- H3: incomplete/empty/inconsistent SDK usage_metadata retains reserved spend ----------


@pytest.mark.parametrize(
    "metadata_factory",
    [
        pytest.param(lambda types: None, id="absent"),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(),
            id="empty-sdk-model",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(total_token_count=130),
            id="total-only",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(prompt_token_count=100),
            id="prompt-only-missing-output",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(candidates_token_count=10),
            id="candidates-only-missing-prompt",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(thoughts_token_count=20),
            id="thoughts-only-missing-prompt",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=0,
                candidates_token_count=0,
                total_token_count=130,
            ),
            id="zero-components-positive-total",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=0,
                candidates_token_count=0,
                total_token_count=0,
            ),
            id="all-zero-counts",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=-5,
                candidates_token_count=10,
                total_token_count=5,
            ),
            id="negative-prompt",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=-1,
                total_token_count=99,
            ),
            id="negative-candidates",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=10,
                thoughts_token_count=-2,
                total_token_count=108,
            ),
            id="negative-thoughts",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=10,
                total_token_count=130,
            ),
            id="unexplained-total-missing-thoughts",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                thoughts_token_count=20,
                total_token_count=130,
            ),
            id="unexplained-total-missing-candidates",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                cached_content_token_count=101,
                candidates_token_count=10,
                thoughts_token_count=20,
                total_token_count=130,
            ),
            id="cached-exceeds-prompt",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=10,
                tool_use_prompt_token_count=5,
                total_token_count=115,
            ),
            id="tool-use-prompt-unbilled",
        ),
        pytest.param(
            lambda types: types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=10,
                thoughts_token_count=20,
                total_token_count=120,
            ),
            id="total-below-component-sum",
        ),
    ],
)
def test_incomplete_or_empty_sdk_usage_metadata_retains_reservation(metadata_factory) -> None:
    from google.genai import types

    metadata = metadata_factory(types)
    response = SimpleNamespace(text='{"ok": true}', usage_metadata=metadata, response_id="resp-h3")
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={"gemini-3.1-flash-lite": {"input": 0.25 / 1_000_000, "output": 1.50 / 1_000_000}},
    )
    recording = RecordingMeter()

    provider_budget = gemini.GeminiProvider(client=FakeClient(response=response), usage_meter=meter)
    result_budget = provider_budget.generate_structured(_request(model="gemini-3.1-flash-lite"))
    assert result_budget.usage is None
    assert meter.spent_usd == pytest.approx(0.10)

    provider_rec = gemini.GeminiProvider(
        client=FakeClient(response=response), usage_meter=recording
    )
    result_rec = provider_rec.generate_structured(_request(model="gemini-3.1-flash-lite"))
    assert result_rec.usage is None
    assert recording.calls[1][2]["status"] == "usage_unavailable"
    assert recording.calls[1][2]["usage"] is None


def test_complete_sdk_usage_metadata_with_thoughts_settles_exact_cost() -> None:
    from google.genai import types

    metadata = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100,
        candidates_token_count=10,
        thoughts_token_count=20,
        total_token_count=130,
    )
    response = SimpleNamespace(
        text='{"ok": true}', usage_metadata=metadata, response_id="resp-h3-ok"
    )
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={"gemini-3.1-flash-lite": {"input": 0.25 / 1_000_000, "output": 1.50 / 1_000_000}},
    )
    provider = gemini.GeminiProvider(client=FakeClient(response=response), usage_meter=meter)

    result = provider.generate_structured(_request(model="gemini-3.1-flash-lite"))

    assert result.usage == TokenUsage(
        input_tokens=100,
        cached_input_tokens=0,
        output_tokens=10,
        total_tokens=130,
        thoughts_tokens=20,
    )
    assert meter.spent_usd == pytest.approx(0.000070)


def test_complete_sdk_usage_metadata_with_cached_and_thoughts_reconciles_correctly() -> None:
    from google.genai import types

    metadata = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=1000,
        cached_content_token_count=400,
        candidates_token_count=100,
        thoughts_token_count=50,
        total_token_count=1150,
    )
    response = SimpleNamespace(
        text='{"ok": true}', usage_metadata=metadata, response_id="resp-h3-cached-ok"
    )
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={
            "gemini-3.1-flash-lite": {
                "input": 0.25 / 1_000_000,
                "cached_input": 0.025 / 1_000_000,
                "output": 1.50 / 1_000_000,
            }
        },
    )
    provider = gemini.GeminiProvider(client=FakeClient(response=response), usage_meter=meter)

    result = provider.generate_structured(_request(model="gemini-3.1-flash-lite"))

    assert result.usage == TokenUsage(
        input_tokens=1000,
        cached_input_tokens=400,
        output_tokens=100,
        total_tokens=1150,
        thoughts_tokens=50,
    )
    expected_cost = 600 * (0.25 / 1_000_000) + 400 * (0.025 / 1_000_000) + 150 * (1.50 / 1_000_000)
    assert meter.spent_usd == pytest.approx(expected_cost)


def test_thoughts_only_sdk_usage_metadata_is_accepted() -> None:
    from google.genai import types

    metadata = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=100,
        thoughts_token_count=20,
        total_token_count=120,
    )
    response = SimpleNamespace(
        text="", usage_metadata=metadata, response_id="resp-h3-thoughts-only"
    )
    meter = InMemoryBudgetMeter(
        daily_limit_usd=1.0,
        cost_per_call_usd=0.10,
        pricing={"gemini-3.1-flash-lite": {"input": 0.25 / 1_000_000, "output": 1.50 / 1_000_000}},
    )
    provider = gemini.GeminiProvider(client=FakeClient(response=response), usage_meter=meter)

    result = provider.generate_structured(_request(model="gemini-3.1-flash-lite"))

    assert result.usage == TokenUsage(
        input_tokens=100,
        cached_input_tokens=0,
        output_tokens=0,
        total_tokens=120,
        thoughts_tokens=20,
    )
    assert meter.spent_usd == pytest.approx(0.000055)
