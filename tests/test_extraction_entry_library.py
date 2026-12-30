"""``process_pdf`` runs the library's ``Extractor`` and returns exactly what it did before.

Milestone 4 of the extraction library ExecPlan: ``modules.extraction.entry.process_pdf``
builds an ``Extractor`` with the application's hooks and converts its result or error
back to the ``(data, usage, error)`` tuple. Three oracles hold it to today's behaviour:

- the mapping test drives every row of the failure table in ``policyextract/api.py``
  (and the successful outcomes) through ``process_pdf`` and through the application
  runner called directly, the composition ``process_pdf`` used before, and requires
  the exact error string, the same data and usage, the same status lines and provider
  requests, and the same ``extraction_runs``, ``app_events`` and ``api_usage`` rows;
- every replay case through ``process_pdf`` matches its frozen hash, request digests
  and usage in ``tests/library/test_pipeline_replay.py``;
- every row-oracle scenario through ``process_pdf`` matches its frozen file in
  ``tests/library/fixtures/rows/``.

The Gemini adapter is replaced by a replay provider, so no request leaves the process.
All values are synthetic.
"""

from __future__ import annotations

import dataclasses
import io
import json
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pypdf
import pytest
from sqlalchemy import create_engine

from core.application.errors import UnsupportedMediaError as AppUnsupportedMediaError
from core.application.usage_service import UsageService
from core.database import AppUser, Base, ExtractionRun, get_session
from core.platform.pdf_sandbox import UnsafePdfError as AppUnsafePdfError
from modules.extraction import entry
from modules.extraction import pdf_ops as app_pdf_ops
from modules.extraction.pipeline import ExtractionPipeline, SoftTimeLimitExceeded
from policyextract import api
from policyextract.errors import UnsupportedMediaError as LibraryUnsupportedMediaError
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET
from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE
from policyextract.providers.base import StructuredGenerationResult
from policyextract.providers.gemini import GeminiTransportError
from policyextract.testing.replay_provider import ReplayProvider
from policyextract.testing.synthetic_pdf import build_text_pdf
from tests.library.test_pipeline_replay import (
    CA_DEC_LINES,
    CASES,
    FROZEN,
    ONE_SHOT,
    REPO_ROOT,
    ReplayRun,
    _assert_frozen,
)
from tests.library.test_pipeline_rows import (
    ACTOR_USER_ID,
    SCENARIOS,
    FailingProvider,
    _dump,
    _frozen,
    _normalize,
    _scenario,
)

SYNTHETIC_API_KEY = "synthetic-not-a-key"
PAGE_LIMIT_ERROR = (
    "This PDF contains 51 pages. The maximum is 50 pages. Please upload the "
    "declarations and relevant coverage schedules, including any endorsements that "
    "change the limits."
)
NEUTRAL_LINES = ("Synthetic document", "Nothing here names a product")
UNKNOWN_CLASSIFICATION = json.dumps(
    {"document_type": "declarations_page", "policy_type": "unknown", "confidence": "low"}
)
UNKNOWN_EXTRACTION = json.dumps(
    {
        "classification": {"policy_type": "unknown", "document_type": "declarations_page"},
        "policy": {},
        "coverages": [],
    }
)


# --- environment ---------------------------------------------------------------------


