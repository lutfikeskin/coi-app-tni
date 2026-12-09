"""Row oracle for the application's extraction pipeline.

``tests/library/test_pipeline_replay.py`` freezes what a run returns and what it
sends to the provider. This file freezes what a run leaves in the database: the
``extraction_runs`` rows (their steps live in ``steps_json``), the ``app_events``
rows and the ``api_usage`` rows, plus the ``status_callback`` messages and how the
run ended. Each scenario runs the application's ``ExtractionPipeline``
(``modules.extraction.pipeline``) with ``ReplayProvider`` on a fresh SQLite
database and its own local result cache, and the normalized rows must equal the
frozen JSON in ``fixtures/rows/<scenario>.json``.

The scenarios are every replay case, plus failure paths the replay cases do not
reach: a parse error, a provider exception, a cache hit, a run start and a step
write that fail, a failed document cleanup, a non-extractable quote, and the
Celery soft time limit raised at each best-effort site that must let it through.

The frozen files were taken at the Milestone 3a head (2a20b0c3), before the runner
moved into ``policyextract``, and the moved runner reproduces them. Never update
them inside a pure code move: there, any change is a regression.

Normalization keeps ids (the databases are fresh, so they are deterministic),
statuses, levels, event names, metadata, ``steps_json`` and ``quality_flags_json``.
It replaces wall-clock values (``duration_ms``, ``latency_ms``, ``elapsed_ms``,
keys ending in ``_at`` and ``timestamp``, every ``DateTime`` column) and
``cache_version`` (a digest of source files that moves with a code move) with a
marker naming the value's type, so a value that turns into ``None`` still shows.

Set ``ROWS_ORACLE_DIAGNOSTICS_DIR`` to a directory outside the repository and every
scenario writes what it observed there as ``<scenario>.json``, pass or fail, so two
checkouts can be compared with ``git diff --no-index``. All values are synthetic.
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import DateTime, create_engine

from core.application.extraction_runs import ExtractionRunService
from core.application.usage_service import UsageService
from core.database import ApiUsage, AppEvent, AppUser, Base, ExtractionRun, get_session
from core.telemetry import TelemetryService
from modules.extraction.pipeline import ExtractionPipeline, SoftTimeLimitExceeded
from modules.extraction.products.commercial_auto.profile import CommercialAutoProductProfile
from tests.library.support.replay_provider import ReplayProvider
from tests.library.support.synthetic_pdf import build_text_pdf
from tests.library.test_pipeline_replay import (
    CA_DEC_LINES,
    CASES,
    ONE_SHOT,
    REPO_ROOT,
    VERIFY,
    ReplayCase,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "rows"
DIAGNOSTICS_ENV = "ROWS_ORACLE_DIAGNOSTICS_DIR"
ACTOR_USER_ID = 7

_VOLATILE_KEYS = frozenset(
    {"duration_ms", "latency_ms", "elapsed_ms", "cache_version", "timestamp"}
)


# --- providers --------------------------------------------------------------


class FailingProvider(ReplayProvider):
    """A ``ReplayProvider`` whose chosen calls raise.

    ``generate_errors`` maps a request type to the exception its next request
    raises; ``delete_error`` is raised by ``delete_document``;
    ``retries_error_on_call`` makes that call of ``retries_for`` (1-based) raise
    ``retries_error``.
    """

    def __init__(
        self,
        responses,
        *,
        generate_errors: dict[str, BaseException] | None = None,
        delete_error: BaseException | None = None,
        retries_error: BaseException | None = None,
        retries_error_on_call: int = 0,
    ):
        super().__init__(responses)
        self._generate_errors = dict(generate_errors or {})
        self._delete_error = delete_error
        self._retries_error = retries_error
        self._retries_error_on_call = retries_error_on_call
        self.retries_calls = 0

    def generate_structured(self, request):
        error = self._generate_errors.pop(request.request_type, None)
        if error is not None:
            self.requests.append(request)
            raise error
        return super().generate_structured(request)

    def delete_document(self, document) -> None:
        if self._delete_error is not None:
            raise self._delete_error
        super().delete_document(document)

    def retries_for(self, correlation_id: str) -> int:
        self.retries_calls += 1
        if self._retries_error is not None and self.retries_calls == self._retries_error_on_call:
            raise self._retries_error
        return super().retries_for(correlation_id)


def _responses(case: ReplayCase) -> dict[str, list[str]]:
    responses: dict[str, list[str]] = {}
    for request_type, text in case.responses:
        responses.setdefault(request_type, []).append(text)
    return responses


# --- patches ----------------------------------------------------------------


def _fail_method(monkeypatch, cls, name: str, *, when: Callable, error: Callable) -> None:
    """Make ``cls.name`` raise ``error()`` for calls where ``when(args)`` holds."""
    original = getattr(cls, name)

    def wrapper(self, *args, **kwargs):
        if when(args):
            raise error()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(cls, name, wrapper)


def _always(_args) -> bool:
    return True


def _first_arg_is(value: str) -> Callable:
    return lambda args: bool(args) and args[0] == value


def _step_is(step_name: str) -> Callable:
    # record_pipeline_step(run, step_name, status, ...)
    return lambda args: len(args) >= 2 and args[1] == step_name


def _raise_soft_limit(*_args, **_kwargs):
    raise SoftTimeLimitExceeded()


# --- scenarios ----------------------------------------------------------------

_CA_DEC_CASE = CASES["commercial_auto_dec"]
_INVALID_VIN_CASE = CASES["invalid_vin"]


def _ca_dec_provider(**kwargs) -> FailingProvider:
    return FailingProvider(_responses(_CA_DEC_CASE), **kwargs)


def _invalid_vin_provider(**kwargs) -> FailingProvider:
    return FailingProvider(_responses(_INVALID_VIN_CASE), **kwargs)


def _start_fails(monkeypatch) -> None:
    _fail_method(
        monkeypatch,
        ExtractionRunService,
        "start_pipeline_run",
        when=_always,
        error=lambda: RuntimeError("synthetic run start failure"),
    )


def _cache_lookup_step_fails(monkeypatch) -> None:
    _fail_method(
        monkeypatch,
        ExtractionRunService,
        "record_pipeline_step",
        when=_step_is("cache_lookup"),
        error=lambda: RuntimeError("synthetic step write failure"),
    )


def _cleanup_event_soft_limit(monkeypatch) -> None:
    _fail_method(
        monkeypatch,
        TelemetryService,
        "record_event",
        when=_first_arg_is("gemini_file_cleanup_failed"),
        error=SoftTimeLimitExceeded,
    )


def _verification_targets_soft_limit(monkeypatch) -> None:
    monkeypatch.setattr(CommercialAutoProductProfile, "verification_targets", _raise_soft_limit)


# name -> (case, provider factory or None for a ReplayProvider of the case, setup, runs)
_FAILURE_SCENARIOS: dict[str, dict] = {
    "parse_error": {
        "case": ReplayCase(
            CA_DEC_LINES, ((ONE_SHOT, "not json at all"),), "commercial_auto", "declarations_page"
        ),
    },
    "provider_exception": {
        "case": _CA_DEC_CASE,
        "provider": lambda: FailingProvider(
            {}, generate_errors={ONE_SHOT: RuntimeError("synthetic provider failure")}
        ),
    },
    "cache_hit": {"case": _CA_DEC_CASE, "runs": 2},
    "run_start_failure": {"case": _CA_DEC_CASE, "setup": _start_fails},
    "step_write_failure": {"case": _CA_DEC_CASE, "setup": _cache_lookup_step_fails},
    "cleanup_failure": {
        "case": _CA_DEC_CASE,
        "provider": lambda: _ca_dec_provider(delete_error=ValueError("synthetic delete failure")),
    },
    "non_extractable_quote": {
        "case": ReplayCase(CA_DEC_LINES, (), "commercial_auto", "quote"),
    },
    "soft_limit_in_invocation": {
        "case": _CA_DEC_CASE,
        "provider": lambda: FailingProvider(
            {}, generate_errors={ONE_SHOT: SoftTimeLimitExceeded()}
        ),
    },
    "soft_limit_in_cleanup": {
        "case": _CA_DEC_CASE,
        "provider": lambda: _ca_dec_provider(delete_error=SoftTimeLimitExceeded()),
    },
    "soft_limit_in_cleanup_event": {
        "case": _CA_DEC_CASE,
        "provider": lambda: _ca_dec_provider(delete_error=ValueError("synthetic delete failure")),
        "setup": _cleanup_event_soft_limit,
    },
    "soft_limit_in_retry_count": {
        "case": _INVALID_VIN_CASE,
        # Targeted verification reads the count before its request (the first
        # call), then ``_retry_count`` reads the cumulative count (the second).
        "provider": lambda: _invalid_vin_provider(
            retries_error=SoftTimeLimitExceeded(), retries_error_on_call=2
        ),
    },
    "soft_limit_in_verification_targets": {
        "case": _INVALID_VIN_CASE,
        "provider": lambda: FailingProvider({ONE_SHOT: _responses(_INVALID_VIN_CASE)[ONE_SHOT]}),
        "setup": _verification_targets_soft_limit,
    },
    "soft_limit_in_verification_call": {
        "case": _INVALID_VIN_CASE,
        "provider": lambda: _invalid_vin_provider(
            generate_errors={VERIFY: SoftTimeLimitExceeded()}
        ),
    },
}

SOFT_LIMIT_SCENARIOS = tuple(name for name in _FAILURE_SCENARIOS if name.startswith("soft_limit"))
SCENARIOS = tuple(f"case_{case_id}" for case_id in sorted(CASES)) + tuple(_FAILURE_SCENARIOS)


def _scenario(name: str) -> dict:
    if name.startswith("case_"):
        return {"case": CASES[name.removeprefix("case_")]}
    return _FAILURE_SCENARIOS[name]


# --- normalization -----------------------------------------------------------


def _is_volatile(key: str) -> bool:
    return key in _VOLATILE_KEYS or key.endswith("_at")


def _marker(value) -> str:
    return f"<{type(value).__name__}>"


def _normalize(value):
    if isinstance(value, dict):
        return {
            str(key): _marker(item) if _is_volatile(str(key)) else _normalize(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, float):
        return round(value, 10)
    if isinstance(value, str) and value[:1] in "{[":
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        return {"<json>": _normalize(parsed)}
    return value


def _table_rows(session, model) -> list[dict]:
    columns = [column for column in model.__table__.columns]
    rows = []
    for row in session.query(model).order_by(model.id).all():
        record = {}
        for column in columns:
            value = getattr(row, column.key)
            if isinstance(column.type, DateTime) or _is_volatile(column.name):
                record[column.name] = _marker(value)
            else:
                record[column.name] = _normalize(value)
        rows.append(record)
    return rows


def _dump(session) -> dict:
    return {
        "extraction_runs": _table_rows(session, ExtractionRun),
        "app_events": _table_rows(session, AppEvent),
        "api_usage": _table_rows(session, ApiUsage),
    }


# --- runner -------------------------------------------------------------------


@pytest.fixture
def rows_env(monkeypatch, tmp_path):
    """Run from the repository root with an isolated cache, a fixed telemetry salt
    and no network, as ``test_pipeline_replay.replay_env`` does."""
    monkeypatch.chdir(REPO_ROOT)
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(tmp_path / "extraction-cache"))
    monkeypatch.setenv("TELEMETRY_HASH_SALT", "rows-oracle-synthetic-salt")

    def _no_network(*_args, **_kwargs):
        raise AssertionError("row oracle tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _no_network)
    monkeypatch.setattr(socket.socket, "sendto", _no_network)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    return tmp_path


@pytest.fixture
def fresh_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    yield session
    session.close()
    engine.dispose()


def _run_scenario(session, monkeypatch, name: str) -> dict:
    scenario = _scenario(name)
    case: ReplayCase = scenario["case"]
    setup = scenario.get("setup")
    if setup is not None:
        setup(monkeypatch)
    pdf = build_text_pdf(list(case.pdf_lines))
    runs = []
    for index in range(scenario.get("runs", 1)):
        factory = scenario.get("provider")
        if index > 0:
            # Later runs read the local cache and must not reach the provider.
            provider = ReplayProvider({})
        elif factory is not None:
            provider = factory()
        else:
            provider = ReplayProvider(_responses(case))
        pipeline = ExtractionPipeline(
            session=session, provider=provider, usage_service=UsageService(session)
        )
        messages: list[str] = []
        try:
            data, usage, error = pipeline.run(
                pdf,
                messages.append,
                force_refresh=index == 0,
                user_policy_type=case.user_policy_type,
                user_document_type=case.user_document_type,
                correlation_id=f"extract_rows_{name}_{index}",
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
            # Pipeline errors and the soft time limit both end here; neither may
            # be silenced into a returned result where the frozen file says raised.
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
    return {"runs": runs, "rows": _dump(session)}


def _write_diagnostics(name: str, observed: dict) -> None:
    directory = os.environ.get(DIAGNOSTICS_ENV)
    if not directory:
        return
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{name}.json").write_text(
        json.dumps(observed, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )


def _frozen(name: str) -> dict:
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def test_every_scenario_has_a_frozen_file():
    frozen = sorted(path.stem for path in FIXTURE_DIR.glob("*.json"))
    assert frozen == sorted(SCENARIOS)


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario_rows_match_the_frozen_rows(name, rows_env, fresh_session, monkeypatch):
    observed = _run_scenario(fresh_session, monkeypatch, name)
    _write_diagnostics(name, observed)
    assert observed == _frozen(name)


@pytest.mark.parametrize("name", SOFT_LIMIT_SCENARIOS)
def test_the_soft_time_limit_escapes_and_fails_the_run(name, rows_env, fresh_session, monkeypatch):
    """Each best-effort site re-raises the worker's soft limit; none turns it into a
    returned result, and the run row ends failed with the soft limit's class."""
    scenario = _scenario(name)
    case: ReplayCase = scenario["case"]
    if scenario.get("setup") is not None:
        scenario["setup"](monkeypatch)
    pipeline = ExtractionPipeline(
        session=fresh_session,
        provider=scenario["provider"](),
        usage_service=UsageService(fresh_session),
    )
    correlation_id = f"extract_soft_limit_{name}"

    with pytest.raises(SoftTimeLimitExceeded):
        pipeline.run(
            build_text_pdf(list(case.pdf_lines)),
            force_refresh=True,
            user_policy_type=case.user_policy_type,
            user_document_type=case.user_document_type,
            correlation_id=correlation_id,
        )

    fresh_session.rollback()
    run = fresh_session.query(ExtractionRun).filter_by(correlation_id=correlation_id).one()
    assert run.status == "failed"
    assert run.error_class == "SoftTimeLimitExceeded"


def test_the_application_pipeline_stores_the_actor_as_the_run_owner(rows_env, fresh_session):
    user = AppUser(email="actor@example.test", name="Synthetic Actor", status="approved")
    fresh_session.add(user)
    fresh_session.commit()
    pipeline = ExtractionPipeline(
        session=fresh_session,
        provider=ReplayProvider(_responses(_CA_DEC_CASE)),
        usage_service=UsageService(fresh_session),
    )

    data, _usage, error = pipeline.run(
        build_text_pdf(list(_CA_DEC_CASE.pdf_lines)),
        force_refresh=True,
        user_policy_type=_CA_DEC_CASE.user_policy_type,
        user_document_type=_CA_DEC_CASE.user_document_type,
        correlation_id="extract_rows_actor",
        actor_user_id=user.id,
    )

    assert error is None
    run = fresh_session.get(ExtractionRun, data["_extraction_run_id"])
    assert run.actor_user_id == user.id
