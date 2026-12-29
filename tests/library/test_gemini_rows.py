"""Row and log oracle for the Gemini adapter the application composes.

``tests/library/test_pipeline_rows.py`` freezes the rows a whole extraction run
writes, but it runs on ``ReplayProvider``, so nothing there covers what the Gemini
adapter itself writes. This file does. Each scenario builds ``GeminiTransport``
the way ``modules/extraction/entry.py`` does (``api_key``, ``UsageService`` on the
caller's session and a ``session_factory`` that opens a fresh session on the same
engine) against a fresh SQLite file and a fake SDK client, makes one or two calls,
and compares what it observed with the frozen JSON in
``fixtures/gemini_rows/<scenario>.json``:

- the ``api_usage`` and ``app_events`` rows;
- the ordered ``llm_*`` JSON log payloads and their levels;
- how many accounting sessions the adapter opened, and whether any of them still
  had a transaction open while the provider ran or after the call;
- the SDK client construction (api key and request deadline), every
  ``generate_content`` call (model, contents in order, the full request config),
  every upload and delete, and every backoff sleep;
- what the call returned or raised, and the adapter's retry counters.

The frozen files were taken on the Milestone 3b head (dccfcde1), before the adapter
moved into ``policyextract``. Never update them inside a pure code move: there, any
change is a regression.

The test reaches the adapter only through places that stay put when its code
moves: it patches ``google.genai.Client`` on the SDK module and ``time.sleep`` on
the ``time`` module, and reads log lines from a loguru sink (library log lines
reach loguru through the bridge in ``core/logger.py``). It needs no retarget when
the adapter moves.

Normalization replaces wall-clock values (``latency_ms`` on every ``api_usage`` row
except a budget refusal, which records a literal 0; ``duration_ms`` and
``latency_ms`` in log payloads and results; every ``DateTime`` column) and the
random correlation id the adapter makes when the request carries none with a
marker. Floats are rounded to 10 places.

Set ``GEMINI_ROWS_ORACLE_DIAGNOSTICS_DIR`` to a directory outside the repository and
every scenario writes what it observed there as ``<scenario>.json``, pass or fail.
All values are synthetic.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import socket
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from google import genai as google_genai
from loguru import logger
from sqlalchemy import DateTime, create_engine

from core.application.usage_service import UsageService
from core.constants import DEFAULT_DAILY_BUDGET
from core.database import ApiUsage, AppEvent, Base, get_session
from core.logger import install_library_log_bridge
from modules.extraction.gemini_transport import GeminiTransport
from policyextract.contract import EXTRACTION_MODEL, ROUTING_MODEL, THINKING_LEVEL
from policyextract.providers.base import (
    OpaqueDocumentReference,
    StructuredGenerationRequest,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "gemini_rows"
DIAGNOSTICS_ENV = "GEMINI_ROWS_ORACLE_DIAGNOSTICS_DIR"
SYNTHETIC_API_KEY = "synthetic-gemini-key"
FROZEN_DAILY_BUDGET = 2.5

_GENERATED_CORRELATION_ID = re.compile(r"^llm_[0-9a-f]{12}$")
_VOLATILE_LOG_KEYS = frozenset({"duration_ms", "latency_ms"})

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "policy_number": {"type": "STRING"},
        "vehicles": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["policy_number"],
}


class SyntheticProviderError(Exception):
    """An SDK-like error that carries an HTTP status code."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def _usage_metadata(prompt: int, cached: int, candidates: int, total: int):
    return SimpleNamespace(
        prompt_token_count=prompt,
        cached_content_token_count=cached,
        candidates_token_count=candidates,
        total_token_count=total,
    )


def _response(text: str, usage=None, response_id=None):
    return SimpleNamespace(text=text, usage_metadata=usage, response_id=response_id)


# --- fake SDK -----------------------------------------------------------------


