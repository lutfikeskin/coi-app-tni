"""The application's hook implementations match what the pipeline and transport do.

The pipeline has moved into the library (Milestone 3b) and records its run through
``DatabaseRunObserver``. The two run equivalence tests
(``test_database_observer_records_a_finished_run_like_the_pipeline`` and
``..._failed_run_like_the_pipeline``) therefore write both databases through the
observer: they check that driving the observer directly and through the pipeline's
``_record_run_step``, ``_finish_run`` and ``_fail_run`` leaves the same rows, not that
the rows equal the pre-3b code's. The rows themselves are pinned to literal values,
taken before the move, by ``tests/library/test_pipeline_rows.py``. Since the Gemini
adapter moved (Milestone 3c), ``GeminiTransport`` is a ``GeminiProvider`` that accounts
through ``DatabaseUsageMeter``, so the three ``..._like_the_transport`` meter tests
compare the meter driven by the provider with the meter driven directly, not with the
pre-3c code. The rows the adapter writes are pinned to literal values, taken before
that move, by ``tests/library/test_gemini_rows.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import DateTime, create_engine

from core.application.usage_service import UsageService
from core.database import ApiUsage, AppEvent, Base, ExtractionRun, get_session
from core.logger import logger
from core.telemetry import persist_event
from modules.extraction.extraction_local_cache import ExtractionCache
from modules.extraction.gemini_transport import GeminiTransport
from modules.extraction.host_hooks import DatabaseRun, DatabaseRunObserver, DatabaseUsageMeter
from modules.extraction.pipeline import ExtractionPipeline, SoftTimeLimitExceeded
from policyextract.contract import EXTRACTION_MODEL
from policyextract.hooks import (
    FileResultCache,
    ResultCache,
    RunInfo,
    RunObserver,
    UsageMeter,
    token_cost_usd,
)
from policyextract.pipeline.cache_version import CACHE_VERSION
from policyextract.pipeline.extraction_types import ExtractionContext
from policyextract.providers.base import StructuredGenerationRequest, TokenUsage

_FILE_HASH = "c0ffee" * 10 + "abcd"


@pytest.fixture
def two_sessions():
    sessions = []
    for _ in range(2):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        sessions.append(get_session(engine))
    yield sessions
    for session in sessions:
        session.close()


def _rows(session, model) -> list[dict]:
    columns = [
        column.name
        for column in model.__table__.columns
        if column.name != "id" and not isinstance(column.type, DateTime)
    ]
    session.expire_all()
    rows = session.query(model).order_by(model.id).all()
    return [{name: getattr(row, name) for name in columns} for row in rows]


@pytest.fixture
def loguru_messages():
    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]))
    yield messages
    logger.remove(sink_id)


# --- result cache ---------------------------------------------------------------------


def test_extraction_cache_is_the_library_file_cache_with_the_app_key(tmp_path) -> None:
    cache = ExtractionCache(str(tmp_path / "cache"), ttl_hours=2)
    assert isinstance(cache._store, FileResultCache)
    assert isinstance(cache._store, ResultCache)
    assert cache._store.directory == cache.cache_dir == str(tmp_path / "cache")
    assert cache.index_file == str(tmp_path / "cache" / "index.json")
    assert cache.ttl_seconds == 2 * 3600

    key = f"{CACHE_VERSION}_manual_commercial_auto_{_FILE_HASH}"
    assert cache._result_storage_key(_FILE_HASH, "manual_commercial_auto") == key
    cache.save(_FILE_HASH, {"ok": True}, cache_scope="manual_commercial_auto")
    assert (tmp_path / "cache" / f"{key}.json").is_file()
    assert cache._store.get(key) == {"ok": True}
    assert cache.get(_FILE_HASH, "manual_commercial_auto") == {"ok": True}
    assert cache.get(_FILE_HASH) is None


def test_extraction_cache_lines_reach_loguru_with_the_same_text(tmp_path, loguru_messages):
    cache = ExtractionCache(str(tmp_path / "cache"))
    cache.save(_FILE_HASH, {"ok": True})
    cache.get(_FILE_HASH)
    key = cache._result_storage_key(_FILE_HASH, "auto")
    assert f"CACHE SAVED: {key}" in loguru_messages
    assert f"CACHE HIT: {key}" in loguru_messages


# --- usage meter ----------------------------------------------------------------------


class _Client:
    def __init__(self, *, response=None, error: Exception | None = None):
        self.models = MagicMock()
        if error is not None:
            self.models.generate_content.side_effect = error
        else:
            self.models.generate_content.return_value = response


def _response(usage=True):
    usage_metadata = (
        SimpleNamespace(
            prompt_token_count=1100,
            cached_content_token_count=700,
            candidates_token_count=500,
            total_token_count=2300,
        )
        if usage
        else None
    )
    return SimpleNamespace(text='{"ok": true}', usage_metadata=usage_metadata)


def _transport(session, client) -> GeminiTransport:
    return GeminiTransport(
        client=client,
        usage_service=UsageService(session),
        session_factory=lambda: get_session(session.get_bind()),
    )


def _request() -> StructuredGenerationRequest:
    return StructuredGenerationRequest(
        model=EXTRACTION_MODEL,
        prompt="extract",
        response_schema={"type": "OBJECT"},
        request_type="extraction",
        correlation_id="extract_meter",
    )


def _meter(session) -> DatabaseUsageMeter:
    return DatabaseUsageMeter(
        UsageService(session), session_factory=lambda: get_session(session.get_bind())
    )


def _reserve(meter):
    return meter.reserve(
        model=EXTRACTION_MODEL, request_type="extraction", correlation_id="extract_meter"
    )


def test_database_meter_implements_the_protocol(mock_db_session) -> None:
    assert isinstance(_meter(mock_db_session), UsageMeter)


def test_database_meter_settles_a_success_like_the_transport(two_sessions) -> None:
    transport_session, meter_session = two_sessions
    _transport(transport_session, _Client(response=_response())).generate_structured(_request())
    expected = _rows(transport_session, ApiUsage)
    assert [row["status"] for row in expected] == ["success"]

    meter = _meter(meter_session)
    reservation = _reserve(meter)
    assert _rows(meter_session, ApiUsage)[0]["status"] == "reserved"
    meter.settle(
        reservation,
        model=EXTRACTION_MODEL,
        usage=TokenUsage(
            input_tokens=1100, output_tokens=500, cached_input_tokens=700, total_tokens=2300
        ),
        request_type="extraction",
        correlation_id="extract_meter",
        status="success",
        latency_ms=expected[0]["latency_ms"],
    )
    assert _rows(meter_session, ApiUsage) == expected


def test_database_meter_settles_a_failure_like_the_transport(two_sessions) -> None:
    transport_session, meter_session = two_sessions
    error = ValueError("provider refused")
    with pytest.raises(ValueError):
        _transport(transport_session, _Client(error=error)).generate_structured(_request())
    expected = _rows(transport_session, ApiUsage)
    assert [row["status"] for row in expected] == ["failure"]

    meter = _meter(meter_session)
    meter.settle(
        _reserve(meter),
        model=EXTRACTION_MODEL,
        usage=None,
        request_type="extraction",
        correlation_id="extract_meter",
        status="failure",
        error_message=expected[0]["error_message"],
        latency_ms=expected[0]["latency_ms"],
    )
    assert _rows(meter_session, ApiUsage) == expected


def test_database_meter_settles_usage_unavailable_like_the_transport(two_sessions) -> None:
    transport_session, meter_session = two_sessions
    _transport(transport_session, _Client(response=_response(usage=False))).generate_structured(
        _request()
    )
    expected = _rows(transport_session, ApiUsage)
    assert [row["status"] for row in expected] == ["usage_unavailable"]
    assert expected[0]["cost"] > 0

    meter = _meter(meter_session)
    meter.settle(
        _reserve(meter),
        model=EXTRACTION_MODEL,
        usage=None,
        request_type="extraction",
        correlation_id="extract_meter",
        status="usage_unavailable",
        latency_ms=expected[0]["latency_ms"],
    )
    assert _rows(meter_session, ApiUsage) == expected


def test_database_meter_folds_thoughts_tokens_into_api_usage_output_tokens(mock_db_session) -> None:
    meter = _meter(mock_db_session)
    reservation = _reserve(meter)
    meter.settle(
        reservation,
        model=EXTRACTION_MODEL,
        usage=TokenUsage(
            input_tokens=1000,
            output_tokens=200,
            cached_input_tokens=100,
            total_tokens=1700,
            thoughts_tokens=500,
        ),
        request_type="extraction",
        correlation_id="extract_thoughts",
        status="success",
        latency_ms=40,
    )
    row = mock_db_session.query(ApiUsage).filter_by(correlation_id="extract_thoughts").one()
    assert row.output_tokens == 700
    assert row.total_tokens == 1700
    pricing = UsageService.PRICING[EXTRACTION_MODEL]
    expected_cost = 900 * pricing["input"] + 100 * pricing["cached_input"] + 700 * pricing["output"]
    assert row.cost == pytest.approx(expected_cost)


def test_database_meter_refuses_when_the_daily_budget_is_spent(mock_db_session) -> None:
    meter = DatabaseUsageMeter(UsageService(mock_db_session), daily_limit=0.10, reserved_cost=0.05)
    assert meter.daily_limit == 0.10 and meter.reserved_cost == 0.05
    first, second = _reserve(meter), _reserve(meter)
    assert first is not None and second is not None
    assert _reserve(meter) is None
    meter.release(second)
    assert _reserve(meter) is not None


def test_database_meter_defaults_to_the_app_budget_constants(mock_db_session) -> None:
    from core.constants import DEFAULT_DAILY_BUDGET, GEMINI_RESERVED_COST_PER_CALL

    meter = DatabaseUsageMeter(UsageService(mock_db_session))
    assert meter.daily_limit == DEFAULT_DAILY_BUDGET
    assert meter.reserved_cost == GEMINI_RESERVED_COST_PER_CALL


def test_database_meter_pricing_is_the_usage_service_table(mock_db_session) -> None:
    meter = _meter(mock_db_session)
    assert meter.pricing(EXTRACTION_MODEL) is UsageService.PRICING[EXTRACTION_MODEL]
    assert meter.pricing("unknown-model") is UsageService.PRICING["default"]
    service = UsageService(mock_db_session)
    for usage in (TokenUsage(1100, 500, 700, 2300), TokenUsage(10, 3, 40, 13), TokenUsage()):
        expected = service._cost_for(
            EXTRACTION_MODEL,
            usage.input_tokens,
            usage.output_tokens,
            usage.cached_input_tokens,
            "success",
        )
        assert token_cost_usd(meter.pricing(EXTRACTION_MODEL), usage) == pytest.approx(expected)


class _SpySession:
    """Records how the meter ends each accounting session."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_bind(self):
        raise RuntimeError("no bind")

    def rollback(self) -> None:
        self.calls.append("rollback")

    def close(self) -> None:
        self.calls.append("close")


