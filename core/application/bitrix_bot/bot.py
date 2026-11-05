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
from datetime import date, datetime
from typing import Any

from core import business_time
from core.application.agent.logs import log_failure
from core.application.bitrix_bot import inbox, links
from core.application.bitrix_bot.dispatcher import (
    SORRY,
    TENANT_ID,
    DeliveryError,
    Dispatcher,
    LinkedUser,
)
from core.application.bitrix_bot.settings import BitrixBotSettings
from integrations.bitrix.bot_client import BitrixBotClient

logger = logging.getLogger(__name__)

HAS_MORE_DELAY_SECONDS = 2
MAX_BACKOFF_SECONDS = 60
PURGE_INTERVAL_SECONDS = 3600
SHUTDOWN_GRACE_SECONDS = 150
SUMMARY_CHECK_SECONDS = 60
# A bot down at the post hour still sends that morning's summaries this many hours later.
SUMMARY_WINDOW_HOURS = 4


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
        self._last_summary_check: float | None = None
        self._morning: asyncio.Task | None = None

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
        limit = self.runtime.agent.current_settings().tenant_concurrency - len(self.running)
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

    # The weekday morning summary ----------------------------------------------

    def morning_due(self) -> date | None:
        """The US Eastern day whose morning summaries are due now, or None.

        Due on weekdays from ``BITRIX_BOT_SUMMARY_HOUR`` for a few hours, while the
        daily summary is installed and the assistant is on.
        """

        hour = self.settings.summary_hour
        if hour < 0:
            return None
        eastern = business_time.to_eastern(self.clock())
        if eastern.weekday() >= 5 or not hour <= eastern.hour < hour + SUMMARY_WINDOW_HOURS:
            return None
        agent = self.runtime.agent
        if agent.registry().get("daily_summary") is None or not agent.current_settings().enabled:
            return None
        return eastern.date()

    def start_morning_post_if_due(self) -> None:
        """Check once a minute; post in the background so answers are not held up."""

        now = self.monotonic()
        recent = self._last_summary_check is not None and (
            now - self._last_summary_check < SUMMARY_CHECK_SECONDS
        )
        if recent or (self._morning is not None and not self._morning.done()):
            return
        self._last_summary_check = now
        day = self.morning_due()
        if day is not None:
            self._morning = asyncio.create_task(self.post_morning_summaries(day))

    async def post_morning_summaries(self, day: date) -> int:
        """Send ``day``'s summary to everyone due it, each once. Returns how many were sent.

        Each post is claimed before it is sent, so a restart or a second process
        never sends it twice; one that could not be made or sent is freed for the next check.
        Nothing goes out while an admin has the morning post turned off.
        """

        sent = 0
        try:
            enabled = await self._db(
                lambda session: links.summary_post_enabled(session, tenant_id=TENANT_ID)
            )
            if not enabled:
                return 0
            due = await self._db(
                lambda session: links.summary_recipients(session, tenant_id=TENANT_ID, day=day)
            )
            for person in due:
                claimed = await self._db(
                    lambda session, p=person: links.claim_summary_post(
                        session, link_id=p.link_id, day=day
                    )
                )
                if not claimed:
                    continue
                linked = LinkedUser(
                    link_id=person.link_id,
                    user_id=person.user_id,
                    email=person.email,
                    role=person.role,
                    approved=person.approved,
                )
                try:
                    outcome = await self.dispatcher.morning_summary(
                        linked, person.bitrix_user_id, day
                    )
                except Exception as exc:
                    log_failure(logger, "bitrix bot morning summary not sent", exc)
                    await self._db(
                        lambda session, p=person: links.release_summary_post(
                            session, link_id=p.link_id, day=day, previous=p.posted_on
                        )
                    )
                    continue
                sent += outcome.status == "answered"
        except Exception as exc:
            log_failure(logger, "bitrix bot morning summaries failed", exc)
        if sent:
            logger.info("bitrix bot sent %d morning summaries", sent)
        return sent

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
                        self.start_morning_post_if_due()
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

        pending = set(self.running.values())
        if self._morning is not None and not self._morning.done():
            pending.add(self._morning)
        if pending:
            await asyncio.wait(pending, timeout=SHUTDOWN_GRACE_SECONDS)
        with suppress(Exception):
            await self._db(
                lambda session: inbox.release_lease(
                    session, tenant_id=TENANT_ID, owner=self.owner, now=self.clock()
                )
            )
        logger.info("bitrix bot stopped")