@pytest.fixture
def entry_env(monkeypatch, tmp_path):
    """Repository root, a fixed telemetry salt and no network, as the row oracle uses."""
    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(tmp_path / "extraction-cache"))
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "rows-oracle-synthetic-salt")

    def _no_network(*_args, **_kwargs):
        raise AssertionError("entry tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    return tmp_path


@pytest.fixture
def new_session():
    """Open fresh in-memory databases, so row ids are the same in every run."""
    opened = []

    def _open():
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        session = get_session(engine)
        opened.append((session, engine))
        return session

    yield _open
    for session, engine in opened:
        session.close()
        engine.dispose()


def _use_provider(monkeypatch, provider) -> list[dict]:
    """Make process_pdf use ``provider`` as its Gemini adapter; returns its kwargs."""
    constructions: list[dict] = []

    def _factory(**kwargs):
        constructions.append(kwargs)
        return provider

    monkeypatch.setattr(entry, "GeminiTransport", _factory)
    return constructions


# --- the two compositions ----------------------------------------------------------------


@dataclass
class Call:
    """One extraction request; the same for the old and the new composition."""

    pdf: bytes
    provider: Callable[[], ReplayProvider]
    product: str | None = None
    document_type: str | None = None
    runs: int = 1
    setup: Callable | None = None
    expected_error: str | None = None
    kwargs: dict = field(default_factory=dict)


@dataclass
class Observed:
    returned: list
    status_messages: list
    provider_requests: list
    provider_uploads: int
    provider_deletes: int
    rows: dict


def _ended(outcome) -> dict:
    data, usage, error = outcome
    return {
        "error": error,
        "data": _normalize(data),
        "usage": _normalize(usage),
        "data_type": type(data).__name__,
        "usage_type": type(usage).__name__,
    }


def _run_old(session, call: Call, provider, messages, index: int):
    pipeline = ExtractionPipeline(
        session=session, provider=provider, usage_service=UsageService(session)
    )
    return pipeline.run(
        call.pdf,
        messages.append,
        force_refresh=index == 0,
        user_policy_type=call.product,
        user_document_type=call.document_type,
        correlation_id=f"extract_entry_{index}",
        actor_user_id=ACTOR_USER_ID,
    )


def _run_new(session, call: Call, provider, messages, index: int, monkeypatch):
    _use_provider(monkeypatch, provider)
    return entry.process_pdf(
        call.pdf,
        SYNTHETIC_API_KEY,
        messages.append,
        force_refresh=index == 0,
        user_policy_type=call.product,
        user_document_type=call.document_type,
        correlation_id=f"extract_entry_{index}",
        session=session,
        actor_user_id=ACTOR_USER_ID,
    )


def _observe(session, call: Call, run, monkeypatch, cache_dir: Path) -> Observed:
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(cache_dir))
    returned, messages, requests = [], [], []
    uploads = deletes = 0
    for index in range(call.runs):
        # Later runs read the local cache and must not reach the provider.
        provider = call.provider() if index == 0 else ReplayProvider({})
        try:
            outcome = run(session, call, provider, messages, index)
            returned.append(_ended(outcome))
        except Exception as exc:
            session.rollback()
            returned.append({"raised": type(exc).__name__, "message": str(exc)})
        requests.extend(request.request_type for request in provider.requests)
        uploads += len(provider.uploaded)
        deletes += len(provider.deleted)
    return Observed(returned, messages, requests, uploads, deletes, _dump(session))


def _both(call: Call, monkeypatch, new_session, tmp_path) -> tuple[Observed, Observed]:
    if call.setup is not None:
        call.setup(monkeypatch)
    old = _observe(new_session(), call, _run_old, monkeypatch, tmp_path / "old-cache")

    def _run(session, c, provider, messages, index):
        return _run_new(session, c, provider, messages, index, monkeypatch)

    new = _observe(new_session(), call, _run, monkeypatch, tmp_path / "new-cache")
    return old, new


# --- the mapping cases -------------------------------------------------------------------


def _ca_responses() -> dict[str, list[str]]:
    responses: dict[str, list[str]] = {}
    for request_type, text in CASES["commercial_auto_dec"].responses:
        responses.setdefault(request_type, []).append(text)
    return responses


def _encrypted_pdf() -> bytes:
    writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(build_text_pdf(["x"]))))
    writer.encrypt("synthetic-password")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _over_limit_page_pdf() -> bytes:
    writer = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(build_text_pdf(["x"]))))
    for _ in range(50):
        writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _reader_raises(exc_factory: Callable[[], BaseException]) -> Callable:
    def _setup(monkeypatch):
        def _refuse(*_args, **_kwargs):
            raise exc_factory()

        monkeypatch.setattr(app_pdf_ops, "read_pdf", _refuse)

    return _setup