def _spy_service(source_session, *, error: Exception | None = None):
    def call(**_kwargs):
        if error is not None:
            raise error
        return SimpleNamespace(id=7)

    def call_with_id(_reservation_id, **kwargs):
        return call(**kwargs)

    return SimpleNamespace(
        session=source_session,
        reserve_usage=call,
        settle_usage=call_with_id,
        release_usage=call_with_id,
    )


_METER_CALLS = {
    "reserve": lambda meter: _reserve(meter),
    "settle": lambda meter: meter.settle(
        7,
        model=EXTRACTION_MODEL,
        usage=None,
        request_type="extraction",
        correlation_id="extract_meter",
        status="success",
    ),
    "release": lambda meter: meter.release(7),
}


@pytest.mark.parametrize("call", sorted(_METER_CALLS))
def test_database_meter_rolls_back_and_closes_each_accounting_session(call) -> None:
    source = _SpySession()
    opened: list[_SpySession] = []

    def factory() -> _SpySession:
        opened.append(_SpySession())
        return opened[-1]

    meter = DatabaseUsageMeter(_spy_service(source), session_factory=factory)
    _METER_CALLS[call](meter)
    assert len(opened) == 1
    assert opened[0].calls == ["rollback", "close"]
    assert source.calls == []


@pytest.mark.parametrize("call", sorted(_METER_CALLS))
def test_database_meter_rolls_back_closes_and_reraises_when_accounting_fails(call) -> None:
    source = _SpySession()
    opened: list[_SpySession] = []

    def factory() -> _SpySession:
        opened.append(_SpySession())
        return opened[-1]

    error = RuntimeError("accounting failed")
    meter = DatabaseUsageMeter(_spy_service(source, error=error), session_factory=factory)
    with pytest.raises(RuntimeError) as raised:
        _METER_CALLS[call](meter)
    assert raised.value is error
    assert len(opened) == 1
    assert opened[0].calls == ["rollback", "close"]
    assert source.calls == []


