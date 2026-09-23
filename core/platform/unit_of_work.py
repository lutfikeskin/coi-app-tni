"""Explicit SQLAlchemy transaction ownership for HTTP requests and workers."""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType
from typing import Self

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from core.database import get_session

SessionFactory = Callable[[Engine], Session]
PostCommitCallback = Callable[[], None]
_POST_COMMIT_CALLBACKS_KEY = "unit_of_work_post_commit_callbacks"


def register_post_commit_callback(
    session: Session,
    callback: PostCommitCallback,
) -> None:
    """Run an external side effect only after the owning UoW commits."""
    callbacks = session.info.setdefault(_POST_COMMIT_CALLBACKS_KEY, [])
    callbacks.append(callback)


class UnitOfWork:
    """Own one SQLAlchemy session and require explicit commit for writes.

    Compatibility callers continue to use ``AppRuntime.session_scope``.
    New HTTP and worker use cases should enter this context, call services with
    ``uow.session``, and call ``uow.commit()`` only after the complete use case
    succeeds. Leaving the context without committing rolls back any pending
    changes, which keeps read requests and abandoned writes safe by default.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        session_factory: SessionFactory = get_session,
    ) -> None:
        self._engine = engine
        self._session_factory = session_factory
        self._session: Session | None = None
        self._committed = False

    @property
    def session(self) -> Session:
        """Return the active session or fail outside the context."""

        if self._session is None:
            raise RuntimeError("UnitOfWork is not active")
        return self._session

    @property
    def committed(self) -> bool:
        return self._committed

    def __enter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("UnitOfWork is already active")
        self._session = self._session_factory(self._engine)
        self._committed = False
        return self

    def commit(self) -> None:
        """Commit the complete use case transaction."""

        self.session.commit()
        self._committed = True
        callbacks = self.session.info.pop(_POST_COMMIT_CALLBACKS_KEY, [])
        for callback in callbacks:
            callback()

    def rollback(self) -> None:
        """Roll back pending work while keeping the context usable."""

        self.session.rollback()
        self.session.info.pop(_POST_COMMIT_CALLBACKS_KEY, None)
        self._committed = False

    def close(self) -> None:
        """Close the session and make this unit inactive."""

        if self._session is None:
            return
        self._session.close()
        self._session = None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        try:
            if exc_type is not None or not self._committed:
                self.rollback()
        finally:
            self.close()
        return False
