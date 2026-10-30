"""Answer one received Bitrix event: a welcome, a command, a link code, a question,
or a press of a confirmation button.

Questions run through the in-app assistant (``AgentService``) as the linked
TNI Ops user, with that user's role, limits and conversation history. The
idempotency key is the Bitrix event id, so answering the same event again
never runs the model twice: the assistant returns the earlier run, and its
stored answer is sent instead.

Generating a COI (and adding the holder it needs) can be confirmed in Bitrix: the
bot sends a numbered card built from the action's server-side summary, with a
button. The portal does not deliver presses of command buttons to the bot, so
the button sends its words and the card number, like "Generate COI #4821", as
the person pressing it (with a mention of the bot in a group, where the bot only
receives mentions). The number tells cards apart when several are waiting. Only
the person who asked can confirm, through ``AgentService.confirm_action``. The
card shows every field of the summary, as TNI Ops does. When the confirmed
action made a job, its file is sent: a certificate PDF to the chat, a report to
the presser's private chat once the job has made it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from core import business_time
from core.agent_models import AgentAction, AgentSession
from core.application.agent.logs import log_failure
from core.application.agent.store import AgentStore, TurnCommand
from core.application.authorization import Capability, UserRole, capabilities_for_role
from core.application.bitrix_bot import inbox
from core.application.bitrix_bot.formatting import ReplyLink, inert, linked_card, to_bitrix
from core.application.bitrix_bot.links import active_link, cancel_codes, codes_in, link_by_code
from core.application.bitrix_bot.settings import BitrixBotSettings
from core.application.coi_composition import COI_GENERATE_PDF_JOB_TYPE
from core.application.context import RequestContext
from core.application.dto.operations import JobStatus
from core.application.errors import (
    ApplicationError,
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
)
from core.application.report_jobs import SUPPORTED_REPORT_JOB_TYPES
from core.audit import AuditActor
from core.bitrix_bot_models import BitrixBotConversation, BitrixBotLink
from core.database import AppUser, Job
from core.platform.bitrix_config import bitrix_portal_url
from integrations.bitrix.bot_client import MAX_UPLOAD_BYTES, BitrixBotClient
from integrations.bitrix.client import BitrixApiError, deal_url

logger = logging.getLogger(__name__)

TENANT_ID = 1
STALE_AFTER = timedelta(minutes=30)
MAX_QUESTION_CHARS = 8000  # the same limit as the TNI Ops panel
MAX_FAILED_LINKS_PER_HOUR = 5
THINKING_SECONDS = 30
THINKING_RENEW_SECONDS = 25
DUPLICATE_POLL_SECONDS = 2.0
# Admission refusals that mean "start a fresh conversation and try again".
ROLLOVER_CODES = frozenset(
    {"agent.config_changed", "agent.history_incompatible", "agent.history_withheld", "agent.closed"}
)
CRM_KINDS = frozenset({"crm_deal", "crm_service_request"})
# Prepared actions a person may confirm with a button in Bitrix, and the button's
# words. Others are confirmed in TNI Ops. What a card shows comes from the
# action's summary, and what is sent after a press from the job it made.
BITRIX_ACTIONS = {
    "coi.generate_single": "Generate COI",
    "coi.holder_add": "Add holder",
    "crm.timeline_comment": "Add comment",
    "report.generate": "Create report",
}
# Offered only when report jobs run outside the bot process (or inline in development).
REPORT_ACTION = "report.generate"
# How long a pressed report is waited for before the person is told it is slow.
REPORT_WAIT_SECONDS = 300
REPORT_POLL_SECONDS = 3
# The inbox row's lease is renewed this often while a report is waited for.
LEASE_RENEW_SECONDS = 60
# How far back a button press looks for its card; the action's own expiry still applies.
PRESS_LOOKBACK = timedelta(days=1)
# Card value lengths: a long field, like certificate wording, is read in full before confirming.
CARD_VALUE_CHARS = 600
CARD_LONG_VALUE_CHARS = 2000
# Commands start with a slash so a question that begins with "new", "help" or
# "link" still reaches the assistant. "/database/..." is not a command word.
_COMMAND = re.compile(r"^/(\w{1,30})(?:\s+(.*))?$", re.DOTALL)
# Before linking nothing goes to the assistant, so "link CODE" works too.
_PLAIN_LINK = re.compile(r"^link\s+(\S.*)$", re.IGNORECASE | re.DOTALL)
COMMANDS = frozenset({"help", "new", "link", "summary"})
# What a confirmation button sends as the person pressing it: its words and the
# card number, like "Generate COI #4821".
_PRESS = re.compile(r"^(.{1,40}?)\s+#(\d{4})$")
# Whole numbers in an answer, for matching the CRM records it names.
_NUMBER = re.compile(r"(?<![\w.])\d+(?!\w|\.\d)")

GROUP_WELCOME = "Hi! Tag me to ask about policies, customers, certificates or Bitrix deals."
GROUP_NOT_LISTED = "An admin has to add you before I can answer."
GROUP_NO_LINK = "Never post a link code in a group. Send it to me in a one-on-one chat."
GROUP_CODE_CANCELLED = (
    "I cancelled that link code because others can see it here. "
    "Get a new one in TNI Ops and send it to me in a one-on-one chat."
)
_MENTION = re.compile(r"\[USER=(\d+)\](.*?)\[/USER\]", re.IGNORECASE | re.DOTALL)
MISSED = "I was offline and missed this message. Please send it again."
WELCOME_LINKED = (
    "Hi! Ask me about policies, customers, certificates or Bitrix deals. Type /help for tips."
)
NEW_STARTED = "Started a new conversation."
TEXT_ONLY = "I can only read text messages. Type your question."
TOO_LONG = "That message is too long. Keep it under 8,000 characters."
NOT_ALLOWED = "Your TNI Ops account can't use the assistant. Ask an admin if you need it."
TURNED_OFF = "The assistant is turned off right now."
TOO_MANY_LINK_ATTEMPTS = "Too many wrong codes. Wait an hour, then get a new code in TNI Ops."
LINKED = (
    "Linked. Ask me about policies, customers, certificates or Bitrix deals. Type /help for tips."
)
LINK_TAKEN = "This Bitrix account is already linked to another TNI Ops user. Unlink it there first."
LINK_NOT_ALLOWED = "That TNI Ops account can't use the assistant, so I didn't link it."
SORRY = "Something went wrong and I couldn't answer that. Try again in a minute."
NOT_YOURS = "Only the person who asked can press this."
REPORT_STARTED = "Creating the report. I'll send the file here when it's ready."
REPORT_PRIVATE = "The report has customer data, so I'll send it to you in our private chat."
REPORT_FAILED = "The report could not be created. Try again in a few minutes."
REPORT_SLOW = "The report is taking longer than usual. It will be under Reports in TNI Ops."
REPORT_TOO_LARGE = "The report is too large to send in Bitrix. It is under Reports in TNI Ops."
BUTTON_GONE = "This button has expired. Ask me again."
ALREADY_PRESSED = "Already done."
HELP_INTRO = (
    "Ask me about policies, customers, certificates or Bitrix deals, like: "
    "Which policies expire this month?\n\n"
    "For a COI, press Generate COI on the card and the PDF arrives here.\n\n"
)
HELP_SUMMARY = (
    "/summary: buttons for the summaries you get, in our private chat. Or go straight to "
    "one: /summary all, or a part (intakes, quotes, requests, renewals), with a day "
    "(2026-10-23), two days, or week for the last 7 days. Like: /summary requests week\n"
)
HELP_COMMANDS = "/new: start a fresh conversation\n/help: show this message"
SUMMARY_USAGE = (
    "Use /summary, with a part if you like (intakes, quotes, requests, renewals) and a day "
    "(2026-10-23), two days up to a week apart, or week. Like: /summary requests week."
)
SUMMARY_FAILED = "I couldn't make the summary. Try again in a minute."
SUMMARY_SENT_PRIVATELY = "I sent you the summary in our private chat."
SUMMARY_MENU_SENT_PRIVATELY = "I sent you the summary buttons in our private chat."
# The /summary buttons: (label, what pressing it sends as the presser). A button
# shows only when the person's summary profile includes it (summary_menu).
SUMMARY_MENU = (
    ("Full summary", "/summary all"),
    ("Full summary, last 7 days", "/summary week"),
    ("Service requests", "/summary requests"),
    ("Quotes and cancellations", "/summary quotes"),
    ("Intakes and sales", "/summary intakes"),
    ("Renewals", "/summary renewals"),
    ("CCM report", "/summary ccm"),
)
# What a profile changes in the menu: buttons it leaves out, labels it changes.
SUMMARY_MENU_PROFILES = {
    "full": ((), {}),
    # The CCM report is per person, like the full summary's team figures.
    "agent_manager": (("CCM report",), {"Intakes and sales": "Intakes"}),
}
SUMMARY_CHARTS_FAILED = "I couldn't send the charts this time; the numbers above are complete."
_SUMMARY_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# /summary keywords and the summary part each asks for.
SUMMARY_PARTS = {
    "all": "all",
    "full": "all",
    "intakes": "intakes",
    "intake": "intakes",
    "sales": "intakes",
    "quotes": "quotes",
    "quote": "quotes",
    "pipeline": "quotes",
    "requests": "requests",
    "request": "requests",
    "renewals": "renewals",
    "renewal": "renewals",
    "ccm": "ccm",
    "ccms": "ccm",
}
RUN_FAILURES = {
    "agent.deadline": "That took too long, so I stopped. Try a narrower question.",
    "agent.provider_unavailable": "The AI service didn't answer. Try again in a minute.",
    "agent.provider_timeout": "The AI service didn't answer. Try again in a minute.",
    "agent.provider_busy": "The AI service is busy. Try again in a minute.",
    "agent.provider_refusal": "The AI service declined to answer that. Try rephrasing the question.",
    "agent.model_no_answer": "I couldn't work that out. Try rephrasing the question.",
    "agent.budget_exceeded": "That needs more than I can read in one answer. Try a narrower question.",
    "agent.invalid_tool_calls": "I couldn't work that out. Try rephrasing the question.",
    "agent.empty_answer": "I couldn't work that out. Try rephrasing the question.",
    "agent.access_revoked": NOT_ALLOWED,
    "agent.disabled": TURNED_OFF,
    "agent.cancelled": "That reply was stopped.",
}
# Admission refusals whose own wording is written for the person.
SHOWN_REFUSALS = frozenset(
    {"agent.rate_limit", "agent.daily_limit", "agent.user_daily_limit", "agent.session_limit"}
)


class DeliveryError(RuntimeError):
    """Bitrix did not take a reply.

    When Bitrix refused it with an error code (the bot was removed from the
    chat, the chat is gone, only managers may post) the row fails at once:
    a retry is refused the same way and would hold up the person's later
    messages. Otherwise the row is retried after its lease expires.
    """

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class SummaryNotMadeError(RuntimeError):
    """The morning summary tool did not answer; the post is freed for the next check."""


@dataclass(frozen=True)
class Outcome:
    status: str
    error_code: str | None = None
    run_id: str | None = None


@dataclass(frozen=True)
class LinkedUser:
    link_id: int
    user_id: int
    email: str
    role: str
    approved: bool

    @property
    def web_access(self) -> bool:
        """Signs in to TNI Ops, so can confirm actions there."""

        return self.role in {UserRole.OPERATOR.value, UserRole.ADMIN.value, "user"}


def parse_command(text: str) -> tuple[str, str | None] | None:
    """``(name, rest)`` for ``/name rest``, ``("unknown", word)`` for any other slash word.

    None means the text is a question, whatever words it starts with.
    """

    match = _COMMAND.match(text.strip())
    if match is None:
        return None
    name = match.group(1).lower()
    if name not in COMMANDS:
        return "unknown", name
    return name, (match.group(2) or "").strip() or None


def strip_mentions(text: str, bot_id: int | None) -> str:
    """Drop the bot's own mention; other people's mentions become their names."""

    def replace(match: re.Match) -> str:
        return "" if bot_id and match.group(1) == str(bot_id) else match.group(2)

    return _MENTION.sub(replace, text).strip()


def help_text(summary: bool) -> str:
    """``/help``; ``/summary`` is listed only to people who get a summary."""

    return HELP_INTRO + (HELP_SUMMARY if summary else "") + HELP_COMMANDS


def unknown_command(word: str, summary: bool = False) -> str:
    commands = "/summary, /new, /help" if summary else "/new, /help"
    return f"I don't know /{word}. Commands: {commands}."


def offers_summary(service) -> bool:
    """Whether this person gets the daily summary: its tool is offered to them.

    Without a summary profile (or without the daily summary installed) it is not,
    and the bot answers ``/summary`` like any command it doesn't know, so nobody
    is told there is something they may not see.
    """

    return any(
        tool.name == "daily_summary" for tool in service.registry.visible_tools(service.context)
    )


def summary_menu(profile: str) -> list[tuple[str, str]]:
    """The /summary buttons this summary profile gets; none without a profile."""

    left_out, labels = SUMMARY_MENU_PROFILES.get(profile, (None, None))
    if left_out is None:
        return []
    return [
        (labels.get(label, label), sent) for label, sent in SUMMARY_MENU if label not in left_out
    ]


def summary_parts(profile: str) -> set[str]:
    """The parts this profile's buttons offer; typed /summary takes the same."""

    parts = {"all"}
    for _, sent in summary_menu(profile):
        word = sent.removeprefix("/summary ").strip()
        parts.add(SUMMARY_PARTS.get(word, "all"))
    return parts