@pytest.mark.parametrize("fails", [False, True])
def test_database_meter_rolls_back_but_never_closes_the_source_session(fails) -> None:
    source = _SpySession()
    error = RuntimeError("accounting failed") if fails else None
    meter = DatabaseUsageMeter(_spy_service(source, error=error))
    if fails:
        with pytest.raises(RuntimeError):
            _reserve(meter)
    else:
        assert _reserve(meter) == 7
    assert source.calls == ["rollback"]


# --- run observer ---------------------------------------------------------------------


def _pipeline(session) -> ExtractionPipeline:
    pipeline = object.__new__(ExtractionPipeline)
    pipeline.session = session
    pipeline._reraise = (SoftTimeLimitExceeded,)
    pipeline._observer = DatabaseRunObserver(session)
    pipeline._provider = SimpleNamespace(retries_for=lambda correlation_id: 2)
    return pipeline


def _ctx(correlation_id: str) -> ExtractionContext:
    ctx = ExtractionContext(
        file_bytes=b"",
        file_hash=_FILE_HASH,
        user_selected_policy_type="commercial_auto",
        correlation_id=correlation_id,
    )
    ctx.classification = {"policy_type": "commercial_auto", "document_type": "policy"}
    return ctx


def _info(correlation_id: str, actor_ref: str | None = None) -> RunInfo:
    return RunInfo(
        correlation_id=correlation_id,
        file_sha256=_FILE_HASH,
        user_product="commercial_auto",
        user_document_type=None,
        contract_fingerprint="75db43f33b818935",
        actor_ref=actor_ref,
    )