class FakeFiles:
    def __init__(self, recorder: Recorder):
        self._recorder = recorder

    def upload(self, *, file, config=None):
        number = len(self._recorder.uploads) + 1
        if hasattr(file, "read"):
            raw = file.read()
            self._recorder.uploads.append(
                {
                    "mime_type": getattr(config, "mime_type", None),
                    "content": raw.decode("latin-1") if isinstance(raw, bytes) else str(raw),
                    "in_memory": True,
                }
            )
        else:
            path = Path(file)
            self._recorder.uploads.append(
                {
                    "mime_type": getattr(config, "mime_type", None),
                    "content": path.read_bytes().decode("latin-1"),
                    "in_memory": False,
                }
            )
        return SimpleNamespace(name=f"files/synthetic-document-{number}")

    def delete(self, *, name):
        self._recorder.deletes.append(name)


class FakeModels:
    def __init__(self, recorder: Recorder, outcomes: list):
        self._recorder = recorder
        self._outcomes = list(outcomes)

    def generate_content(self, *, model, contents, config):
        self._recorder.generate_calls.append(
            {
                "model": model,
                "contents": [_content(item) for item in contents],
                "config": config.model_dump(mode="json", exclude_none=True),
                "open_accounting_transactions": sum(
                    1 for scope in self._recorder.scopes if scope.in_transaction()
                ),
            }
        )
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, recorder: Recorder, outcomes: list):
        self.files = FakeFiles(recorder)
        self.models = FakeModels(recorder, outcomes)


def _content(item):
    name = getattr(item, "name", None)
    if isinstance(name, str) and name.startswith("files/"):
        return {"uploaded_file": name}
    inline = getattr(item, "inline_data", None)
    if inline is not None:
        raw = getattr(inline, "data", b"")
        return {
            "inline_mime_type": getattr(inline, "mime_type", None),
            "inline_content": raw.decode("latin-1") if isinstance(raw, bytes) else str(raw),
        }
    return item


class Recorder:
    def __init__(self):
        self.client_constructions: list[dict] = []
        self.generate_calls: list[dict] = []
        self.uploads: list[dict] = []
        self.deletes: list[str] = []
        self.sleeps: list[float] = []
        self.scopes: list = []
        self.log_lines: list[dict] = []
        self.other_warnings: list[str] = []


# --- normalization -------------------------------------------------------------


def _marker(value) -> str:
    return f"<{type(value).__name__}>"