def _days(first: date, last: date) -> str:
    def short(day: date) -> str:
        return day.strftime("%a, %b %d").replace(" 0", " ")

    return short(first) if first == last else f"{short(first)} to {short(last)}"


def summary_args(rest: str | None, today: date) -> dict[str, str] | None:
    """The summary tool's arguments for ``/summary [part] [day [day] | week]``.

    A part (``SUMMARY_PARTS``) asks for that part only; ``week`` is the 7 days ending
    yesterday, US Eastern. The words can come in any order. None when they don't parse.
    """

    args: dict[str, str] = {}
    days: list[str] = []
    week = False
    for word in (rest or "").lower().split():
        if word in SUMMARY_PARTS and "part" not in args:
            args["part"] = SUMMARY_PARTS[word]
        elif word == "week" and not week and not days:
            week = True
        elif _SUMMARY_DAY.match(word) and len(days) < 2 and not week:
            days.append(word)
        elif word != "to" or len(days) != 1:
            return None
    if args.get("part") == "all":
        del args["part"]
    if week:
        args |= {
            "day_from": (today - timedelta(days=7)).isoformat(),
            "day_to": (today - timedelta(days=1)).isoformat(),
        }
    elif days:
        args |= {"day_from": days[0], "day_to": days[-1]}
    return args


