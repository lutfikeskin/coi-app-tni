"""Inbox triage (shadow mode): settings, adapters, the poll pipeline and reviews.

Every provider is a fake: no Gmail, Jev or Gemini calls.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta

import pytest

from core.application.authorization import UserRole
from core.application.errors import ApplicationValidationError, ForbiddenError
from core.application.inbox_triage import InboxTriageReviewService, InboxTriageService
from core.application.inbox_triage.contracts import (
    ExtractionResult,
    GateResult,
    InboxMessage,
    InboxProviderError,
    RequestDetails,
)
from core.application.inbox_triage.settings import InboxTriageSettings
from core.database import ApiUsage
from core.inbox_triage_models import InboxTriageMessage
from integrations.inbox_triage.gmail_reader import inbox_query, parse_message
from integrations.inbox_triage.jev import QUESTIONS, STATE_MAX_CHARS, JevGate, parse_answers
from tests.agent_support import (
    add_user,
    context_for,
    make_engine,
    seed_policies,
    unit_of_work_factory,
)

MAILBOX = "sales@example.com"


def _settings(**overrides) -> InboxTriageSettings:
    values = {"enabled": True, "mailbox": MAILBOX, "jev_api_key": "test-key"}
    values.update(overrides)
    return InboxTriageSettings(**values)


def _message(
    message_id: str, subject: str = "COI request", body: str = "Please send a COI"
) -> InboxMessage:
    return InboxMessage(
        message_id=message_id,
        thread_id=f"t-{message_id}",
        received_at=datetime.utcnow() - timedelta(minutes=5),
        sender="broker@example.com",
        subject=subject,
        body=body,
    )


class FakeReader:
    def __init__(self, messages: dict[str, InboxMessage], failing: set[str] = frozenset()):
        self.messages = messages
        self.failing = set(failing)
        self.fetched: list[str] = []

    def list_message_ids(self, *, lookback_days: int, limit: int) -> list[str]:
        return list(self.messages)[:limit]

    def get_message(self, message_id: str) -> InboxMessage:
        self.fetched.append(message_id)
        if message_id in self.failing:
            raise InboxProviderError("gmail_get_failed")
        return self.messages[message_id]


class FakeStore:
    def __init__(self, error: str = ""):
        self.error = error
        self.polls: list[str] = []

    def __call__(self, session):
        return self

    def access_credentials(self, mailbox: str) -> dict:
        if self.error:
            raise InboxProviderError(self.error)
        return {"token": "access"}

    def record_poll(self, mailbox: str, status: str) -> None:
        self.polls.append(status)


class FakeGate:
    def __init__(self, scores: dict[str, float]):
        self.scores = scores
        self.calls: list[str] = []

    def assess(self, message: InboxMessage) -> GateResult:
        self.calls.append(message.message_id)
        if self.scores.get(message.message_id) is None:
            raise InboxProviderError("jev_timeout")
        return GateResult(
            coi_probability=self.scores[message.message_id],
            endorsement_probability=0.1,
            urgency_level=1,
            input_tokens=120,
        )


class FakeExtractor:
    def __init__(self, details: RequestDetails | None = None, *, is_coi: bool = True):
        self.details = details or RequestDetails(
            insured_company="Rebber United Group LLC",
            policy_number="9300217157",
            holder_name="Acme Logistics",
            interest_type="certificate_holder",
        )
        self.is_coi = is_coi
        self.calls: list[str] = []

    def extract(self, message: InboxMessage) -> ExtractionResult:
        self.calls.append(message.message_id)
        return ExtractionResult(
            details=self.details,
            is_coi_request=self.is_coi,
            is_endorsement_request=False,
            model="gemini-test",
            input_tokens=400,
            output_tokens=60,
        )


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(tmp_path)
    seed_policies(engine)
    return engine


def _service(engine, *, reader, gate=None, extractor=None, store=None, settings=None):
    return InboxTriageService(
        unit_of_work=unit_of_work_factory(engine),
        settings=settings or _settings(),
        credential_store=store if store is not None else FakeStore(),
        reader_factory=lambda credentials: reader,
        gate=gate,
        extractor=extractor if extractor is not None else FakeExtractor(),
    )


def _rows(engine) -> dict[str, InboxTriageMessage]:
    with unit_of_work_factory(engine)() as uow:
        rows = uow.session.query(InboxTriageMessage).all()
        uow.session.expunge_all()
    return {row.gmail_message_id: row for row in rows}


# Settings ----------------------------------------------------------------


def test_settings_are_off_by_default_and_validated():
    assert InboxTriageSettings.from_env({}).enabled is False
    assert InboxTriageSettings.from_env({}).gate_name == "gemini"
    enabled = InboxTriageSettings.from_env(
        {
            "INBOX_TRIAGE_ENABLED": "true",
            "INBOX_TRIAGE_MAILBOX": " Sales@Example.com ",
            "JEV_API_KEY": "k",
        }
    )
    assert enabled.mailbox == "sales@example.com"
    assert enabled.gate_name == "jev"
    for env in (
        {"INBOX_TRIAGE_ENABLED": "yes"},
        {"INBOX_TRIAGE_ENABLED": "true"},
        {"INBOX_TRIAGE_ACCEPT_THRESHOLD": "0.3", "INBOX_TRIAGE_REVIEW_THRESHOLD": "0.5"},
        {"INBOX_TRIAGE_ACCEPT_THRESHOLD": "1.5"},
        {"INBOX_TRIAGE_POLL_MINUTES": "0"},
        {"JEV_BASE_URL": "http://api.typesafe.ai/v1"},
    ):
        with pytest.raises(ValueError):
            InboxTriageSettings.from_env(env)


# Adapters ----------------------------------------------------------------


def test_jev_answers_are_clamped_and_missing_coi_answer_is_rejected():
    result = parse_answers(
        {
            "answers": {
                "is_coi_request": {"noul": 1.3},
                "is_endorsement_request": {"noul": 0.2},
                "is_automated": {"noul": "high"},
                "urgency": {"score": 2.6},
            },
            "usage": {"input_tokens": 88},
        }
    )
    assert result.coi_probability == 1.0
    assert result.endorsement_probability == 0.2
    assert result.automated_probability is None
    assert result.urgency_level == 2
    assert result.input_tokens == 88
    for payload in ({}, {"answers": {}}, {"answers": {"is_coi_request": {"noul": True}}}):
        with pytest.raises(InboxProviderError) as exc:
            parse_answers(payload)
        assert exc.value.code == "jev_bad_response"


def test_jev_request_shape_and_http_errors():
    class Response:
        def __init__(self, status, payload=None):
            self.status_code = status
            self.payload = payload

        def json(self):
            return self.payload

    class Http:
        def __init__(self, response):
            self.response = response
            self.sent = None

        def post(self, url, **kwargs):
            self.sent = (url, kwargs)
            return self.response

    http = Http(Response(200, {"answers": {"is_coi_request": {"noul": 0.9}}}))
    gate = JevGate(api_key="k", base_url="https://jev.test/v1", model="jev-latest", http=http)
    assert gate.assess(_message("m1", body="x" * 9000)).coi_probability == 0.9
    url, kwargs = http.sent
    assert url == "https://jev.test/v1/systemone"
    assert kwargs["headers"]["Authorization"] == "Bearer k"
    assert kwargs["json"]["model"] == "jev-latest"
    assert kwargs["json"]["questions"] == QUESTIONS
    assert len(kwargs["json"]["state"]) <= STATE_MAX_CHARS
    for status, code in (
        (429, "jev_rate_limited"),
        (401, "jev_unauthorized"),
        (500, "jev_http_500"),
    ):
        failing = JevGate(
            api_key="k", base_url="https://jev.test/v1", model="m", http=Http(Response(status))
        )
        with pytest.raises(InboxProviderError) as exc:
            failing.assess(_message("m1"))
        assert exc.value.code == code


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_gmail_message_parsing_prefers_plain_text_and_skips_attachments():
    payload = {
        "id": "abc",
        "threadId": "thr",
        "internalDate": "1760000000000",
        "payload": {
            "headers": [
                {"name": "From", "value": "Jane Broker <Jane@Broker.example>"},
                {"name": "Subject", "value": "  COI   needed\r\n today "},
            ],
            "parts": [
                {
                    "mimeType": "application/pdf",
                    "filename": "old-coi.pdf",
                    "body": {"data": _b64("PDF")},
                },
                {"mimeType": "text/html", "body": {"data": _b64("<p>Hello <b>html</b></p>")}},
                {"mimeType": "text/plain", "body": {"data": _b64("Please send a COI.")}},
            ],
        },
    }
    message = parse_message(payload)
    assert message.message_id == "abc" and message.thread_id == "thr"
    assert message.sender == "jane@broker.example"
    assert message.subject == "COI needed today"
    assert message.body == "Please send a COI."
    assert message.received_at.tzinfo is None

    html_only = {
        **payload,
        "payload": {**payload["payload"], "parts": payload["payload"]["parts"][:2]},
    }
    assert parse_message(html_only).body == "Hello html"
    assert inbox_query(2) == "in:inbox -from:me newer_than:2d"


# Pipeline ----------------------------------------------------------------


def test_poll_classifies_extracts_matches_and_is_idempotent(engine):
    reader = FakeReader(
        {"m-coi": _message("m-coi"), "m-maybe": _message("m-maybe"), "m-no": _message("m-no")}
    )
    gate = FakeGate({"m-coi": 0.95, "m-maybe": 0.5, "m-no": 0.05})
    extractor = FakeExtractor()
    store = FakeStore()
    service = _service(engine, reader=reader, gate=gate, extractor=extractor, store=store)

    result = service.poll_once()
    assert (result.status, result.checked, result.coi, result.review, result.failed) == (
        "done",
        3,
        1,
        1,
        0,
    )
    assert sorted(extractor.calls) == ["m-coi", "m-maybe"]  # Jev's "no" never reaches Gemini
    assert store.polls == ["done"]

    rows = _rows(engine)
    coi = rows["m-coi"]
    assert (coi.status, coi.decision, coi.classifier) == ("done", "coi", "jev")
    assert coi.match_status == "policy_number"
    assert coi.matched_policy_id is not None
    assert coi.details["holder_name"] == "Acme Logistics"
    assert coi.precheck["policy_status"] == "active"
    assert "expires_soon" in coi.precheck["flags"]
    assert "new_holder" in coi.precheck["flags"]
    assert coi.gate_input_tokens == 120 and coi.extract_input_tokens == 400
    assert rows["m-maybe"].decision == "review"
    no = rows["m-no"]
    assert (no.decision, no.details, no.matched_policy_id) == ("not_coi", None, None)

    with unit_of_work_factory(engine)() as uow:
        assert uow.session.query(ApiUsage).filter_by(request_type="inbox_triage").count() == 2

    again = service.poll_once()
    assert (again.checked, again.coi) == (0, 0)
    assert len(gate.calls) == 3


def test_gemini_classifies_when_jev_is_not_configured(engine):
    reader = FakeReader({"a": _message("a"), "b": _message("b")})

    class SplitExtractor(FakeExtractor):
        def extract(self, message):
            self.is_coi = message.message_id == "a"
            return super().extract(message)

    service = _service(
        engine,
        reader=reader,
        gate=None,
        extractor=SplitExtractor(),
        settings=_settings(jev_api_key=""),
    )
    result = service.poll_once()
    assert (result.coi, result.checked) == (1, 2)
    rows = _rows(engine)
    assert (rows["a"].classifier, rows["a"].decision, rows["a"].coi_probability) == (
        "gemini",
        "coi",
        1.0,
    )
    assert rows["b"].decision == "not_coi"
    assert rows["b"].gate_input_tokens is None


def test_failures_are_recorded_and_retried_until_the_attempt_limit(engine):
    reader = FakeReader({"bad": _message("bad"), "good": _message("good")}, failing={"gone"})
    gate = FakeGate({"good": 0.9, "bad": None})
    service = _service(engine, reader=reader, gate=gate, settings=_settings(max_attempts=2))

    first = service.poll_once()
    assert (first.failed, first.coi) == (1, 1)
    bad = _rows(engine)["bad"]
    assert (bad.status, bad.error_code, bad.attempts) == ("failed", "jev_timeout", 1)

    second = service.poll_once()
    assert second.failed == 1
    assert _rows(engine)["bad"].attempts == 2
    third = service.poll_once()
    assert third.failed == 0 and gate.calls.count("bad") == 2
    assert _rows(engine)["bad"].status == "failed"


def test_a_failing_match_does_not_stop_the_run(engine, monkeypatch):
    from core.application.inbox_triage import service as service_module

    def broken_match(session, details):
        raise RuntimeError("boom")

    monkeypatch.setattr(service_module, "match_policy", broken_match)
    reader = FakeReader({"a": _message("a"), "b": _message("b")})
    result = _service(engine, reader=reader, gate=FakeGate({"a": 0.9, "b": 0.1})).poll_once()
    assert (result.failed, result.checked) == (1, 1)
    rows = _rows(engine)
    assert (rows["a"].status, rows["a"].error_code) == ("failed", "finish_failed")
    assert rows["b"].status == "done"


def test_disabled_unconfigured_and_disconnected_runs_do_nothing(engine):
    reader = FakeReader({"a": _message("a")})
    assert (
        _service(engine, reader=reader, settings=_settings(enabled=False)).poll_once().status
        == "disabled"
    )
    unconfigured = InboxTriageService(
        unit_of_work=unit_of_work_factory(engine),
        settings=_settings(),
        credential_store=None,
        reader_factory=lambda credentials: reader,
        gate=None,
        extractor=FakeExtractor(),
    )
    assert unconfigured.poll_once().status == "not_configured"
    store = FakeStore(error="mailbox_not_connected")
    result = _service(engine, reader=reader, store=store).poll_once()
    assert (result.status, result.error_code) == ("not_connected", "mailbox_not_connected")
    assert store.polls == ["not_connected"]
    assert reader.fetched == []
    assert _rows(engine) == {}


def test_name_match_and_ambiguous_and_missing_details(engine):
    from core.application.inbox_triage.matching import match_policy

    with unit_of_work_factory(engine)() as uow:
        by_name = match_policy(uow.session, RequestDetails(insured_name="Delta Freight"))
        assert by_name.status == "name" and by_name.policy is not None
        assert match_policy(uow.session, RequestDetails(holder_name="Acme")).status == "no_details"
        assert (
            match_policy(uow.session, RequestDetails(insured_company="Nobody Trucking Co")).status
            == "not_found"
        )


def test_purge_removes_rows_past_retention(engine):
    service = _service(engine, reader=FakeReader({}), settings=_settings(retention_days=7))
    with unit_of_work_factory(engine)() as uow:
        for message_id, age in (("old", 8), ("new", 1)):
            uow.session.add(
                InboxTriageMessage(
                    tenant_id=1,
                    mailbox_email=MAILBOX,
                    gmail_message_id=message_id,
                    gmail_thread_id="t",
                    received_at=datetime.utcnow() - timedelta(days=age),
                    status="done",
                    attempts=1,
                    candidate_count=0,
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
        uow.commit()
    assert service.purge_expired() == 1
    assert set(_rows(engine)) == {"new"}


# Review ------------------------------------------------------------------


def test_review_verdicts_and_metrics(engine, tmp_path):
    reader = FakeReader({"coi": _message("coi"), "maybe": _message("maybe"), "no": _message("no")})
    _service(
        engine, reader=reader, gate=FakeGate({"coi": 0.95, "maybe": 0.5, "no": 0.05})
    ).poll_once()
    rows = _rows(engine)
    admin_id = add_user(engine)
    context = context_for(admin_id)

    with unit_of_work_factory(engine)() as uow:
        review = InboxTriageReviewService(uow.session, context, mailbox=MAILBOX)
        listed, has_more = review.list("requests")
        assert {row.gmail_message_id for row in listed} == {"coi", "maybe"} and has_more is False
        assert review.policies_for(listed)

        with pytest.raises(ApplicationValidationError):
            review.record_verdict(rows["coi"].id, field="details_ok", value="yes")
        review.record_verdict(rows["coi"].id, field="is_coi", value="yes")
        review.record_verdict(rows["coi"].id, field="details_ok", value="no")
        review.record_verdict(rows["maybe"].id, field="is_coi", value="no")
        review.record_verdict(rows["no"].id, field="is_coi", value="yes")  # a miss
        with pytest.raises(ApplicationValidationError):
            review.record_verdict(rows["coi"].id, field="is_coi", value="maybe")
        uow.commit()

    with unit_of_work_factory(engine)() as uow:
        review = InboxTriageReviewService(uow.session, context, mailbox=MAILBOX)
        assert {row.gmail_message_id for row in review.list("unreviewed")[0]} == set()
        metrics = review.metrics(days=7)
        assert (metrics.checked, metrics.coi, metrics.review, metrics.reviewed) == (3, 1, 1, 3)
        assert metrics.precision == 1.0
        assert metrics.recall == 0.5
        assert metrics.details_ok_rate == 0.0

        review.record_verdict(rows["coi"].id, field="is_coi", value="clear")
        cleared = review.get(rows["coi"].id)
        assert cleared.review_is_coi is None and cleared.review_details_ok is None
        assert cleared.reviewed_by_user_id is None

    operator = context_for(
        add_user(engine, email="op@example.com", role="operator"), role=UserRole.OPERATOR
    )
    with unit_of_work_factory(engine)() as uow, pytest.raises(ForbiddenError):
        InboxTriageReviewService(uow.session, operator, mailbox=MAILBOX)


def test_beat_schedules_the_inbox_poll():
    from worker.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["inbox-triage-poll"]
    assert entry["task"] == "inbox.triage_poll"
    assert entry["schedule"] == 300