def _normalize(value):
    if isinstance(value, dict):
        return {
            str(key): _normalize(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, float):
        return round(value, 10)
    if isinstance(value, str) and _GENERATED_CORRELATION_ID.match(value):
        return "<generated llm correlation id>"
    return value


def _table_rows(session, model, *, keep_literal: Callable[[str, object], bool]) -> list[dict]:
    rows = []
    for row in session.query(model).order_by(model.id).all():
        record = {}
        for column in model.__table__.columns:
            value = getattr(row, column.key)
            if (
                isinstance(column.type, DateTime)
                or column.name == "latency_ms"
                and not keep_literal(column.name, row)
            ):
                record[column.name] = _marker(value)
            else:
                record[column.name] = _normalize(value)
        rows.append(record)
    return rows


def _keep_budget_latency(_column: str, row) -> bool:
    # A budget refusal never reaches the provider and records a literal 0.
    return row.status == "budget_blocked"


def _normalize_log_payload(payload: dict) -> dict:
    return {
        key: _marker(value) if key in _VOLATILE_LOG_KEYS else _normalize(value)
        for key, value in sorted(payload.items())
    }


def _outcome(value) -> dict:
    if isinstance(value, BaseException):
        return {
            "raised": type(value).__name__,
            "message": str(value),
        }
    return {
        "returned": {
            "text": value.text,
            "usage": None if value.usage is None else dataclasses.asdict(value.usage),
            "provider_request_id": value.provider_request_id,
            "model": value.model,
            "latency_ms": _marker(value.latency_ms),
        }
    }


# --- harness -------------------------------------------------------------------


@pytest.fixture
def gemini_env(monkeypatch, tmp_path):
    """Fresh SQLite file, fake SDK client, recorded sleeps and log lines, no network."""
    recorder = Recorder()
    monkeypatch.delenv("GEMINI_REQUEST_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("EXTRACTION_INLINE_PDF", raising=False)

    def _no_network(*_args, **_kwargs):
        raise AssertionError("Gemini row oracle tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(time, "sleep", recorder.sleeps.append)

    def _sink(message):
        record = message.record
        text = record["message"]
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                payload = None
            if isinstance(payload, dict) and str(payload.get("event", "")).startswith("llm_"):
                recorder.log_lines.append(
                    {"level": record["level"].name, "payload": _normalize_log_payload(payload)}
                )
                return
        if record["level"].no >= logger.level("WARNING").no:
            recorder.other_warnings.append(text)

    # Library log lines reach loguru through this bridge; re-installing it undoes a
    # logging configuration call elsewhere in the session that disabled it.
    install_library_log_bridge()
    sink_id = logger.add(_sink, level="DEBUG", format="{message}")

    engine = create_engine(f"sqlite:///{(tmp_path / 'gemini-rows.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    try:
        yield SimpleNamespace(recorder=recorder, session=session, monkeypatch=monkeypatch)
    finally:
        logger.remove(sink_id)
        session.close()
        engine.dispose()


def _transport(env, outcomes: list) -> GeminiTransport:
    recorder: Recorder = env.recorder
    session = env.session

    def _client_factory(**kwargs):
        http_options = kwargs.get("http_options")
        recorder.client_constructions.append(
            {
                "kwargs": sorted(kwargs),
                "api_key": kwargs.get("api_key"),
                "http_options": (
                    None
                    if http_options is None
                    else http_options.model_dump(mode="json", exclude_none=True)
                ),
            }
        )
        return FakeClient(recorder, outcomes)

    env.monkeypatch.setattr(google_genai, "Client", _client_factory)

    def session_factory():
        scope = get_session(session.get_bind())
        recorder.scopes.append(scope)
        return scope

    # The production composition in modules/extraction/entry.py.
    return GeminiTransport(
        api_key=SYNTHETIC_API_KEY,
        usage_service=UsageService(session),
        session_factory=session_factory,
    )


def _request(**overrides) -> StructuredGenerationRequest:
    values = {
        "model": EXTRACTION_MODEL,
        "prompt": "synthetic extraction prompt",
        "response_schema": SCHEMA,
        "thinking_level": THINKING_LEVEL,
        "request_type": "extraction",
    }
    values.update(overrides)
    return StructuredGenerationRequest(**values)


def _call(transport, request, injected=()) -> dict:
    try:
        result = transport.generate_structured(request)
    except Exception as exc:
        outcome = _outcome(exc)
        outcome["same_object_as_injected"] = any(exc is item for item in injected)
        return outcome
    return _outcome(result)


def _observe(env, transport, calls: list[dict], correlation_ids: list[str]) -> dict:
    recorder: Recorder = env.recorder
    session = env.session
    # Read before the queries below open a transaction on the caller's session.
    caller_in_transaction = session.in_transaction()
    session.expire_all()
    normalized_sleeps = []
    for attempt, duration in enumerate(recorder.sleeps):
        base = 1.5**attempt
        assert base <= duration <= base * 1.5, (attempt, duration)
        normalized_sleeps.append(f"<jittered_backoff:{base:.2f}..{base * 1.5:.2f}>")
    return {
        "calls": calls,
        "api_usage": _table_rows(session, ApiUsage, keep_literal=_keep_budget_latency),
        "app_events": _table_rows(session, AppEvent, keep_literal=lambda *_: True),
        "log_lines": recorder.log_lines,
        "other_warnings": recorder.other_warnings,
        "accounting_scopes": {
            "opened": len(recorder.scopes),
            "in_transaction_after": sum(1 for scope in recorder.scopes if scope.in_transaction()),
        },
        "caller_session_in_transaction_after": caller_in_transaction,
        "sdk": {
            "client_constructions": recorder.client_constructions,
            "generate_calls": _normalize(recorder.generate_calls),
            "uploads": list(recorder.uploads),
            "deletes": recorder.deletes,
        },
        "sleeps": normalized_sleeps,
        "retries": {
            "by_correlation": {cid: transport.retries_for(cid) for cid in correlation_ids},
            "last_call": transport.last_call_retries(),
        },
    }


# --- scenarios -------------------------------------------------------------------


def _success_with_usage(env) -> dict:
    transport = _transport(
        env,
        [_response('{"policy_number": "SYN-0001"}', _usage_metadata(1200, 300, 150, 1350), "r-1")],
    )
    document = transport.upload_document(b"%PDF-1.4 synthetic document")
    calls = [
        _call(
            transport,
            _request(document=document, correlation_id="corr-rows-success"),
        )
    ]
    transport.delete_document(document)
    calls.append({"provider_file_name_after_delete": transport.provider_file_name(document)})
    return _observe(env, transport, calls, ["corr-rows-success"])


def _success_without_usage(env) -> dict:
    transport = _transport(env, [_response('{"policy_type": "commercial_auto"}')])
    calls = [
        _call(
            transport,
            _request(
                model=ROUTING_MODEL,
                prompt="synthetic classification prompt",
                request_type="classification",
            ),
        )
    ]
    return _observe(env, transport, calls, [])


def _non_retryable_failure(env) -> dict:
    error = SyntheticProviderError("invalid request for synthetic insured Example Name", 400)
    transport = _transport(env, [error])
    calls = [_call(transport, _request(correlation_id="corr-rows-fail"), injected=[error])]
    return _observe(env, transport, calls, ["corr-rows-fail"])


def _retry_then_success(env) -> dict:
    transport = _transport(
        env,
        [
            SyntheticProviderError("429 rate limit for synthetic insured Example Name", 429),
            RuntimeError("503 temporarily unavailable"),
            _response("{}", _usage_metadata(800, 0, 40, 840), "r-retry"),
        ],
    )
    calls = [_call(transport, _request(correlation_id="corr-rows-retry"))]
    return _observe(env, transport, calls, ["corr-rows-retry"])


def _retries_exhausted(env) -> dict:
    errors = [
        SyntheticProviderError("503 temporarily unavailable", 503),
        SyntheticProviderError("503 temporarily unavailable", 503),
        SyntheticProviderError("503 temporarily unavailable", 503),
    ]
    transport = _transport(env, list(errors))
    calls = [_call(transport, _request(correlation_id="corr-rows-exhausted"), injected=errors[-1:])]
    return _observe(env, transport, calls, ["corr-rows-exhausted"])


def _budget_blocked(env) -> dict:
    if DEFAULT_DAILY_BUDGET != FROZEN_DAILY_BUDGET:
        pytest.skip("EXTRACTION_DAILY_BUDGET changes the frozen budget amount")
    env.session.add(
        ApiUsage(
            model_name=EXTRACTION_MODEL,
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            cached_input_tokens=0,
            cost=DEFAULT_DAILY_BUDGET,
            status="success",
            request_type="synthetic_seed",
            timestamp=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    env.session.commit()
    transport = _transport(env, [])
    calls = [
        _call(
            transport,
            _request(request_type="classification", correlation_id="corr-rows-budget"),
        )
    ]
    return _observe(env, transport, calls, ["corr-rows-budget"])


def _failure_before_provider_call(env) -> dict:
    transport = _transport(env, [])
    calls = [
        _call(
            transport,
            _request(
                correlation_id="corr-rows-no-document",
                document=OpaqueDocumentReference("document_never_uploaded"),
            ),
        )
    ]
    return _observe(env, transport, calls, ["corr-rows-no-document"])


SCENARIOS: dict[str, Callable] = {
    "success_with_usage": _success_with_usage,
    "success_without_usage": _success_without_usage,
    "non_retryable_failure": _non_retryable_failure,
    "retry_then_success": _retry_then_success,
    "retries_exhausted": _retries_exhausted,
    "budget_blocked": _budget_blocked,
    "failure_before_provider_call": _failure_before_provider_call,
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_gemini_transport_writes_the_frozen_rows_and_logs(name, gemini_env):
    observed = json.loads(json.dumps(SCENARIOS[name](gemini_env), sort_keys=True))

    diagnostics_dir = os.environ.get(DIAGNOSTICS_ENV)
    if diagnostics_dir:
        target = Path(diagnostics_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / f"{name}.json").write_text(
            json.dumps(observed, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    frozen = json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))
    assert observed == frozen


def test_every_frozen_scenario_has_a_test():
    assert sorted(path.stem for path in FIXTURE_DIR.glob("*.json")) == sorted(SCENARIOS)