def card_number(action_id: str) -> str:
    """Four digits from the action id that name its card and its button's message."""

    return str(int(action_id.replace("-", "")[:8], 16) % 9000 + 1000)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def card_grid(summary: dict[str, Any]) -> list[dict[str, str]]:
    """Every field of an action's summary, then its note, as TNI Ops shows them.

    The card is the only place a chat user sees what they confirm, so no field is
    left out; empty values are, as Bitrix shows nothing for them.
    """

    fields = summary.get("fields") if isinstance(summary.get("fields"), list) else []
    rows = [
        (field.get("label"), field.get("value"), bool(field.get("long")))
        for field in fields
        if isinstance(field, dict)
    ]
    if summary.get("note"):
        rows.append(("Note", summary["note"], True))
    return [
        {
            "NAME": _clip(inert(str(label or "")), 80),
            "VALUE": _clip(inert(str(value)), CARD_LONG_VALUE_CHARS if long else CARD_VALUE_CHARS),
            "DISPLAY": "LINE",
        }
        for label, value, long in rows
        if str(value or "").strip()
    ]


def pressed_button(text: str) -> tuple[str, str] | None:
    """``(action type, card number)`` when ``text`` is what a confirmation button sends."""

    match = _PRESS.match(text.strip())
    if match is None:
        return None
    words = " ".join(match.group(1).split()).casefold()
    for action_type, label in BITRIX_ACTIONS.items():
        if label.casefold() == words:
            return action_type, match.group(2)
    return None