def _assembly_raises(monkeypatch) -> None:
    from policyextract.pipeline import runner

    def _broken(*_args, **_kwargs):
        raise KeyError("synthetic")

    monkeypatch.setattr(runner, "assemble_extraction_result", _broken)


class _FailingUpload(ReplayProvider):
    def __init__(self, exc: BaseException):
        super().__init__({})
        self._exc = exc

    def upload_document(self, file_bytes):
        raise self._exc


class ClientError(Exception):
    """Stands in for the SDK's error class: its name and numeric code are kept."""

    code = 429


_CA_PDF = build_text_pdf(list(CA_DEC_LINES))

# name -> one request, and the error string process_pdf must return (None: no error).
MAPPING_CASES: dict[str, Call] = {
    "invalid_policy_type": Call(
        _CA_PDF, lambda: ReplayProvider({}), product="boats", expected_error="Invalid policy type"
    ),
    "invalid_document_type": Call(
        _CA_PDF,
        lambda: ReplayProvider({}),
        document_type="poem",
        expected_error="Invalid document type",
    ),
    "not_a_pdf": Call(
        b"not a pdf at all",
        lambda: ReplayProvider({}),
        expected_error="The PDF could not be parsed.",
    ),
    "encrypted": Call(
        _encrypted_pdf(),
        lambda: ReplayProvider({}),
        expected_error="Encrypted PDFs are not accepted.",
    ),
    "no_readable_pages": Call(
        _CA_PDF,
        lambda: ReplayProvider({}),
        setup=_reader_raises(lambda: AppUnsupportedMediaError("The PDF has no readable pages.")),
        expected_error="The PDF has no readable pages.",
    ),
    "page_limit": Call(
        _over_limit_page_pdf(), lambda: ReplayProvider({}), expected_error=PAGE_LIMIT_ERROR
    ),
    "unsafe_pdf": Call(
        _CA_PDF,
        lambda: ReplayProvider({}),
        setup=_reader_raises(lambda: AppUnsafePdfError(UNSAFE_PDF_MESSAGE)),
        expected_error=UNSAFE_PDF_MESSAGE,
    ),
    "provider_exception": Call(
        _CA_PDF,
        lambda: FailingProvider({}, generate_errors={ONE_SHOT: RuntimeError("synthetic")}),
        product="commercial_auto",
        document_type="declarations_page",
        expected_error="Extraction Error: RuntimeError",
    ),
    "provider_client_error": Call(
        _CA_PDF,
        lambda: FailingProvider({}, generate_errors={ONE_SHOT: ClientError("synthetic")}),
        product="commercial_auto",
        document_type="declarations_page",
        expected_error="Extraction Error: ClientError 429",
    ),
    "budget_refusal": Call(
        _CA_PDF,
        lambda: _FailingUpload(GeminiTransportError("synthetic budget refusal")),
        product="commercial_auto",
        expected_error="Extraction Error: GeminiTransportError",
    ),
    "pipeline_exception": Call(
        _CA_PDF,
        lambda: ReplayProvider(_ca_responses()),
        product="commercial_auto",
        document_type="declarations_page",
        setup=_assembly_raises,
        expected_error="Extraction Error: KeyError",
    ),
    "parse_error": Call(
        _CA_PDF,
        lambda: ReplayProvider({ONE_SHOT: ["this is not json"]}),
        product="commercial_auto",
        expected_error="Extraction Parse Error",
    ),
    "output_truncated": Call(
        _CA_PDF,
        lambda: ReplayProvider(
            {
                ONE_SHOT: [
                    StructuredGenerationResult(
                        text='{"policy": {"policy_number": "PARTIAL"}}',
                        finish_reason="MAX_TOKENS",
                    )
                ]
            }
        ),
        product="commercial_auto",
        expected_error="Extraction Output Truncated",
    ),
    "provider_refused": Call(
        _CA_PDF,
        lambda: ReplayProvider(
            {
                ONE_SHOT: [
                    StructuredGenerationResult(
                        text="",
                        finish_reason="SAFETY",
                    )
                ]
            }
        ),
        product="commercial_auto",
        expected_error="Extraction Refused by Provider",
    ),
    "unknown_policy_type": Call(
        build_text_pdf(list(NEUTRAL_LINES)),
        lambda: ReplayProvider(
            {"classification": [UNKNOWN_CLASSIFICATION], ONE_SHOT: [UNKNOWN_EXTRACTION]}
        ),
        expected_error="Unknown Policy Type",
    ),
    "non_extractable_quote": Call(
        _CA_PDF, lambda: ReplayProvider({}), product="commercial_auto", document_type="quote"
    ),
    "success": Call(
        _CA_PDF,
        lambda: ReplayProvider(_ca_responses()),
        product="commercial_auto",
        document_type="declarations_page",
    ),
    "cache_hit": Call(
        _CA_PDF,
        lambda: ReplayProvider(_ca_responses()),
        product="commercial_auto",
        document_type="declarations_page",
        runs=2,
    ),
}