def _start_pipeline_run(pipeline, ctx, actor_user_id=None) -> None:
    run = pipeline._observer.run_service.start_pipeline_run(
        correlation_id=ctx.correlation_id,
        document_sha256=ctx.file_hash,
        requested_policy_type=ctx.user_selected_policy_type,
        actor_user_id=actor_user_id,
    )
    ctx.extraction_run_id = run.id
    ctx.run_handle = DatabaseRun(run.id, ctx.correlation_id)


_STEP_METADATA = {"source": "auto", "count": 3, "not_whitelisted": "dropped"}


def test_database_observer_implements_the_protocol(mock_db_session) -> None:
    assert isinstance(DatabaseRunObserver(mock_db_session), RunObserver)


def test_database_observer_records_a_finished_run_like_the_pipeline(two_sessions) -> None:
    pipeline_session, observer_session = two_sessions
    pipeline = _pipeline(pipeline_session)
    ctx = _ctx("extract_finish")
    _start_pipeline_run(pipeline, ctx)
    pipeline._record_run_step(ctx, "validated", "success")
    pipeline._record_run_step(ctx, "cache_lookup", "miss", metadata=_STEP_METADATA, duration_ms=4)
    finished = {}
    original_finish = pipeline._observer.run_service.finish_pipeline_run

    def spy(run_id, outcome, usage, *, result_summary=None):
        finished.update(outcome=outcome, usage=usage, summary=result_summary)
        return original_finish(run_id, outcome, usage, result_summary=result_summary)

    pipeline._observer.run_service.finish_pipeline_run = spy
    pipeline._finish_run(
        ctx,
        "success",
        {"source": "gemini", "duration_ms": 120},
        extraction_goal="policy",
        routing_source="user",
        final_result={"extraction_audit": {"rejected_coverages": [{}]}},
    )

    observer = DatabaseRunObserver(observer_session)
    run = observer.run_started(_info("extract_finish"))
    assert isinstance(run, DatabaseRun)
    observer.step(run, "validated", "success")
    observer.step(run, "cache_lookup", "miss", metadata=_STEP_METADATA, duration_ms=4)
    observer.run_finished(
        run, finished["outcome"], usage=finished["usage"], summary=finished["summary"]
    )

    assert observer.run_reference(run) == run.run_id
    assert run.run_id == ctx.extraction_run_id
    expected = _rows(pipeline_session, ExtractionRun)
    assert expected[0]["status"] == "success"
    assert _rows(observer_session, ExtractionRun) == expected


def test_database_observer_records_a_failed_run_like_the_pipeline(two_sessions) -> None:
    pipeline_session, observer_session = two_sessions
    pipeline = _pipeline(pipeline_session)
    ctx = _ctx("extract_fail")
    _start_pipeline_run(pipeline, ctx, actor_user_id=None)
    failed = {}
    original_fail = pipeline._observer.run_service.fail_pipeline_run

    def spy(run_id, error_class, usage=None):
        failed.update(error_class=error_class, usage=usage)
        return original_fail(run_id, error_class, usage)

    pipeline._observer.run_service.fail_pipeline_run = spy
    pipeline._fail_run(ctx, "parse_error", {"source": "gemini"})

    observer = DatabaseRunObserver(observer_session)
    run = observer.run_started(_info("extract_fail"))
    observer.run_failed(run, failed["error_class"], failed["usage"])

    expected = _rows(pipeline_session, ExtractionRun)
    assert expected[0]["status"] == "failed"
    assert expected[0]["retry_count"] == 2
    assert expected[0]["quality_flags_json"]["run_identity"]["retry_count"] == 2
    assert expected[0]["quality_flags_json"]["run_identity"]["cache_version"] == CACHE_VERSION
    assert _rows(observer_session, ExtractionRun) == expected