class Dispatcher:
    def __init__(
        self,
        runtime: Any,
        client: BitrixBotClient,
        settings: BitrixBotSettings,
        *,
        clock: Callable[[], datetime] = datetime.utcnow,
        monotonic: Callable[[], float] = time.monotonic,
        sleep=asyncio.sleep,
    ) -> None:
        self.runtime = runtime
        self.client = client
        self.settings = settings
        self.clock = clock
        self.monotonic = monotonic
        self.sleep = sleep

    # Database helpers --------------------------------------------------------

    def _in_uow(self, operation, *, commit: bool = True):
        with self.runtime.unit_of_work() as uow:
            result = operation(uow.session)
            if commit:
                uow.commit()
            return result

    async def _db(self, operation, *, commit: bool = True):
        return await asyncio.to_thread(self._in_uow, operation, commit=commit)

    # Bitrix helpers -------------------------------------------------------------

    async def send(self, dialog_id: str, text: str, *, reply_to: int | None = None) -> None:
        try:
            await asyncio.to_thread(self.client.send, dialog_id, text, reply_to=reply_to)
        except BitrixApiError as exc:
            raise DeliveryError("Bitrix did not take the reply.", code=exc.code) from exc

    async def _send_all(
        self, dialog_id: str, messages: list[str], *, reply_to: int | None = None
    ) -> None:
        for index, message in enumerate(messages):
            await self.send(dialog_id, message, reply_to=reply_to if index == 0 else None)

    @staticmethod
    def _reply_to(item: inbox.InboxItem) -> int | None:
        """In a group, answers quote the question so it is clear whom they answer."""

        if item.is_private or not (item.message_id or "").isdigit():
            return None
        return int(item.message_id)

    async def _thinking(self, dialog_id: str) -> None:
        with suppress(BitrixApiError):
            await asyncio.to_thread(self.client.thinking, dialog_id, seconds=THINKING_SECONDS)

    def link_instructions(self) -> str:
        url = f"{self.settings.public_origin}/bitrix-chat"
        return (
            "Ask a TNI Ops admin to add you. If you use TNI Ops, you can link yourself: "
            f"open [url={url}]Bitrix chat[/url], choose Get link code and send me the line it shows."
        )

    # Entry point -------------------------------------------------------------

    async def handle(self, item: inbox.InboxItem) -> Outcome | None:
        """Answer ``item`` and record the outcome. None when delivery failed and it will retry."""

        try:
            outcome = await self._handle(item)
        except DeliveryError as exc:
            if exc.code is None:
                # Left processing: after the lease expires the row is retried, and a
                # finished assistant run is re-sent rather than run again.
                log_failure(logger, "bitrix bot reply not delivered", exc)
                return None
            # Bitrix's codes are fixed identifiers, never message text.
            logger.warning("bitrix bot reply refused by Bitrix: %s", exc.code[:64])
            outcome = Outcome("failed", "bitrix_bot.undeliverable")
        except Exception as exc:
            log_failure(logger, "bitrix bot dispatch failed", exc)
            with suppress(DeliveryError):
                await self.send(item.dialog_id, SORRY)
            outcome = Outcome("failed", "bitrix_bot.failed")
        await self._db(
            lambda session: inbox.finish(
                session,
                item.id,
                status=outcome.status,
                error_code=outcome.error_code,
                run_id=outcome.run_id,
                now=self.clock(),
            )
        )
        return outcome

    async def _handle(self, item: inbox.InboxItem) -> Outcome:
        group = not item.is_private
        if item.kind == "join" and group:
            await self.send(item.dialog_id, GROUP_WELCOME)
            return Outcome("answered")
        if item.kind == "join":
            linked = await self._db(lambda session: self._linked_user(session, item), commit=False)
            await self.send(item.dialog_id, WELCOME_LINKED if linked else self.link_instructions())
            return Outcome("answered")
        if self.clock() - item.received_at > STALE_AFTER:
            await self.send(item.dialog_id, MISSED)
            return Outcome("answered", "bitrix_bot.stale")
        text = strip_mentions(item.text, self.settings.bot_id) if group else item.text.strip()
        name, rest = parse_command(text) or (None, None)
        seen = codes_in(text) if group else frozenset()
        if seen:
            # A code others have read could link their Bitrix account to its owner.
            cancelled = await self._db(
                lambda session: cancel_codes(
                    session, tenant_id=item.tenant_id, codes=seen, now=self.clock()
                )
            )
            if cancelled:
                await self.send(item.dialog_id, GROUP_CODE_CANCELLED, reply_to=self._reply_to(item))
                return Outcome("answered", "bitrix_bot.group_link")
        pressed = pressed_button(text)
        if pressed:
            action_type, number = pressed
            return await self._press(item, number, action_type)
        if group and (name == "link" or _PLAIN_LINK.match(text)):
            await self.send(item.dialog_id, GROUP_NO_LINK, reply_to=self._reply_to(item))
            return Outcome("answered", "bitrix_bot.group_link")
        if name == "link" and rest:
            return await self._link(item, rest)
        linked = await self._db(lambda session: self._linked_user(session, item), commit=False)
        if linked is None and group:
            await self.send(item.dialog_id, GROUP_NOT_LISTED, reply_to=self._reply_to(item))
            return Outcome("answered", "bitrix_bot.not_linked")
        if linked is None:
            plain = _PLAIN_LINK.match(text)
            if plain:
                return await self._link(item, plain.group(1).strip())
            await self.send(item.dialog_id, self.link_instructions())
            return Outcome("answered", "bitrix_bot.not_linked")
        if name == "link":
            await self.send(item.dialog_id, self.link_instructions())
            return Outcome("answered")
        if name == "unknown":
            summary = await self._summary_offered(item, linked)
            await self.send(item.dialog_id, unknown_command(rest or "", summary))
            return Outcome("answered", "bitrix_bot.unknown_command")
        if name == "help":
            await self.send(item.dialog_id, help_text(await self._summary_offered(item, linked)))
            return Outcome("answered")
        if name == "summary":
            return await self._summary(item, linked, rest)
        if name == "new":
            await self._db(
                lambda session: self._forget_conversation(session, linked.link_id, item.dialog_id)
            )
            if not rest:
                await self.send(item.dialog_id, NEW_STARTED)
                return Outcome("answered")
            text = rest
        if not text:
            await self.send(item.dialog_id, TEXT_ONLY)
            return Outcome("answered", "bitrix_bot.no_text")
        if len(text) > MAX_QUESTION_CHARS:
            await self.send(item.dialog_id, TOO_LONG)
            return Outcome("answered", "bitrix_bot.too_long")
        return await self._turn(item, linked, text)

    # Linking ---------------------------------------------------------------

    @staticmethod
    def _linked_user(session: Session, item: inbox.InboxItem) -> LinkedUser | None:
        link = active_link(session, tenant_id=item.tenant_id, bitrix_user_id=item.bitrix_user_id)
        if link is None:
            return None
        user = session.get(AppUser, link.user_id)
        if user is None:
            return None
        return LinkedUser(
            link_id=link.id,
            user_id=user.id,
            email=user.email or "",
            role=user.role or "",
            approved=user.status == "approved",
        )

    async def _link(self, item: inbox.InboxItem, code: str) -> Outcome:
        now = self.clock()

        def attempt(session: Session) -> str:
            failures = inbox.recent_link_failures(
                session, tenant_id=item.tenant_id, bitrix_user_id=item.bitrix_user_id, now=now
            )
            if failures >= MAX_FAILED_LINKS_PER_HOUR:
                return "locked"
            return link_by_code(
                session,
                tenant_id=item.tenant_id,
                bitrix_user_id=item.bitrix_user_id,
                code_text=code,
                now=now,
            )

        result = await self._db(attempt)
        if result == "linked":
            await self.send(item.dialog_id, LINKED)
            return Outcome("answered")
        if result == "locked":
            await self.send(item.dialog_id, TOO_MANY_LINK_ATTEMPTS)
            return Outcome("answered", "bitrix_bot.link_locked")
        if result == "taken":
            await self.send(item.dialog_id, LINK_TAKEN)
            return Outcome("answered", "bitrix_bot.link_taken")
        if result == "not_allowed":
            await self.send(item.dialog_id, LINK_NOT_ALLOWED)
            return Outcome("answered", "bitrix_bot.link_not_allowed")
        await self.send(
            item.dialog_id,
            "That code isn't valid or has expired. " + self.link_instructions(),
        )
        return Outcome("answered", inbox.LINK_INVALID)

    @staticmethod
    def _forget_conversation(session: Session, link_id: int, dialog_id: str) -> None:
        session.query(BitrixBotConversation).filter_by(link_id=link_id, dialog_id=dialog_id).update(
            {"agent_session_id": None}, synchronize_session=False
        )

    # Questions -------------------------------------------------------------

    def _access_check(self, linked: LinkedUser, bitrix_user_id: str):
        def check(session: Session) -> None:
            still_linked = (
                session.query(BitrixBotLink.id)
                .filter_by(id=linked.link_id, user_id=linked.user_id, bitrix_user_id=bitrix_user_id)
                .first()
            )
            if still_linked is None:
                raise ForbiddenError(
                    "This Bitrix account is no longer linked.", error_code="agent.access_revoked"
                )

        return check

    def _conversation(
        self, store: AgentStore, link_id: int, dialog_id: str, *, fresh: bool, codec: str
    ) -> tuple[str, int]:
        """The conversation this person continues in this chat, or a new one."""

        now = self.clock()
        link = store.db.query(BitrixBotLink).filter_by(id=link_id).with_for_update().one_or_none()
        if link is None or link.bitrix_user_id is None:
            raise ForbiddenError(
                "This Bitrix account is no longer linked.", error_code="agent.access_revoked"
            )
        row = (
            store.db.query(BitrixBotConversation)
            .filter_by(link_id=link.id, dialog_id=dialog_id)
            .one_or_none()
        )
        if row is None:
            row = BitrixBotConversation(
                tenant_id=link.tenant_id, link_id=link.id, dialog_id=dialog_id, created_at=now
            )
            store.db.add(row)
        idle = timedelta(hours=self.settings.idle_hours)
        recent = row.last_message_at is not None and now - row.last_message_at < idle
        if row.agent_session_id and recent and not fresh:
            with suppress(ResourceNotFoundError):
                session = store.owned(row.agent_session_id)
                if (
                    session.status == "active"
                    and session.model == store.settings.model
                    and session.codec == codec
                ):
                    row.last_message_at = now
                    return session.id, session.version
        try:
            created = store.create(model=store.settings.model, codec=codec, channel="bitrix")
        except ConflictError as exc:
            if exc.error_code != "agent.session_limit" or not self._drop_oldest(store, link.id):
                raise
            created = store.create(model=store.settings.model, codec=codec, channel="bitrix")
        row.agent_session_id = created["id"]
        row.last_message_at = now
        store.db.flush()
        return created["id"], created["version"]

    @staticmethod
    def _drop_oldest(store: AgentStore, link_id: int) -> bool:
        """Make room by deleting this user's oldest Bitrix conversation that may be deleted."""

        in_use = {
            row.agent_session_id
            for row in store.db.query(BitrixBotConversation.agent_session_id).filter_by(
                link_id=link_id
            )
        }
        candidates = (
            store.db.query(AgentSession.id)
            .filter_by(tenant_id=store.tenant_id, user_id=store.user_id, channel="bitrix")
            .order_by(AgentSession.updated_at, AgentSession.id)
            .limit(20)
            .all()
        )
        for (session_id,) in candidates:
            if session_id in in_use:
                continue
            try:
                with store.db.begin_nested():
                    store.delete(session_id)
                return True
            except ConflictError:
                continue
        return False

    def _reply_links(self, sources: list[dict[str, Any]], text: str) -> list[ReplyLink]:
        """Links to the Bitrix CRM records the answer names; TNI Ops records get none.

        A search reads many deals, so only those whose id appears in the answer
        get a link.
        """

        portal = bitrix_portal_url(self.runtime.settings)
        named = set(_NUMBER.findall(text))
        links = []
        for source in sources:
            if source.get("kind") not in CRM_KINDS or not portal:
                continue
            if str(source.get("id")) not in named:
                continue
            url = deal_url(portal, str(source.get("id")))
            if url:
                links.append(ReplyLink(label=str(source.get("label") or "Open"), url=url))
        return links

    def _action_label(self, action: dict[str, Any]) -> str:
        summary = action.get("summary") if isinstance(action.get("summary"), dict) else {}
        label = summary.get("confirm_label")
        if not label:
            spec = self.runtime.agent.actions().get(str(action.get("type") or ""))
            label = spec.label if spec is not None else "an action"
        return str(label)

    def _service(self, linked: LinkedUser, bitrix_user_id: str, correlation_id: str):
        """``(service, actor)`` acting as the linked person, or why not: a refusal code."""

        role = UserRole.normalize(linked.role) if linked.role else None
        if (
            role is None
            or not linked.approved
            or Capability.AGENT_USE not in capabilities_for_role(role)
        ):
            return "agent.access_revoked"
        if not self.runtime.agent.current_settings().enabled:
            return "agent.disabled"
        actor = AuditActor(user_id=linked.user_id, email=linked.email, role=role.value)
        context = RequestContext.from_actor(actor, role=role, correlation_id=correlation_id)
        service = self.runtime.agent.service(
            context,
            web_session_id=None,
            access_check=self._access_check(linked, bitrix_user_id),
        )
        return service, actor

    async def _agent(self, item: inbox.InboxItem, linked: LinkedUser):
        """``(service, actor)`` acting as the linked person, or the refusal already sent."""

        started = await asyncio.to_thread(
            self._service, linked, item.bitrix_user_id, f"bitrix-{item.event_id}"
        )
        if started == "agent.access_revoked":
            await self.send(item.dialog_id, NOT_ALLOWED)
            return Outcome("answered", started)
        if started == "agent.disabled":
            await self.send(item.dialog_id, TURNED_OFF)
            return Outcome("answered", started)
        return started

    async def _turn(self, item: inbox.InboxItem, linked: LinkedUser, text: str) -> Outcome:
        from integrations.agent.pydantic_runtime import CODEC

        started = await self._agent(item, linked)
        if isinstance(started, Outcome):
            return started
        service, _ = started
        key = f"bitrix-event-{item.event_id}"
        await self._thinking(item.dialog_id)
        fresh = False
        admission = command = session_id = None
        for _ in range(3):
            try:
                # Access is re-checked here too (flag, role, link): a refusal is answered.
                session_id, version = await service.work(
                    lambda store, fresh=fresh: self._conversation(
                        store, linked.link_id, item.dialog_id, fresh=fresh, codec=CODEC
                    ),
                    commit=True,
                )
                command = TurnCommand(message=text, expected_version=version, idempotency_key=key)
                admission = await service.admit(session_id, command)
                break
            except ConflictError as exc:
                if exc.error_code == "agent.stale_version":
                    continue
                if exc.error_code in ROLLOVER_CODES:
                    fresh = True
                    continue
                return await self._refused(item, exc)
            except ResourceNotFoundError:
                fresh = True
            except ApplicationError as exc:
                return await self._refused(item, exc)
        if admission is None:
            await self.send(item.dialog_id, "I'm busy with that conversation. Try again shortly.")
            return Outcome("answered", "agent.busy")
        if admission.duplicate:
            return await self._resend(item, linked, service, session_id, admission.run_id)

        prepared: list[str] = []
        buttons: list[dict[str, Any]] = []
        final: dict[str, Any] | None = None
        last_thinking = self.monotonic()
        async for event in service.stream(admission, command):
            kind = event.get("type")
            if kind == "action.proposed":
                action = event.get("action") or {}
                if self._confirmable(action.get("type")) and action.get("status") == "pending":
                    buttons.append(action)
                else:
                    prepared.append(self._action_label(action))
            elif kind in {"run.completed", "run.failed", "run.cancelled"}:
                final = event
            if self.monotonic() - last_thinking >= THINKING_RENEW_SECONDS and final is None:
                await self._thinking(item.dialog_id)
                last_thinking = self.monotonic()
        if final is None or final.get("type") != "run.completed":
            code = (final or {}).get("code") or "agent.interrupted"
            await self.send(item.dialog_id, RUN_FAILURES.get(code, SORRY))
            return Outcome("answered", code, admission.run_id)
        messages = to_bitrix(
            str(final.get("text") or ""),
            prepared=prepared,
            can_confirm=linked.web_access,
            sources=self._reply_links(
                list(final.get("sources") or []), str(final.get("text") or "")
            ),
        )
        await self._send_all(item.dialog_id, messages, reply_to=self._reply_to(item))
        for action in buttons:
            await self._send_action_card(item.dialog_id, action, group=not item.is_private)
        return Outcome("answered", None, admission.run_id)

    # The daily summary --------------------------------------------------------

    async def _summary_offered(self, item: inbox.InboxItem, linked: LinkedUser) -> bool:
        started = await asyncio.to_thread(
            self._service, linked, item.bitrix_user_id, f"bitrix-{item.event_id}"
        )
        return not isinstance(started, str) and offers_summary(started[0])

    async def _summary(self, item: inbox.InboxItem, linked: LinkedUser, rest: str | None):
        """``/summary``: the person's own daily summary, always in their private chat."""

        started = await self._agent(item, linked)
        if isinstance(started, Outcome):
            return started
        service, _ = started
        if not offers_summary(service):
            await self.send(item.dialog_id, unknown_command("summary"))
            return Outcome("answered", "bitrix_bot.unknown_command")
        today = business_time.eastern_date(self.clock())
        if not (rest or "").strip():
            # Plain /summary: the buttons this person's profile allows, always in private.
            if not item.is_private:
                await self.send(
                    item.dialog_id, SUMMARY_MENU_SENT_PRIVATELY, reply_to=self._reply_to(item)
                )
            await self._send_summary_menu(service, item.bitrix_user_id, today)
            return Outcome("answered")
        args = summary_args(rest, today)
        if args is not None and args.get("part", "all") != "all":
            # A part the person's buttons don't offer reads like a word /summary doesn't take.
            profile = await self._summary_profile(service)
            if args["part"] not in summary_parts(profile):
                args = None
        if args is None:
            await self.send(item.dialog_id, SUMMARY_USAGE)
            return Outcome("answered", "bitrix_bot.summary_usage")
        if not item.is_private:
            # Each person's summary is cut to their profile, so it never goes to a group.
            await self.send(item.dialog_id, SUMMARY_SENT_PRIVATELY, reply_to=self._reply_to(item))
        return await self.deliver_summary(service, item.bitrix_user_id, args)

    async def _summary_profile(self, service) -> str:
        from core.application.agent.daily_summary.profiles import profile_for

        return await self._db(lambda session: profile_for(session, service.context), commit=False)

    async def _send_summary_menu(self, service, dialog_id: str, today: date) -> None:
        """A card with one button per summary the person gets; a press sends its command."""

        from core.application.agent.daily_summary.feature import default_days

        profile = await self._summary_profile(service)
        first, last = default_days(today)
        keyboard = [
            {"TEXT": label, "ACTION": "SEND", "ACTION_VALUE": sent}
            for label, sent in summary_menu(profile)
        ]
        if keyboard:
            keyboard[0]["BG_COLOR_TOKEN"] = "primary"
        text = (
            f"[b]Which summary?[/b] Each covers {_days(first, last)} unless you add a day or "
            "week after /summary, like /summary requests week."
        )
        try:
            await asyncio.to_thread(self.client.send_card, dialog_id, text, keyboard=keyboard)
        except BitrixApiError as exc:
            raise DeliveryError("Bitrix did not take the summary buttons.", code=exc.code) from exc

    async def morning_summary(self, linked: LinkedUser, bitrix_user_id: str, day: date) -> Outcome:
        """The weekday morning post: the person's default summary in their private chat.

        Nothing is sent when they may no longer use the assistant or it is off; a
        person with no summary profile is never chosen (links.summary_recipients).
        """

        started = await asyncio.to_thread(
            self._service, linked, bitrix_user_id, f"bitrix-morning-{linked.link_id}"
        )
        if isinstance(started, str):
            return Outcome("ignored", started)
        service, _ = started
        if not offers_summary(service):
            return Outcome("ignored", "bitrix_bot.summary_not_shared")
        from core.application.agent.daily_summary.feature import default_days

        # The post's own Eastern day decides what it covers: yesterday, or Friday to
        # Sunday on a Monday.
        first, last = default_days(day)
        args = {"day_from": first.isoformat(), "day_to": last.isoformat()}
        return await self.deliver_summary(service, bitrix_user_id, args, asked=False)

    async def deliver_summary(
        self, service, dialog_id: str, args: dict[str, str], *, asked: bool = True
    ) -> Outcome:
        """Run the daily summary tool as the person and send its card, then its charts.

        No model: the tool's card is the message. Deal and request ids become links.
        A summary nobody ``asked`` for (the morning post) that could not be made says
        nothing and raises ``SummaryNotMadeError``, so the next check tries again.
        """

        await self._thinking(dialog_id)
        allowed = frozenset(tool.name for tool in service.registry.visible_tools(service.context))
        outcome = await asyncio.to_thread(
            service.executor.execute,
            "daily_summary",
            {**args, "with_trend": True},
            context=service.context,
            allowed=allowed,
            check_active=service.check_active,
        )
        if outcome.status == "invalid_arguments":
            await self.send(dialog_id, SUMMARY_USAGE)
            return Outcome("answered", "bitrix_bot.summary_usage")
        if outcome.status != "ok":
            if not asked:
                raise SummaryNotMadeError(f"The daily summary tool returned {outcome.status}.")
            # Never the tool's own refusal text: a profile taken away a moment ago
            # is not something to tell anyone about.
            await self.send(dialog_id, SUMMARY_FAILED)
            return Outcome("answered", f"bitrix_bot.summary_{outcome.status}")
        portal = bitrix_portal_url(self.runtime.settings)
        links = {
            str(source["id"]): deal_url(portal, str(source["id"]))
            for source in outcome.envelope.get("evidence") or []
            if source.get("kind") in CRM_KINDS and portal
        }
        data = outcome.envelope.get("data") or {}
        card = str(data.get("card") or "")
        await self._send_all(dialog_id, linked_card(card, links))
        await self._send_charts(dialog_id, data)
        return Outcome("answered")

    async def _send_charts(self, dialog_id: str, data: dict[str, Any]) -> None:
        """The summary's page of charts after its text: a PNG to look at, the PDF to keep.

        The page holds counts and staff names, no customer's. The text has already
        been sent, so a page that fails is said in one line instead of failing the reply.
        """

        if not (data.get("trend") or {}).get("days") and not {"renewals", "ccm"} & set(data):
            return
        from core.application.agent.daily_summary.report import render_pdf, render_png

        try:
            pdf = await asyncio.to_thread(render_pdf, data)
            png = await asyncio.to_thread(render_png, pdf)
        except Exception as exc:
            log_failure(logger, "daily summary charts failed", exc)
            await self.send(dialog_id, SUMMARY_CHARTS_FAILED)
            return
        part = data.get("part", "all")
        name = (
            f"daily-summary-{data['day_from']}" if part == "all" else f"{part}-{data['day_from']}"
        )
        if data.get("day_to") != data.get("day_from"):
            name += f"-to-{data['day_to']}"
        for filename, content in ((f"{name}.png", png), (f"{name}.pdf", pdf)):
            try:
                await asyncio.to_thread(self.client.upload_file, dialog_id, filename, content)
            except (BitrixApiError, ValueError) as exc:
                log_failure(logger, "daily summary charts not delivered", exc)
                await self.send(dialog_id, SUMMARY_CHARTS_FAILED)
                return

    # Confirmation buttons -----------------------------------------------------

    def _confirmable(self, action_type: object) -> bool:
        """A button confirms this action here; a report only when it runs outside this process."""

        if action_type == REPORT_ACTION:
            return bool(self.settings.report_jobs)
        return action_type in BITRIX_ACTIONS

    async def _send_action_card(
        self, dialog_id: str, action: dict[str, Any], *, group: bool
    ) -> None:
        """A card from the action's server-side summary, with the button that confirms it."""

        summary = action.get("summary") if isinstance(action.get("summary"), dict) else {}
        grid = card_grid(summary)
        title = inert(str(summary.get("title") or "Confirm this?"))
        label = BITRIX_ACTIONS[str(action.get("type"))]
        number = card_number(str(action.get("id") or ""))
        sent = f"{label} #{number}"
        if group and self.settings.bot_id:
            sent = f"[USER={self.settings.bot_id}]TNI Assistant[/USER] {sent}"
        keyboard = [
            {
                "TEXT": label,
                "ACTION": "SEND",
                "ACTION_VALUE": sent,
                "BG_COLOR_TOKEN": "primary",
            }
        ]
        attach = {"COLOR_TOKEN": "primary", "BLOCKS": [{"GRID": grid}]} if grid else None
        text = f"[b]{title}[/b] #{number}"
        try:
            await asyncio.to_thread(
                self.client.send_card, dialog_id, text, attach=attach, keyboard=keyboard
            )
        except BitrixApiError as exc:
            raise DeliveryError("Bitrix did not take the card.", code=exc.code) from exc

    async def _press(self, item: inbox.InboxItem, number: str, action_type: str) -> Outcome:
        """Confirm the presser's own prepared action on the card numbered ``number``."""

        reply_to = self._reply_to(item)
        if not self._confirmable(action_type):
            await self.send(item.dialog_id, BUTTON_GONE, reply_to=reply_to)
            return Outcome("answered", "bitrix_bot.action_unavailable")
        linked = await self._db(lambda session: self._linked_user(session, item), commit=False)
        since = self.clock() - PRESS_LOOKBACK

        def find(session: Session):
            rows = [
                row
                for row in session.query(AgentAction)
                .filter(
                    AgentAction.tenant_id == item.tenant_id,
                    AgentAction.action_type == action_type,
                    AgentAction.created_at >= since,
                )
                .order_by(AgentAction.created_at.desc())
                .all()
                if card_number(row.id) == number
            ]
            mine = [row for row in rows if linked is not None and row.user_id == linked.user_id]
            if not mine:
                return ("others" if rows else "gone"), None
            pending = [row for row in mine if row.status == "pending"]
            if len(pending) == 1:
                row = pending[0]
                return "pending", (row.session_id, row.id, row.action_type)
            if not pending and mine[0].status in {"executing", "executed"}:
                row = mine[0]
                return "pressed", (row.session_id, row.id, row.action_type)
            # Expired or failed, or two of this person's cards share a number.
            return "gone", None

        found, target = await self._db(find, commit=False)
        # A retried press that was cut short (Bitrix refused the file, or the bot
        # stopped while a report was waited for) sends the file it made.
        resend = found == "pressed" and item.attempts > 1
        if found == "others":
            await self.send(item.dialog_id, NOT_YOURS, reply_to=reply_to)
            return Outcome("answered", "bitrix_bot.not_owner")
        if found == "pressed" and not resend:
            await self.send(item.dialog_id, ALREADY_PRESSED, reply_to=reply_to)
            return Outcome("answered", "bitrix_bot.already_pressed")
        if found == "gone" or linked is None:
            await self.send(item.dialog_id, BUTTON_GONE, reply_to=reply_to)
            return Outcome("answered", "bitrix_bot.action_unavailable")
        session_id, action_id, action_type = target
        started = await self._agent(item, linked)
        if isinstance(started, Outcome):
            return started
        service, actor = started

        def settled(session: Session):
            row = session.get(AgentAction, action_id)
            return (row.status, dict(row.outcome or {})) if row is not None else (None, {})

        if resend:
            status, outcome = await self._db(settled, commit=False)
            if status == "executed" and await self._deliver(item, actor, outcome):
                return Outcome("answered")
            await self.send(item.dialog_id, ALREADY_PRESSED, reply_to=reply_to)
            return Outcome("answered", "bitrix_bot.already_pressed")
        await self._thinking(item.dialog_id)
        try:
            result = await service.confirm_action(
                session_id, action_id, f"bitrix-press-{item.event_id}"
            )
        except (ResourceNotFoundError, ConflictError):
            await self.send(item.dialog_id, BUTTON_GONE)
            return Outcome("answered", "bitrix_bot.action_unavailable")
        except ApplicationError as exc:
            return await self._refused(item, exc)

        status, outcome = await self._db(settled, commit=False)
        run_id = result.get("run_id")
        if status != "executed":
            text = str(result.get("text") or "") or SORRY
            await self._send_all(item.dialog_id, to_bitrix(text))
            return Outcome("answered", result.get("error_code") or "agent.action_failed", run_id)
        if not await self._deliver(item, actor, outcome):
            await self._send_all(item.dialog_id, to_bitrix(str(result.get("text") or "Done.")))
        return Outcome("answered", None, run_id)

    async def _deliver(self, item: inbox.InboxItem, actor: AuditActor, outcome: dict) -> bool:
        """Send the file a confirmed action's job made; False when it made none to send."""

        job_uuid = str(outcome.get("job_uuid") or "")
        if not job_uuid:
            return False

        def job_type(session: Session) -> str | None:
            return session.query(Job.job_type).filter(Job.job_uuid == job_uuid).scalar()

        kind = await self._db(job_type, commit=False)
        if kind == COI_GENERATE_PDF_JOB_TYPE:
            await self._upload_coi(item, actor, job_uuid)
        elif kind in SUPPORTED_REPORT_JOB_TYPES:
            await self._send_report(item, actor, job_uuid)
        else:
            return False
        return True

    async def _upload_coi(self, item: inbox.InboxItem, actor: AuditActor, job_uuid: str) -> None:
        def load(session: Session):
            composition = self.runtime.coi_composition(session, actor=actor)
            content, filename, _, artifact_uuid = composition.load_ready_artifact_bytes(
                job_uuid, require_pdf=True
            )
            composition.record_download(
                job_uuid=job_uuid,
                artifact_uuid=artifact_uuid,
                byte_count=len(content),
                content=content,
                channel="bitrix_upload",
            )
            return content, filename

        content, filename = await self._db(load)
        try:
            await asyncio.to_thread(
                self.client.upload_file,
                item.dialog_id,
                filename,
                content,
                message="Here is your COI.",
            )
        except BitrixApiError as exc:
            raise DeliveryError("Bitrix did not take the certificate.", code=exc.code) from exc

    async def _send_report(self, item: inbox.InboxItem, actor: AuditActor, job_uuid: str) -> None:
        """Wait for the queued report, then upload its file.

        The file has customer data, so in a group it goes to the presser's private chat.
        """

        target = item.dialog_id if item.is_private else item.bitrix_user_id
        if not item.is_private:
            await self.send(item.dialog_id, REPORT_PRIVATE, reply_to=self._reply_to(item))
        await self.send(target, REPORT_STARTED)

        def state(session: Session) -> str:
            detail = self.runtime.report_jobs(session, actor=actor).detail(job_uuid)
            if detail is None:
                return "failed"
            status = detail.snapshot.status
            if status == JobStatus.SUCCEEDED:
                return "ready"
            return "failed" if status.is_terminal else "running"

        deadline = self.monotonic() + REPORT_WAIT_SECONDS
        renewed = self.monotonic()
        while (found := await self._db(state, commit=False)) == "running":
            if self.monotonic() > deadline:
                await self.send(target, REPORT_SLOW)
                return
            if self.monotonic() - renewed >= LEASE_RENEW_SECONDS:
                # The wait outlasts the row's lease: keep it from being handed out again.
                await self._db(lambda session: inbox.renew(session, item.id, now=self.clock()))
                renewed = self.monotonic()
            await self.sleep(REPORT_POLL_SECONDS)
        if found != "ready":
            await self.send(target, REPORT_FAILED)
            return

        def load(session: Session) -> tuple[bytes, str] | str:
            artifact = self.runtime.report_jobs(session, actor=actor).artifact_record(job_uuid)
            if artifact is None or artifact.status != "ready":
                return "failed"
            if artifact.expires_at is not None and artifact.expires_at <= datetime.utcnow():
                return "failed"
            # Checked before the download is read or recorded: Bitrix would refuse it.
            if int(artifact.byte_count) > MAX_UPLOAD_BYTES:
                return "too_large"
            content = self.runtime.artifact_store().get(str(artifact.storage_key))
            if len(content) != int(artifact.byte_count) or hashlib.sha256(
                content
            ).hexdigest() != str(artifact.sha256):
                return "failed"
            self.runtime.audit(session).record(
                "database.report_artifact_downloaded",
                category="database",
                outcome="success",
                actor=actor,
                object_type="artifact",
                object_id=str(artifact.artifact_uuid),
                metadata={"job_uuid": job_uuid, "byte_count": len(content), "channel": "bitrix"},
                commit=False,
            )
            return content, str(artifact.filename)

        loaded = await self._db(load)
        if isinstance(loaded, str):
            await self.send(target, REPORT_TOO_LARGE if loaded == "too_large" else REPORT_FAILED)
            return
        content, filename = loaded
        try:
            await asyncio.to_thread(
                self.client.upload_file, target, filename, content, message="Here is your report."
            )
        except BitrixApiError as exc:
            raise DeliveryError("Bitrix did not take the report.", code=exc.code) from exc

    async def _refused(self, item: inbox.InboxItem, exc: ApplicationError) -> Outcome:
        code = exc.error_code or "agent.refused"
        if code == "agent.busy":
            text = "You already have a reply running, maybe in TNI Ops. Try again when it finishes."
        elif code in SHOWN_REFUSALS:
            text = exc.detail
        else:
            text = RUN_FAILURES.get(code, SORRY)
        await self.send(item.dialog_id, text)
        return Outcome("answered", code)

    async def _resend(
        self, item: inbox.InboxItem, linked: LinkedUser, service, session_id: str, run_id: str
    ) -> Outcome:
        """This event was admitted before (a retry): wait for that run, then send its answer."""

        deadline = self.monotonic() + service.settings.deadline_seconds + 30

        def read(store: AgentStore) -> dict[str, Any]:
            store.recover()
            return store.run_reply(session_id, run_id)

        while True:
            reply = await service.work(read, commit=True)
            if reply["status"] != "running" or self.monotonic() > deadline:
                break
            await self.sleep(DUPLICATE_POLL_SECONDS)
        if reply["status"] != "completed" or not reply["text"]:
            code = reply.get("error_code") or "agent.interrupted"
            await self.send(item.dialog_id, RUN_FAILURES.get(code, SORRY))
            return Outcome("answered", code, run_id)
        messages = to_bitrix(
            reply["text"],
            sources=self._reply_links(reply["sources"], reply["text"]),
        )
        await self._send_all(item.dialog_id, messages, reply_to=self._reply_to(item))
        return Outcome("answered", None, run_id)
