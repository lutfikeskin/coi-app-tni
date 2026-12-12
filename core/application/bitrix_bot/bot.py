"""The bot process loop: poll Bitrix under a DB lease, store events, answer them."""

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
from core.application.bitrix_bot import dispatcher as disp
from core.application.bitrix_bot import inbox, links
from core.application.bitrix_bot.settings import BitrixBotSettings
from integrations.bitrix.bot_client import BitrixBotClient
from integrations.bitrix.client import BitrixApiError

logger = logging.getLogger(__name__)

HAS_MORE_DELAY_SECONDS, MAX_BACKOFF_SECONDS = 2, 60
PURGE_INTERVAL_SECONDS, SHUTDOWN_GRACE_SECONDS = 3600, 150
SUMMARY_CHECK_SECONDS, SUMMARY_WINDOW_HOURS, SUMMARY_MAX_ATTEMPTS = 60, 4, 3
_DETERMINISTIC = frozenset({"unknown_tool", "unavailable", "rejected", "result_too_large"})


def _is_deterministic_morning_failure(exc: Exception) -> bool:
    if isinstance(exc, (disp.DeliveryError, BitrixApiError)):
        return bool(exc.code)
    return isinstance(exc, disp.SummaryNotMadeError) and exc.status in _DETERMINISTIC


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
        self.runtime, self.settings, self.client, self.owner = runtime, settings, client, owner
        self.clock, self.monotonic = clock, monotonic
        self.dispatcher = disp.Dispatcher(
            runtime, client, settings, clock=clock, monotonic=monotonic
        )
        self.running: dict[str, asyncio.Task] = {}
        self.wake = asyncio.Event()
        self._last_purge: float | None = None
        self._last_summary_check: float | None = None
        self._morning: asyncio.Task | None = None
        self._morning_attempts: dict[tuple[date, int], int] = {}

    @property
    def lease_seconds(self) -> int:
        return max(60, 3 * self.settings.poll_seconds)

    async def _db(self, fn, *args, **kwargs):
        def run():
            with self.runtime.unit_of_work() as uow:
                res = fn(uow.session, *args, **kwargs)
                uow.commit()
                return res

        return await asyncio.to_thread(run)

    async def poll_once(self) -> PollResult:
        bid, t = int(self.settings.bot_id), disp.TENANT_ID
        base = {"tenant_id": t, "owner": self.owner, "bot_id": bid}
        lease = await self._db(
            inbox.take_lease, **base, now=self.clock(), seconds=self.lease_seconds
        )
        if not lease.held:
            return PollResult(held=False)
        batch = await asyncio.to_thread(self.client.events, lease.offset)
        for ev in batch.events:
            if not inbox.wanted(ev, bid) and ev.author_id != str(bid):
                why = ", ".join(ev.refusals) or "not an event the bot answers"
                logger.info("bitrix bot skipped %s: %s", ev.bitrix_type or ev.kind, why)
        kw = {**base, "events": batch.events, "next_offset": batch.next_offset, "now": self.clock()}
        stored = await self._db(inbox.store_events, **kw)
        if stored:
            logger.info("bitrix bot stored %d event(s)", stored)
        return PollResult(held=True, stored=stored, has_more=batch.has_more)

    async def dispatch(self) -> int:
        t = disp.TENANT_ID
        for item in await self._db(inbox.recover, tenant_id=t, now=self.clock()):
            with suppress(disp.DeliveryError):
                await self.dispatcher.send(item.dialog_id, disp.SORRY)
        lim = self.runtime.agent.current_settings().tenant_concurrency - len(self.running)
        kw = {"tenant_id": t, "now": self.clock(), "busy_users": set(self.running), "limit": lim}
        items = await self._db(inbox.claim, **kw)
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
            await self._db(inbox.purge, self.clock())
        except Exception as exc:
            log_failure(logger, "bitrix bot inbox retention failed", exc)

    def morning_due(self) -> date | None:
        h, east, ag = (
            self.settings.summary_hour,
            business_time.to_eastern(self.clock()),
            self.runtime.agent,
        )
        ok = h >= 0 and east.weekday() < 5 and h <= east.hour < h + SUMMARY_WINDOW_HOURS
        if ok and ag.registry().get("daily_summary") is not None and ag.current_settings().enabled:
            return east.date()
        return None

    def start_morning_post_if_due(self) -> None:
        now, last = self.monotonic(), self._last_summary_check
        if (last is not None and now - last < SUMMARY_CHECK_SECONDS) or (
            self._morning and not self._morning.done()
        ):
            return
        self._last_summary_check = now
        if (day := self.morning_due()) is not None:
            self._morning = asyncio.create_task(self.post_morning_summaries(day))

    async def post_morning_summaries(self, day: date) -> int:
        sent, t = 0, disp.TENANT_ID
        self._morning_attempts = {k: v for k, v in self._morning_attempts.items() if k[0] == day}
        try:
            if not await self._db(links.summary_post_enabled, tenant_id=t):
                return 0
            for p in await self._db(links.summary_recipients, tenant_id=t, day=day):
                if not await self._db(links.claim_summary_post, link_id=p.link_id, day=day):
                    continue
                linked = disp.LinkedUser(p.link_id, p.user_id, p.email, p.role, p.approved)
                key = (day, p.link_id)
                try:
                    out = await self.dispatcher.morning_summary(linked, p.bitrix_user_id, day)
                except Exception as exc:
                    n = self._morning_attempts[key] = self._morning_attempts.get(key, 0) + 1
                    det = _is_deterministic_morning_failure(exc)
                    stop_r = det or n >= SUMMARY_MAX_ATTEMPTS
                    msg = "bitrix bot morning summary " + (
                        "stopped retrying" if stop_r else "not sent"
                    )
                    log_failure(
                        logger, msg, exc, attempts=n, **({"deterministic": det} if stop_r else {})
                    )
                    if not stop_r:
                        kw = {"link_id": p.link_id, "day": day, "previous": p.posted_on}
                        await self._db(links.release_summary_post, **kw)
                    continue
                self._morning_attempts.pop(key, None)
                sent += out.status == "answered"
        except Exception as exc:
            log_failure(logger, "bitrix bot morning summaries failed", exc)
        if sent:
            logger.info("bitrix bot sent %d morning summaries", sent)
        return sent

    async def _wait(self, seconds: float, stop: asyncio.Event) -> None:
        end = self.monotonic() + seconds
        while not stop.is_set():
            if self.wake.is_set():
                self.wake.clear()
                with suppress(Exception):
                    await self.dispatch()
                continue
            if (rem := end - self.monotonic()) <= 0:
                return
            tasks = {asyncio.ensure_future(self.wake.wait()), asyncio.ensure_future(stop.wait())}
            _, pending = await asyncio.wait(tasks, timeout=rem, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("bitrix bot started")
        backoff = 0
        while not stop.is_set():
            delay: float = self.settings.poll_seconds
            try:
                if self.settings.enabled and (res := await self.poll_once()).held:
                    await self.dispatch()
                    await self.purge_if_due()
                    self.start_morning_post_if_due()
                    delay = HAS_MORE_DELAY_SECONDS if res.has_more else delay
                backoff = 0
            except Exception as exc:
                log_failure(logger, "bitrix bot poll failed", exc)
                backoff = delay = min(MAX_BACKOFF_SECONDS, max(2, backoff * 2))
            await self._wait(delay, stop)
        await self.shutdown()

    async def shutdown(self) -> None:
        m = [self._morning] if self._morning and not self._morning.done() else []
        if pending := {*self.running.values(), *m}:
            await asyncio.wait(pending, timeout=SHUTDOWN_GRACE_SECONDS)
        with suppress(Exception):
            kw = {"tenant_id": disp.TENANT_ID, "owner": self.owner, "now": self.clock()}
            await self._db(inbox.release_lease, **kw)
        logger.info("bitrix bot stopped")