def test_the_mapping_cases_cover_every_runner_error_class_and_review_reason():
    expected = {call.expected_error for call in MAPPING_CASES.values()} - {None}
    outcomes = {api.classify_pipeline_error(error) for error in expected}
    covered_classes = {outcome.error_class for outcome in outcomes} - {None}
    covered_reasons = {outcome.reason_code for outcome in outcomes} - {None}
    assert {cls.__name__ for cls in covered_classes} == {
        "InvalidRequestError",
        "UnsupportedMediaError",
        "PageLimitExceeded",
        "UnsafePdfError",
        "ExtractionError",
    }
    assert covered_reasons == {
        "EXTRACTION_PARSE_ERROR",
        "UNKNOWN_POLICY_TYPE",
        "OUTPUT_TRUNCATED",
        "PROVIDER_REFUSED",
    }


@pytest.mark.parametrize("name", sorted(MAPPING_CASES))
def test_process_pdf_returns_what_the_application_runner_returns(
    name, entry_env, new_session, monkeypatch, tmp_path
):
    call = MAPPING_CASES[name]
    old, new = _both(call, monkeypatch, new_session, tmp_path)

    # The exact error string, and nothing raised, on both compositions.
    assert [ended.get("error", "<raised>") for ended in new.returned] == [call.expected_error] + [
        None
    ] * (call.runs - 1)
    if call.expected_error is not None:
        assert new.returned[0]["data_type"] == "NoneType"
    # Data, usage, rows, status lines and provider traffic are unchanged.
    assert new == old


def test_the_usage_of_each_failure_is_todays(entry_env, new_session, monkeypatch, tmp_path):
    """The usage object itself, not only its normalized form."""
    expectations = {
        "invalid_policy_type": {"source": "error", "cost": 0},
        "not_a_pdf": {"source": "error", "cost": 0},
        "page_limit": {"source": "error", "cost": 0},
        "unknown_policy_type": None,
        "provider_exception": None,
    }
    for name, usage in expectations.items():
        call = MAPPING_CASES[name]
        if call.setup is not None:
            call.setup(monkeypatch)
        _use_provider(monkeypatch, call.provider())
        data, observed_usage, error = entry.process_pdf(
            call.pdf,
            SYNTHETIC_API_KEY,
            user_policy_type=call.product,
            user_document_type=call.document_type,
            force_refresh=True,
            session=new_session(),
        )
        assert (data, observed_usage, error) == (None, usage, call.expected_error), name
    # A parse error keeps the run's usage dictionary, as it always did.
    call = MAPPING_CASES["parse_error"]
    _use_provider(monkeypatch, call.provider())
    data, usage, error = entry.process_pdf(
        call.pdf,
        SYNTHETIC_API_KEY,
        user_policy_type=call.product,
        force_refresh=True,
        session=new_session(),
    )
    assert (data, error) == (None, "Extraction Parse Error")
    assert usage["correlation_id"].startswith("extract")
    assert usage["prompt_tokens"] > 0


