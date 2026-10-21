"""The bot process loop: poll Bitrix, store events, answer them.

Exactly one process polls at a time (a lease row in ``bitrix_bot_state``), so
a second copy started by mistake waits instead of answering twice. Answers
run concurrently across people, up to the assistant's deployment-wide limit,
and in order for each person.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from core.application.agent.logs import log_failure
from core.application.bitrix_bot import inbox
from core.application.bitrix_bot.dispatcher import SORRY, TENANT_ID, DeliveryError, Dispatcher
from core.application.bitrix_bot.settings import BitrixBotSettings
from integrations.bitrix.bot_client import BitrixBotClient

logger = logging.getLogger(__name__)

HAS_MORE_DELAY_SECONDS = 2
MAX_BACKOFF_SECONDS = 60
PURGE_INTERVAL_SECONDS = 3600
SHUTDOWN_GRACE_SECONDS = 150


@dataclass(frozen=True)
class PollResult:
    held: bool
    stored: int = 0
    has_more: bool = False


class BitrixBot:
    def __init__(
        self,
        runtime: Any,
        settings: BitrixBotSettings,
        client: BitrixBotClient,
        *,
        owner: str,
        clock: Callable[[], datetime] = datetime.utcnow,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if settings.bot_id is None:
            raise ValueError("BITRIX_BOT_ID is required.")
        self.runtime = runtime
        self.settings = settings
        self.client = client
        self.owner = owner
        self.clock = clock
        self.monotonic = monotonic
        self.dispatcher = Dispatcher(runtime, client, settings, clock=clock, monotonic=monotonic)
        self.running: dict[str, asyncio.Task] = {}
        self.wake = asyncio.Event()
        self._last_purge: float | None = None

    @property
    def lease_seconds(self) -> int:
        return max(60, 3 * self.settings.poll_seconds)

    def _in_uow(self, operation):
        with self.runtime.unit_of_work() as uow:
            result = operation(uow.session)
            uow.commit()
            return result

    async def _db(self, operation):
        return await asyncio.to_thread(self._in_uow, operation)

    # One cycle -------------------------------------------------------------

    async def poll_once(self) -> PollResult:
        """Renew the lease, fetch one batch, and store it with the new offset."""

        lease = await self._db(
            lambda session: inbox.take_lease(
                session,
                tenant_id=TENANT_ID,
                owner=self.owner,
                bot_id=int(self.settings.bot_id),
                now=self.clock(),
                seconds=self.lease_seconds,
            )
        )
        if not lease.held:
            return PollResult(held=False)
        batch = await asyncio.to_thread(self.client.events, lease.offset)
        bot_id = int(self.settings.bot_id)
        for event in batch.events:
            if not inbox.wanted(event, bot_id) and event.author_id != str(bot_id):
                # Type and reasons only: never names or text.
                logger.info(
                    "bitrix bot skipped %s: %s",
                    event.bitrix_type or event.kind,
                    ", ".join(event.refusals) or "not an event the bot answers",
                )
        stored = await self._db(
            lambda session: inbox.store_events(
                session,
                tenant_id=TENANT_ID,
                owner=self.owner,
                bot_id=int(self.settings.bot_id),
                events=batch.events,
                next_offset=batch.next_offset,
                now=self.clock(),
            )
        )
        if stored:
            logger.info("bitrix bot stored %d event(s)", stored)
        return PollResult(held=True, stored=stored, has_more=batch.has_more)

    async def dispatch(self) -> int:
        """Start answering what can be answered now. Returns how many were started."""

        failed = await self._db(
            lambda session: inbox.recover(session, tenant_id=TENANT_ID, now=self.clock())
        )
        for item in failed:
            with suppress(DeliveryError):
                await self.dispatcher.send(item.dialog_id, SORRY)
        limit = self.runtime.current_agent_settings().tenant_concurrency - len(self.running)
        items = await self._db(
            lambda session: inbox.claim(
                session,
                tenant_id=TENANT_ID,
                now=self.clock(),
                busy_users=set(self.running),
                limit=limit,
            )
        )
        for item in items:
            self.running[item.bitrix_user_id] = asyncio.create_task(self._answer(item))
        return len(items)

    async def _answer(self, item: inbox.InboxItem) -> None:
        try:
            await self.dispatcher.handle(item)
        except Exception as exc:
            log_failure(logger, "bitrix bot answer failed", exc)
        finally:
            self.running.pop(item.bitrix_user_id, None)
            self.wake.set()

    async def purge_if_due(self) -> None:
        now = self.monotonic()
        if self._last_purge is not None and now - self._last_purge < PURGE_INTERVAL_SECONDS:
            return
        self._last_purge = now
        try:
            await self._db(lambda session: inbox.purge(session, self.clock()))
        except Exception as exc:
            log_failure(logger, "bitrix bot inbox retention failed", exc)

    # The loop --------------------------------------------------------------

    async def _wait(self, seconds: float, stop: asyncio.Event) -> None:
        """Sleep up to ``seconds``; a finished answer lets that person's next message start."""

        end = self.monotonic() + seconds
        while not stop.is_set():
            if self.wake.is_set():
                self.wake.clear()
                with suppress(Exception):
                    await self.dispatch()
                continue
            remaining = end - self.monotonic()
            if remaining <= 0:
                return
            waiters = {asyncio.ensure_future(self.wake.wait()), asyncio.ensure_future(stop.wait())}
            _, pending = await asyncio.wait(
                waiters, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("bitrix bot started")
        backoff = 0
        while not stop.is_set():
            delay: float = self.settings.poll_seconds
            try:
                if self.settings.enabled:
                    result = await self.poll_once()
                    if result.held:
                        await self.dispatch()
                        await self.purge_if_due()
                        delay = HAS_MORE_DELAY_SECONDS if result.has_more else delay
                backoff = 0
            except Exception as exc:
                log_failure(logger, "bitrix bot poll failed", exc)
                backoff = min(MAX_BACKOFF_SECONDS, max(2, backoff * 2))
                delay = backoff
            await self._wait(delay, stop)
        await self.shutdown()

    async def shutdown(self) -> None:
        """Let answers in progress finish, then hand the lease back."""

        if self.running:
            await asyncio.wait(set(self.running.values()), timeout=SHUTDOWN_GRACE_SECONDS)
        with suppress(Exception):
            await self._db(
                lambda session: inbox.release_lease(
                    session, tenant_id=TENANT_ID, owner=self.owner, now=self.clock()
                )
            )
        logger.info("bitrix bot stopped")
