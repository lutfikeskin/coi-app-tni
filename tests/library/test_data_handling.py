"""The library's data-handling promises, proved by running it (Milestone 5).

1. No network: with every socket connection refused in this process, the demo and
   each shipped replay fixture still run, because the only thing that would talk to
   the network is the provider, and these runs use ``ReplayProvider``.
2. No sensitive values in logs or observer events: the replay fixtures are run with
   sentinel policy numbers, a VIN, a name and an address, and no sentinel appears in
   any record of the ``policyextract`` logger at DEBUG level or in any argument a
   recording ``RunObserver`` receives.
3. No disk writes by default: with no result cache, a run leaves its working
   directory, home directory and temporary directory empty.

The tests need only the library, so they also run in the isolated wheel check.
"""

from __future__ import annotations

import logging
import socket
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from policyextract.api import Extractor
from policyextract.testing import (
    REPLAY_FIXTURE_NAMES,
    ReplayProvider,
    build_text_pdf,
    demo_extraction,
    replay_fixture,
)

# Sentinel values that must never leave the result: the plan's list, plus a second
# policy number so every fixture carries one.
SENTINELS = {
    "CA-0000001": "SENTINEL-PN-7731",
    "PA-0000001": "SENTINEL-PN-7732",
    "Example Trucking LLC": "Sentinel Insured LLC",
    "Pat Example": "Sentinel Insured LLC",
    "100 Example Street": "77 Sentinel Way",
}
# The public example VIN the fixtures already use is a sentinel as it is.
SENTINEL_VIN = "1HGCM82633A004352"
SENTINEL_STRINGS = (*sorted(set(SENTINELS.values())), SENTINEL_VIN)


def _with_sentinels(text: str) -> str:
    for original, sentinel in SENTINELS.items():
        text = text.replace(original, sentinel)
    return text


@dataclass
class _Run:
    name: str
    pdf: bytes
    responses: dict[str, list[str]]
    product: str
    document_type: str


def _fixture_run(name: str, *, sentinels: bool) -> _Run:
    fixture = replay_fixture(name)
    lines = list(fixture.pdf_lines)
    response = fixture.response_text
    if sentinels:
        lines = [_with_sentinels(line) for line in lines]
        response = _with_sentinels(response)
    return _Run(
        name=name,
        pdf=build_text_pdf(lines),
        responses={fixture.request_type: [response]},
        product=fixture.product,
        document_type=fixture.document_type,
    )


@dataclass
class RecordingObserver:
    """A ``RunObserver`` that keeps the text of every argument it receives."""

    seen: list[str] = field(default_factory=list)

    def _keep(self, *values: Any) -> None:
        self.seen.extend(repr(value) for value in values)

    def run_started(self, info: Any) -> object:
        self._keep(info)
        return object()

    def run_reference(self, run: object) -> int | str | None:
        return None

    def step(self, run: object, name: str, status: str, **kwargs: Any) -> None:
        self._keep(name, status, kwargs)

    def event(self, run: object, name: str, **kwargs: Any) -> None:
        self._keep(name, kwargs)

    def run_finished(self, run: object, outcome: str, **kwargs: Any) -> None:
        self._keep(outcome, kwargs)

    def run_failed(self, run: object, error_class: str, usage: Any) -> None:
        self._keep(error_class, usage)


def _extract(run: _Run, *, observer: RecordingObserver | None = None):
    provider = ReplayProvider(run.responses)
    result = Extractor(provider, observer=observer).extract(
        run.pdf, product=run.product, document_type=run.document_type
    )
    assert not provider.unexpected, (run.name, provider.unexpected)
    assert not provider.unused_responses(), (run.name, provider.unused_responses())
    return result


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse every outbound connection and name resolution in this process."""
    attempts: list[str] = []

    def refuse(*args: Any, **kwargs: Any):
        attempts.append(repr(args[1:] if args else kwargs))
        raise OSError("network access is not allowed in this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    return attempts


def test_runs_need_no_network_except_the_provider(no_network: list[str]) -> None:
    assert demo_extraction().startswith("disposition=")
    for name in REPLAY_FIXTURE_NAMES:
        result = _extract(_fixture_run(name, sentinels=False))
        assert result.payload, name
    assert no_network == []


def test_the_network_guard_refuses_a_connection(no_network: list[str]) -> None:
    with pytest.raises(OSError, match="not allowed"):
        socket.create_connection(("127.0.0.1", 9))
    assert len(no_network) == 1


@pytest.mark.parametrize("name", REPLAY_FIXTURE_NAMES)
def test_sentinel_values_reach_the_result_but_no_log_or_event(
    name: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="policyextract")
    observer = RecordingObserver()

    result = _extract(_fixture_run(name, sentinels=True), observer=observer)

    # The sentinels are really in play: the result carries at least one of them.
    payload_text = repr(result.payload)
    assert any(sentinel in payload_text for sentinel in SENTINEL_STRINGS), name

    records = [
        record
        for record in caplog.records
        if record.name == "policyextract" or record.name.startswith("policyextract.")
    ]
    assert records, "the run logged nothing, so the log check proves nothing"
    log_text = "\n".join(
        f"{record.getMessage()} {record.exc_text or ''} {record.__dict__!r}" for record in records
    )
    assert observer.seen, "the observer saw nothing, so the event check proves nothing"
    event_text = "\n".join(observer.seen)
    for sentinel in SENTINEL_STRINGS:
        assert sentinel not in log_text, f"{name}: {sentinel!r} reached a log record"
        assert sentinel not in event_text, f"{name}: {sentinel!r} reached the observer"


def test_the_sentinel_check_sees_a_leaked_value(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="policyextract")
    logging.getLogger("policyextract").debug("leak %s", SENTINELS["CA-0000001"])
    assert any(SENTINELS["CA-0000001"] in record.getMessage() for record in caplog.records)


def test_a_run_without_a_cache_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched = {name: tmp_path / name for name in ("cwd", "home", "tmp")}
    for directory in watched.values():
        directory.mkdir()
    monkeypatch.chdir(watched["cwd"])
    monkeypatch.setenv("HOME", str(watched["home"]))
    monkeypatch.setenv("USERPROFILE", str(watched["home"]))
    for key in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(key, str(watched["tmp"]))
    monkeypatch.setattr(tempfile, "tempdir", str(watched["tmp"]))

    demo_extraction()
    for name in REPLAY_FIXTURE_NAMES:
        _extract(_fixture_run(name, sentinels=False))

    written = {
        label: sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*"))
        for label, directory in watched.items()
    }
    assert written == {"cwd": [], "home": [], "tmp": []}