# --- the frozen oracles through process_pdf -------------------------------------------------


@pytest.mark.parametrize("case_id", sorted(CASES))
def test_every_replay_case_through_process_pdf_is_frozen(
    case_id, entry_env, mock_db_session, monkeypatch
):
    case = CASES[case_id]
    responses: dict[str, list[str]] = {}
    for request_type, text in case.responses:
        responses.setdefault(request_type, []).append(text)
    provider = ReplayProvider(responses)
    constructions = _use_provider(monkeypatch, provider)
    pdf = build_text_pdf(list(case.pdf_lines))

    data, usage, error = entry.process_pdf(
        pdf,
        SYNTHETIC_API_KEY,
        force_refresh=True,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
        session=mock_db_session,
    )

    assert len(constructions) == 1
    assert provider.unexpected == []
    assert provider.unused_responses() == {}
    assert error is None
    run_row = (
        mock_db_session.query(ExtractionRun)
        .filter_by(correlation_id=usage.get("correlation_id"))
        .one()
    )
    assert data["_extraction_run_id"] == run_row.id
    assert run_row.status == "success"
    _assert_frozen(ReplayRun(pdf, provider, data, usage, error, run_row), case_id, entry_env)
    assert case_id in FROZEN


@pytest.mark.parametrize("name", SCENARIOS)
def test_every_row_scenario_through_process_pdf_matches_its_frozen_rows(
    name, entry_env, new_session, monkeypatch
):
    """``tests/library/test_pipeline_rows.py``'s runner, with process_pdf in its place."""
    scenario = _scenario(name)
    case = scenario["case"]
    if scenario.get("setup") is not None:
        scenario["setup"](monkeypatch)
    session = new_session()
    pdf = build_text_pdf(list(case.pdf_lines))
    runs = []
    for index in range(scenario.get("runs", 1)):
        factory = scenario.get("provider")
        if index > 0:
            provider = ReplayProvider({})
        elif factory is not None:
            provider = factory()
        else:
            responses: dict[str, list[str]] = {}
            for request_type, text in case.responses:
                responses.setdefault(request_type, []).append(text)
            provider = ReplayProvider(responses)
        _use_provider(monkeypatch, provider)
        messages: list[str] = []
        try:
            data, usage, error = entry.process_pdf(
                pdf,
                SYNTHETIC_API_KEY,
                messages.append,
                force_refresh=index == 0,
                user_policy_type=case.user_policy_type,
                user_document_type=case.user_document_type,
                correlation_id=f"extract_rows_{name}_{index}",
                session=session,
                actor_user_id=ACTOR_USER_ID,
            )
            ended = {
                "returned": True,
                "error": error,
                "has_data": data is not None,
                "data_run_id": (data or {}).get("_extraction_run_id"),
                "usage_source": (usage or {}).get("source"),
                "usage_is_none": usage is None,
            }
        except Exception as exc:
            session.rollback()
            ended = {"raised": type(exc).__name__}
        runs.append(
            {
                "ended": ended,
                "status_messages": messages,
                "provider_uploads": len(provider.uploaded),
                "provider_deletes": len(provider.deleted),
                "provider_request_types": [request.request_type for request in provider.requests],
            }
        )
    assert {"runs": runs, "rows": _dump(session)} == _frozen(name)


# --- the composition -------------------------------------------------------------------------


