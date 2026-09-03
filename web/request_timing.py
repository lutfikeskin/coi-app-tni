"""Request-local application and SQL timing for response diagnostics."""

from __future__ import annotations

import time
from contextvars import ContextVar, Token
from dataclasses import dataclass
from threading import Lock
from weakref import WeakSet

from sqlalchemy import event
from sqlalchemy.engine import Engine


@dataclass
class RequestTiming:
    query_count: int = 0
    database_ms: float = 0.0


_CURRENT_TIMING: ContextVar[RequestTiming | None] = ContextVar(
    "web_request_timing",
    default=None,
)
_INSTRUMENTED_ENGINES: WeakSet[Engine] = WeakSet()
_INSTRUMENTATION_LOCK = Lock()
_QUERY_TIMER_KEY = "web_request_query_started"


def begin_request_timing() -> tuple[RequestTiming, Token]:
    timing = RequestTiming()
    return timing, _CURRENT_TIMING.set(timing)


def end_request_timing(token: Token) -> None:
    _CURRENT_TIMING.reset(token)


def _before_cursor_execute(conn, _cursor, _statement, _parameters, _context, _executemany):
    conn.info.setdefault(_QUERY_TIMER_KEY, []).append(time.perf_counter())


def _record_query(conn) -> None:
    if conn is None:
        return
    starts = conn.info.get(_QUERY_TIMER_KEY)
    if not starts:
        return
    started = starts.pop()
    timing = _CURRENT_TIMING.get()
    if timing is not None:
        timing.query_count += 1
        timing.database_ms += (time.perf_counter() - started) * 1000


def _after_cursor_execute(conn, _cursor, _statement, _parameters, _context, _executemany):
    _record_query(conn)


def _handle_error(exception_context) -> None:
    _record_query(exception_context.connection)


def install_engine_query_timing(engine: Engine) -> None:
    """Install SQLAlchemy listeners once for an engine."""
    with _INSTRUMENTATION_LOCK:
        if engine in _INSTRUMENTED_ENGINES:
            return
        event.listen(engine, "before_cursor_execute", _before_cursor_execute)
        event.listen(engine, "after_cursor_execute", _after_cursor_execute)
        event.listen(engine, "handle_error", _handle_error)
        _INSTRUMENTED_ENGINES.add(engine)
