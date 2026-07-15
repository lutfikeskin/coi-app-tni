"""Dispatchers that publish UUID-only job execution work."""

from __future__ import annotations

from typing import Protocol

from core.application.job_operations import JobOperationsService
from core.platform.unit_of_work import UnitOfWork


class JobDispatcher(Protocol):
    def dispatch(self, job_uuid: str) -> bool: ...


class InlineJobDispatcher:
    """Development dispatcher that drains a committed UUID-only outbox row."""

    def __init__(self, drainer) -> None:
        self._drainer = drainer

    def dispatch(self, job_uuid: str) -> bool:
        return bool(self._drainer.drain_job(job_uuid))


class CeleryJobDispatcher:
    """Claim the outbox, publish only the job UUID, then mark the message dispatched."""

    def __init__(self, engine, *, lease_owner: str = "celery-publisher") -> None:
        self.engine = engine
        self.lease_owner = lease_owner

    def dispatch(self, job_uuid: str) -> bool:
        from worker.tasks import execute_job

        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session)
            message = operations.claim_outbox(job_uuid, lease_owner=self.lease_owner)
            if message is None:
                return False
            lease_token = str(message.lease_token)
            message_id = int(message.id)
            uow.commit()
        try:
            execute_job.delay(job_uuid)
        except Exception:
            with UnitOfWork(self.engine) as uow:
                operations = JobOperationsService(uow.session)
                operations.mark_outbox_dispatched(
                    message_id=message_id,
                    lease_token=lease_token,
                    accepted=False,
                    error_code="celery_publish_failed",
                )
                uow.commit()
            raise
        with UnitOfWork(self.engine) as uow:
            operations = JobOperationsService(uow.session)
            operations.mark_outbox_dispatched(
                message_id=message_id,
                lease_token=lease_token,
                accepted=True,
            )
            uow.commit()
        return True