def test_process_pdf_stores_the_actor_and_passes_the_pre_read_document(
    entry_env, new_session, monkeypatch
):
    session = new_session()
    user = AppUser(email="actor@example.test", name="Synthetic Actor", status="approved")
    session.add(user)
    session.commit()
    read: list[bytes] = []
    original = app_pdf_ops.read_pdf

    def _counting(content, **kwargs):
        read.append(content)
        return original(content, **kwargs)

    monkeypatch.setattr(app_pdf_ops, "read_pdf", _counting)
    document = _counting(_CA_PDF, page_char_budget=EXTRACTED_TEXT_CHAR_BUDGET)
    _use_provider(monkeypatch, ReplayProvider(_ca_responses()))

    data, _usage, error = entry.process_pdf(
        _CA_PDF,
        SYNTHETIC_API_KEY,
        force_refresh=True,
        user_policy_type="commercial_auto",
        user_document_type="declarations_page",
        session=session,
        actor_user_id=user.id,
        pdf_document=document,
    )

    assert error is None
    assert session.get(ExtractionRun, data["_extraction_run_id"]).actor_user_id == user.id
    # The pre-read document was used: the PDF was read once, before process_pdf.
    assert len(read) == 1


def test_process_pdf_never_refuses_a_pdf_by_size(entry_env, new_session, monkeypatch):
    small = dataclasses.replace(entry.app_extractor_config(), max_file_bytes=16)
    monkeypatch.setattr(entry, "app_extractor_config", lambda: small)
    _use_provider(monkeypatch, ReplayProvider(_ca_responses()))
    data, _usage, error = entry.process_pdf(
        _CA_PDF,
        SYNTHETIC_API_KEY,
        force_refresh=True,
        user_policy_type="commercial_auto",
        user_document_type="declarations_page",
        session=new_session(),
    )
    assert error is None
    assert data["classification"]["policy_type"] == "commercial_auto"


@pytest.mark.parametrize(
    ("case", "failure"),
    [
        ("success", RuntimeError),
        # A library error raised while building the result is not the runner's
        # error: the run's data and error string stay the runner's own.
        ("success", LibraryUnsupportedMediaError),
        ("parse_error", LibraryUnsupportedMediaError),
        ("unknown_policy_type", LibraryUnsupportedMediaError),
    ],
)
def test_a_failure_to_build_the_typed_result_returns_the_runners_tuple(
    entry_env, new_session, monkeypatch, tmp_path, case, failure
):
    call = MAPPING_CASES[case]
    old = _observe(new_session(), call, _run_old, monkeypatch, tmp_path / "old")

    def _broken():
        raise failure("synthetic failure while building the result")

    monkeypatch.setattr(api, "contract_identity", _broken)

    def _run(session, c, provider, messages, index):
        return _run_new(session, c, provider, messages, index, monkeypatch)

    new = _observe(new_session(), call, _run, monkeypatch, tmp_path / "new")
    assert new == old


def test_the_soft_time_limit_while_building_the_result_still_escapes(
    entry_env, new_session, monkeypatch
):
    def _soft_limit():
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(api, "contract_identity", _soft_limit)
    _use_provider(monkeypatch, ReplayProvider(_ca_responses()))
    with pytest.raises(SoftTimeLimitExceeded):
        entry.process_pdf(
            _CA_PDF,
            SYNTHETIC_API_KEY,
            force_refresh=True,
            user_policy_type="commercial_auto",
            user_document_type="declarations_page",
            session=new_session(),
        )


def test_a_library_error_raised_before_the_runner_returns_propagates(
    entry_env, new_session, monkeypatch
):
    """A failure the runner raised, not returned, still escapes process_pdf unchanged."""

    def _refuse(*_args, **_kwargs):
        raise AppUnsupportedMediaError("synthetic refusal outside the runner's catch")

    _use_provider(monkeypatch, ReplayProvider({}))
    monkeypatch.setattr(ExtractionPipeline, "_open_pdf", _refuse)
    with pytest.raises(AppUnsupportedMediaError):
        entry.process_pdf(_CA_PDF, SYNTHETIC_API_KEY, session=new_session())