def test_database_observer_passes_the_actor_as_the_run_owner(mock_db_session) -> None:
    from core.database import AppUser

    user = AppUser(email="synthetic-user@example.test")
    mock_db_session.add(user)
    mock_db_session.commit()
    observer = DatabaseRunObserver(mock_db_session)
    run = observer.run_started(_info("extract_actor", actor_ref=str(user.id)))
    assert mock_db_session.get(ExtractionRun, run.run_id).actor_user_id == user.id


def test_database_observer_events_match_persist_event(two_sessions) -> None:
    pipeline_session, observer_session = two_sessions
    metadata = {"file_hash": _FILE_HASH[:12], "page_count": 2, "mode": "manual"}
    persist_event(
        pipeline_session,
        "extraction_started",
        category="extraction",
        correlation_id="extract_event",
        status="started",
        metadata=metadata,
    )
    persist_event(
        pipeline_session,
        "extraction_failed",
        category="extraction",
        correlation_id="extract_event",
        status="parse_error",
        duration_ms=42,
        level="warning",
        message="Extraction Error: ValueError",
        metadata=metadata,
    )

    observer = DatabaseRunObserver(observer_session)
    run = observer.run_started(_info("extract_event"))
    observer.event(run, "extraction_started", status="started", metadata=metadata)
    observer.event(
        run,
        "extraction_failed",
        status="parse_error",
        level="warning",
        duration_ms=42,
        metadata=metadata,
        message="Extraction Error: ValueError",
    )
    assert _rows(observer_session, AppEvent) == _rows(pipeline_session, AppEvent)


def test_database_observer_survives_an_unavailable_run_store(loguru_messages) -> None:
    session = MagicMock()
    service = MagicMock()
    service.start_pipeline_run.side_effect = RuntimeError("database is down")
    observer = DatabaseRunObserver(session, run_service=service)

    run = observer.run_started(_info("extract_down"))
    assert run == DatabaseRun(run_id=None, correlation_id="extract_down")
    assert observer.run_reference(run) is None
    session.rollback.assert_called_once()
    assert "Extraction run persistence unavailable: RuntimeError" in loguru_messages

    # Without a run row, steps and the run's end are skipped.
    observer.step(run, "validated", "success")
    observer.run_finished(run, "success", usage={}, summary={})
    observer.run_failed(run, "parse_error", None)
    service.record_pipeline_step.assert_not_called()
    service.finish_pipeline_run.assert_not_called()
    service.fail_pipeline_run.assert_not_called()


@pytest.mark.parametrize(
    ("call", "warning"),
    [
        (lambda o, r: o.step(r, "validated", "success"), "Extraction run step unavailable"),
        (
            lambda o, r: o.run_finished(r, "success", usage={}, summary={}),
            "Extraction run finish unavailable",
        ),
        (
            lambda o, r: o.run_failed(r, "parse_error", None),
            "Extraction run failure persistence unavailable",
        ),
    ],
)
def test_database_observer_write_failures_roll_back_and_warn(
    call, warning, loguru_messages
) -> None:
    session = MagicMock()
    service = MagicMock()
    service.record_pipeline_step.side_effect = RuntimeError("write failed")
    observer = DatabaseRunObserver(session, run_service=service)
    call(observer, DatabaseRun(run_id=5, correlation_id="extract_write"))
    session.rollback.assert_called_once()
    assert f"{warning}: RuntimeError" in loguru_messages


@pytest.mark.parametrize(
    "call",
    [
        lambda o, r: o.run_started(_info("extract_soft")),
        lambda o, r: o.step(r, "validated", "success"),
        lambda o, r: o.run_finished(r, "success", usage={}, summary={}),
        lambda o, r: o.run_failed(r, "parse_error", None),
    ],
)
def test_database_observer_never_swallows_the_soft_time_limit(call) -> None:
    session = MagicMock()
    service = MagicMock()
    service.start_pipeline_run.side_effect = SoftTimeLimitExceeded()
    service.record_pipeline_step.side_effect = SoftTimeLimitExceeded()
    observer = DatabaseRunObserver(session, run_service=service)
    with pytest.raises(SoftTimeLimitExceeded):
        call(observer, DatabaseRun(run_id=5, correlation_id="extract_soft"))
    session.rollback.assert_not_called()
