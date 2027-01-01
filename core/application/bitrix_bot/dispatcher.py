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
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from core import bitrix_bot_models as bm
from core import business_time
from core.agent_models import AgentAction as AA
from core.agent_models import AgentSession
from core.application import errors as err
from core.application.agent.logs import log_failure
from core.application.agent.store import AgentStore, TurnCommand
from core.application.authorization import Capability, UserRole, capabilities_for_role
from core.application.bitrix_bot import formatting as fmt
from core.application.bitrix_bot import inbox, links
from core.application.bitrix_bot import status as st
from core.application.bitrix_bot.settings import BitrixBotSettings
from core.application.coi_composition import COI_GENERATE_PDF_JOB_TYPE
from core.application.context import RequestContext
from core.application.dto.operations import JobStatus
from core.application.report_jobs import SUPPORTED_REPORT_JOB_TYPES
from core.audit import AuditActor
from core.database import AppUser, Job
from core.platform.bitrix_config import bitrix_portal_url
from integrations.bitrix.bot_client import MAX_UPLOAD_BYTES, BitrixBotClient
from integrations.bitrix.client import BitrixApiError, deal_url

logger = logging.getLogger(__name__)

TENANT_ID, THINKING_SECONDS, THINKING_RENEW_SECONDS = 1, 30, 25
RECORD_RETRY_DELAYS, REPORT_WAIT_SECONDS = (0.5, 1.0, 2.0), 300
CARD_VALUE_CHARS, CARD_LONG_VALUE_CHARS = 600, 2000
CRM_KINDS = frozenset({"crm_deal", "crm_service_request"})
BITRIX_ACTIONS = {
    "coi.generate_single": "Generate COI",
    "coi.holder_add": "Add holder",
    "coi.holder_update": "Update holder",
    "crm.timeline_comment": "Add comment",
    "report.generate": "Create report",
}
_CMD_RE = re.compile(r"^/(\w{1,30})(?:\s+(.*))?$", re.DOTALL)
_PLAIN_LINK = re.compile(r"^link\s+(\S.*)$", re.IGNORECASE | re.DOTALL)
_PRESS = re.compile(r"^(.{1,40}?)\s+#(\d{4})$")
_NUMBER = re.compile(r"(?<![\w.])\d+(?!\w|\.\d)")
_MENTION = re.compile(r"\[USER=(\d+)\](.*?)\[/USER\]", re.IGNORECASE | re.DOTALL)

GROUP_WELCOME = "Hi! Tag me to ask about policies, customers, certificates or Bitrix deals."
GROUP_NOT_LISTED = "An admin has to add you before I can answer."
GROUP_NO_LINK = "Never post a link code in a group. Send it to me in a one-on-one chat."
GROUP_CODE_CANCELLED = "I cancelled that link code because others can see it here. Get a new one in TNI Ops and send it to me in a one-on-one chat."
MISSED = "I was offline and missed this message. Please send it again."
WELCOME_LINKED = (
    "Hi! Ask me about policies, customers, certificates or Bitrix deals. Type /help for tips."
)
NEW_STARTED = "Started a new conversation."
NOT_ALLOWED = "Your TNI Ops account can't use the assistant. Ask an admin if you need it."
TURNED_OFF = "The assistant is turned off right now."
TOO_MANY_LINK_ATTEMPTS = "Too many wrong codes. Wait an hour, then get a new code in TNI Ops."
LINKED = (
    "Linked. Ask me about policies, customers, certificates or Bitrix deals. Type /help for tips."
)
SORRY = "Something went wrong and I couldn't answer that. Try again in a minute."
NOT_YOURS = "Only the person who asked can press this."
REPORT_STARTED = "Creating the report. I'll send the file here when it's ready."
REPORT_PRIVATE = "The report has customer data, so I'll send it to you in our private chat."
REPORT_SLOW = "The report is taking longer than usual. It will be under Reports in TNI Ops."
REPORT_TOO_LARGE = "The report is too large to send in Bitrix. It is under Reports in TNI Ops."
REPORT_FAILED = "The report could not be created. Try again in a few minutes."
BUTTON_GONE = "This button has expired. Ask me again."
ALREADY_PRESSED = "Already done."
CARD_DONE, CARD_EXPIRED = "Done.", "Expired."
CARD_REPLACED, CARD_NOT_DONE = "Replaced by a newer card.", "Not done."
SUMMARY_USAGE = "Use /summary, with a part if you like (intakes, quotes, requests, renewals) and a day (2026-10-23), two days up to a week apart, or week. Like: /summary requests week."
SUMMARY_FAILED = "I couldn't make the summary. Try again in a minute."
SUMMARY_SENT_PRIVATELY = "I sent you the summary in our private chat."
SUMMARY_MENU_SENT_PRIVATELY = "I sent you the summary buttons in our private chat."
SUMMARY_CHARTS_FAILED = "I couldn't send the charts this time; the numbers above are complete."
SUMMARY_MENU = (
    ("Full summary", "/summary all"),
    ("Full summary, last 7 days", "/summary week"),
    ("Service requests", "/summary requests"),
    ("Quotes and cancellations", "/summary quotes"),
    ("Intakes and sales", "/summary intakes"),
    ("Renewals", "/summary renewals"),
    ("CCM report", "/summary ccm"),
)
_PART_GROUPS = (
    ("all", ("all", "full")),
    ("intakes", ("intakes", "intake", "sales")),
    ("quotes", ("quotes", "quote", "pipeline")),
    ("requests", ("requests", "request")),
    ("renewals", ("renewals", "renewal")),
    ("ccm", ("ccm", "ccms")),
)
SUMMARY_PARTS = {a: p for p, xs in _PART_GROUPS for a in xs}
_NO_PERM, _CRM_BAD = "Not done: not permitted.", "Not done: Bitrix did not accept it."
CARD_FAILURE_REASONS = {
    "agent.action_expired": CARD_EXPIRED,
    "agent.action_cancelled": CARD_REPLACED,
    **dict.fromkeys(("agent.action_executed", "agent.action_executing"), CARD_DONE),
    **dict.fromkeys(("agent.access_revoked", "auth.missing_capability"), _NO_PERM),
    "agent.action_unsupported": "Not done: unavailable.",
    "agent.action_outcome_unknown": "Not done: outcome uncertain, check before retrying.",
    "coi.preparation_changed": "Not done: policy or holder changed.",
    "coi.holder_changed": "Not done: holder changed.",
    "coi.holder_exists": "Not done: holder already exists.",
    "coi.holder_unchanged": "Not done: address already matches.",
    **dict.fromkeys(("crm.unavailable", "crm.refused"), _CRM_BAD),
}
_LINK_REPLIES = {
    "linked": (LINKED, None),
    "locked": (TOO_MANY_LINK_ATTEMPTS, "bitrix_bot.link_locked"),
    "taken": (
        "This Bitrix account is already linked to another TNI Ops user. Unlink it there first.",
        "bitrix_bot.link_taken",
    ),
    "not_allowed": (
        "That TNI Ops account can't use the assistant, so I didn't link it.",
        "bitrix_bot.link_not_allowed",
    ),
}
_NO_ANS = "I couldn't work that out. Try rephrasing the question."
_PROV_DOWN = "The AI service didn't answer. Try again in a minute."
RUN_FAILURES = {
    "agent.deadline": "That took too long, so I stopped. Try a narrower question.",
    **dict.fromkeys(("agent.provider_unavailable", "agent.provider_timeout"), _PROV_DOWN),
    "agent.provider_busy": "The AI service is busy. Try again in a minute.",
    "agent.provider_unconfigured": "The AI service needs configuration. Contact an administrator.",
    "agent.provider_refusal": "The AI service declined to answer that. Try rephrasing the question.",
    **dict.fromkeys(
        ("agent.model_no_answer", "agent.invalid_tool_calls", "agent.empty_answer"), _NO_ANS
    ),
    "agent.budget_exceeded": "That needed more lookup steps than one answer allows; try asking for fewer items at a time.",
    "agent.output_truncated": "The reply reached the length limit before it could finish. Try asking for fewer items at a time.",
    "agent.access_revoked": NOT_ALLOWED,
    "agent.disabled": TURNED_OFF,
    "agent.cancelled": "That reply was stopped.",
}
_ROLLOVER = frozenset(
    {"agent.config_changed", "agent.history_incompatible", "agent.history_withheld", "agent.closed"}
)
_SHOWN = frozenset(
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
    def __init__(self, message: str, *, status: str | None = None) -> None:
        super().__init__(message)
        self.status = status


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
        return self.role in {UserRole.OPERATOR.value, UserRole.ADMIN.value, "user"}


def strip_mentions(text: str, bot_id: int | None) -> str:
    return _MENTION.sub(
        lambda m: "" if bot_id and m.group(1) == str(bot_id) else m.group(2), text
    ).strip()


def help_text(summary: bool) -> str:
    mid = (
        "/summary: buttons for the summaries you get, in our private chat. Or go straight to "
        "one: /summary all, or a part (intakes, quotes, requests, renewals), with a day "
        "(2026-10-23), two days, or week for the last 7 days. Like: /summary requests week\n"
        if summary
        else ""
    )
    return (
        "Ask me about policies, customers, certificates or Bitrix deals, like: "
        "Which policies expire this month?\n\n"
        "For a COI, press Generate COI on the card and the PDF arrives here.\n\n"
        f"{mid}/new: start a fresh conversation\n/help: show this message"
    )


def unknown_command(word: str, summary: bool = False) -> str:
    return f"I don't know /{word}. Commands: {'/summary, ' if summary else ''}/new, /help."


def offers_summary(service) -> bool:
    return any(t.name == "daily_summary" for t in service.registry.visible_tools(service.context))


def summary_menu(profile: str) -> list[tuple[str, str]]:
    if profile == "full":
        return list(SUMMARY_MENU)
    if profile == "agent_manager":
        return [
            ("Intakes" if label == "Intakes and sales" else label, cmd)
            for label, cmd in SUMMARY_MENU
            if label != "CCM report"
        ]
    return []


def summary_args(rest: str | None, today: date) -> dict[str, str] | None:
    args: dict[str, str] = {}
    days, week = [], False
    for w in (rest or "").lower().split():
        if w in SUMMARY_PARTS and "part" not in args:
            args["part"] = SUMMARY_PARTS[w]
        elif w == "week" and not week and not days:
            week = True
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", w) and len(days) < 2 and not week:
            days.append(w)
        elif w != "to" or len(days) != 1:
            return None
    if args.get("part") == "all":
        args.pop("part")
    if week:
        days = [(today - timedelta(days=7)).isoformat(), (today - timedelta(days=1)).isoformat()]
    if days:
        args |= {"day_from": days[0], "day_to": days[-1]}
    return args


def card_number(action_id: str) -> str:
    return str(int(action_id.replace("-", "")[:8], 16) % 9000 + 1000)


def card_header(action_id: str, summary: dict[str, Any] | None) -> str:
    d = summary if isinstance(summary, dict) else {}
    return f"[b]{fmt.inert(str(d.get('title') or 'Confirm this?'))}[/b] #{card_number(action_id)}"


def _clip(text: str, lim: int) -> str:
    return text if len(text) <= lim else text[: lim - 1].rstrip() + "…"


def card_failure_line(error_code: str | None, detail: str | None = None) -> str:
    if error_code and error_code in CARD_FAILURE_REASONS:
        return CARD_FAILURE_REASONS[error_code]
    first = next((ln.strip() for ln in (detail or "").splitlines() if ln.strip()), "")
    return f"Not done: {_clip(fmt.inert(first), 120)}" if first else CARD_NOT_DONE


def card_grid(summary: dict[str, Any]) -> list[dict[str, str]]:
    fields = summary.get("fields") if isinstance(summary.get("fields"), list) else []
    rows = [
        (f.get("label"), f.get("value"), bool(f.get("long"))) for f in fields if isinstance(f, dict)
    ]
    if summary.get("note"):
        rows.append(("Note", summary["note"], True))
    out = []
    for lbl, val, lng in rows:
        if str(val or "").strip():
            lim = CARD_LONG_VALUE_CHARS if lng else CARD_VALUE_CHARS
            n, v = _clip(fmt.inert(str(lbl or "")), 80), _clip(fmt.inert(str(val)), lim)
            out.append({"NAME": n, "VALUE": v, "DISPLAY": "LINE"})
    return out


def pressed_button(text: str) -> tuple[str, str] | None:
    if (m := _PRESS.match(text.strip())) is None:
        return None
    words = " ".join(m.group(1).split()).casefold()
    return next(
        ((kind, m.group(2)) for kind, label in BITRIX_ACTIONS.items() if label.casefold() == words),
        None,
    )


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
        self.runtime, self.client, self.settings = runtime, client, settings
        self.clock, self.monotonic, self.sleep = clock, monotonic, sleep
        self._last_notify_at: dict[str, float] = {}

    async def _db(self, op, *args, commit: bool = True, swallow: str | None = None, **kwargs):
        def run():
            with self.runtime.unit_of_work() as uow:
                res = op(uow.session, *args, **kwargs)
                if commit:
                    uow.commit()
                return res

        try:
            return await asyncio.to_thread(run)
        except Exception as exc:
            if swallow is None:
                raise
            log_failure(logger, swallow, exc)
            return None

    async def _bx(self, fn, *args, err_msg: str, **kwargs):
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except BitrixApiError as exc:
            raise DeliveryError(err_msg, code=exc.code) from exc

    async def send(self, dialog_id: str, text: str, *, reply_to: int | None = None) -> None:
        msg = "Bitrix did not take the reply."
        await self._bx(self.client.send, dialog_id, text, reply_to=reply_to, err_msg=msg)

    async def _send_all(self, dialog_id: str, msgs: list[str], *, reply_to: int | None = None):
        for i, m in enumerate(msgs):
            await self.send(dialog_id, m, reply_to=reply_to if i == 0 else None)

    @staticmethod
    def _reply_to(item: inbox.InboxItem) -> int | None:
        mid = item.message_id or ""
        return None if item.is_private or not mid.isdigit() else int(mid)

    async def _reply(self, item, text: str, code=None, *, quote=False, run_id=None) -> Outcome:
        await self.send(item.dialog_id, text, reply_to=self._reply_to(item) if quote else None)
        return Outcome("answered", code, run_id)

    async def _notify_action(
        self, dialog_id: str, *, status_code: str = st.THINKING_STATUS
    ) -> bool:
        now = self.monotonic()
        if (last := self._last_notify_at.get(dialog_id)) is not None and now - last < 2.0:
            return False
        self._last_notify_at[dialog_id] = now
        if len(self._last_notify_at) > 1000:
            cut = now - THINKING_RENEW_SECONDS
            self._last_notify_at = {d: ts for d, ts in self._last_notify_at.items() if ts >= cut}
        try:
            fn = self.client.notify_action
            await asyncio.to_thread(
                fn, dialog_id, status_code=status_code, seconds=THINKING_SECONDS
            )
        except Exception as exc:
            log_failure(logger, "bitrix bot status notify failed", exc)
        return True

    def link_instructions(self) -> str:
        url = f"{self.settings.public_origin}/bitrix-chat"
        return (
            "Ask a TNI Ops admin to add you. If you use TNI Ops, you can link yourself: "
            f"open [url={url}]Bitrix chat[/url], choose Get link code and send me the line it shows."
        )

    # Entry point -------------------------------------------------------------

    async def handle(self, item: inbox.InboxItem) -> Outcome | None:
        try:
            out = await self._handle(item)
        except DeliveryError as exc:
            if exc.code is None:
                log_failure(logger, "bitrix bot reply not delivered", exc)
                return None
            logger.warning("bitrix bot reply refused by Bitrix: %s", exc.code[:64])
            out = Outcome("failed", "bitrix_bot.undeliverable")
        except Exception as exc:
            log_failure(logger, "bitrix bot dispatch failed", exc)
            with suppress(DeliveryError):
                await self.send(item.dialog_id, SORRY)
            out = Outcome("failed", "bitrix_bot.failed")
        kw = {
            "status": out.status,
            "error_code": out.error_code,
            "run_id": out.run_id,
            "now": self.clock(),
        }
        await self._db(inbox.finish, item.id, **kw)
        return out

    async def _handle(self, item: inbox.InboxItem) -> Outcome:
        group = not item.is_private

        def say(text: str, code: str | None = None, quote: bool = False):
            return self._reply(item, text, code, quote=quote)

        if item.kind == "join":
            if group:
                return await say(GROUP_WELCOME)
            linked = await self._db(self._linked_user, item, commit=False)
            return await say(WELCOME_LINKED if linked else self.link_instructions())
        if self.clock() - item.received_at > timedelta(minutes=30):
            return await say(MISSED, "bitrix_bot.stale")
        text = strip_mentions(item.text, self.settings.bot_id) if group else item.text.strip()
        cmd = _CMD_RE.match(text)
        raw = cmd.group(1).lower() if cmd else None
        name = raw if raw in {None, "help", "new", "link", "summary"} else "unknown"
        rest = (
            raw if name == "unknown" else (((cmd.group(2) or "").strip() or None) if cmd else None)
        )
        if group and (seen := links.codes_in(text)):
            cancelled = await self._db(
                links.cancel_codes, tenant_id=item.tenant_id, codes=seen, now=self.clock()
            )
            if cancelled:
                return await say(GROUP_CODE_CANCELLED, "bitrix_bot.group_link", True)
        if pressed := pressed_button(text):
            return await self._press(item, pressed[1], pressed[0])
        if group and (name == "link" or _PLAIN_LINK.match(text)):
            return await say(GROUP_NO_LINK, "bitrix_bot.group_link", True)
        if name == "link" and rest:
            return await self._link(item, rest)
        linked = await self._db(self._linked_user, item, commit=False)
        if linked is None:
            if group:
                return await say(GROUP_NOT_LISTED, "bitrix_bot.not_linked", True)
            if plain := _PLAIN_LINK.match(text):
                return await self._link(item, plain.group(1).strip())
            return await say(self.link_instructions(), "bitrix_bot.not_linked")
        if name == "link":
            return await say(self.link_instructions())
        if name in {"unknown", "help"}:
            cid = f"bitrix-{item.event_id}"
            res = await asyncio.to_thread(self._service, linked, item.bitrix_user_id, cid)
            offered = not isinstance(res, str) and offers_summary(res[0])
            msg = unknown_command(rest or "", offered) if name == "unknown" else help_text(offered)
            return await say(msg, "bitrix_bot.unknown_command" if name == "unknown" else None)
        if name == "summary":
            return await self._summary(item, linked, rest)
        if name == "new":
            f = {"link_id": linked.link_id, "dialog_id": item.dialog_id}

            def clear_conv(s: Session) -> None:
                s.query(bm.BitrixBotConversation).filter_by(**f).update(
                    {"agent_session_id": None}, synchronize_session=False
                )

            await self._db(clear_conv)
            if not rest:
                return await say(NEW_STARTED)
            text = rest
        if not text:
            return await say(
                "I can only read text messages. Type your question.", "bitrix_bot.no_text"
            )
        if len(text) > 8000:
            return await say(
                "That message is too long. Keep it under 8,000 characters.", "bitrix_bot.too_long"
            )
        return await self._turn(item, linked, text)

    # Linking and conversations -----------------------------------------------

    @staticmethod
    def _linked_user(s: Session, item: inbox.InboxItem) -> LinkedUser | None:
        link = links.active_link(s, tenant_id=item.tenant_id, bitrix_user_id=item.bitrix_user_id)
        u = s.get(AppUser, link.user_id) if link is not None else None
        if link is None or u is None:
            return None
        return LinkedUser(link.id, u.id, u.email or "", u.role or "", u.status == "approved")

    async def _link(self, item: inbox.InboxItem, code: str) -> Outcome:
        kw = {
            "tenant_id": item.tenant_id,
            "bitrix_user_id": item.bitrix_user_id,
            "now": self.clock(),
        }
        res = await self._db(
            lambda s: (
                "locked"
                if inbox.recent_link_failures(s, **kw) >= 5
                else links.link_by_code(s, code_text=code, **kw)
            )
        )
        if res in _LINK_REPLIES:
            return await self._reply(item, *_LINK_REPLIES[res])
        msg = "That code isn't valid or has expired. " + self.link_instructions()
        return await self._reply(item, msg, inbox.LINK_INVALID)

    def _conversation(
        self, store: AgentStore, link_id: int, dialog_id: str, *, fresh: bool, codec: str
    ) -> tuple[str, int]:
        now, db, Conv = self.clock(), store.db, bm.BitrixBotConversation
        link = db.query(bm.BitrixBotLink).filter_by(id=link_id).with_for_update().one_or_none()
        if link is None or link.bitrix_user_id is None:
            raise err.ForbiddenError(
                "This Bitrix account is no longer linked.", error_code="agent.access_revoked"
            )
        row = db.query(Conv).filter_by(link_id=link.id, dialog_id=dialog_id).one_or_none()
        if row is None:
            row = Conv(
                tenant_id=link.tenant_id, link_id=link.id, dialog_id=dialog_id, created_at=now
            )
            db.add(row)
        idle = timedelta(hours=self.settings.idle_hours)
        if (
            row.agent_session_id
            and not fresh
            and row.last_message_at
            and now - row.last_message_at < idle
        ):
            with suppress(err.ResourceNotFoundError):
                sess = store.owned(row.agent_session_id)
                if (
                    sess.status == "active"
                    and sess.model == store.settings.model
                    and sess.codec == codec
                ):
                    row.last_message_at = now
                    return sess.id, sess.version
        try:
            created = store.create(model=store.settings.model, codec=codec, channel="bitrix")
        except err.ConflictError as exc:
            if exc.error_code != "agent.session_limit":
                raise
            in_use = {
                r.agent_session_id
                for r in db.query(Conv.agent_session_id).filter_by(link_id=link.id)
            }
            q = db.query(AgentSession.id).filter_by(
                tenant_id=store.tenant_id, user_id=store.user_id, channel="bitrix"
            )
            dropped = False
            for (sid,) in q.order_by(AgentSession.updated_at, AgentSession.id).limit(20).all():
                if sid not in in_use:
                    with suppress(err.ConflictError):
                        with db.begin_nested():
                            store.delete(sid)
                        dropped = True
                        break
            if not dropped:
                raise
            created = store.create(model=store.settings.model, codec=codec, channel="bitrix")
        row.agent_session_id, row.last_message_at = created["id"], now
        db.flush()
        return created["id"], created["version"]

    # Questions ---------------------------------------------------------------

    def _service(
        self, linked: LinkedUser, bx_uid: str, corr_id: str, *, allow_summary: bool = True
    ):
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
        ctx = RequestContext.from_actor(actor, role=role, correlation_id=corr_id)
        omit = frozenset() if allow_summary else frozenset({Capability.DAILY_SUMMARY_READ})

        def check_link(s: Session) -> None:
            filt = {"id": linked.link_id, "user_id": linked.user_id, "bitrix_user_id": bx_uid}
            if s.query(bm.BitrixBotLink.id).filter_by(**filt).first() is None:
                raise err.ForbiddenError(
                    "This Bitrix account is no longer linked.", error_code="agent.access_revoked"
                )

        return self.runtime.agent.service(
            ctx, web_session_id=None, access_check=check_link, omit_capabilities=omit
        ), actor

    async def _agent(
        self, item: inbox.InboxItem, linked: LinkedUser, *, allow_summary: bool = True
    ):
        cid = f"bitrix-{item.event_id}"
        res = await asyncio.to_thread(
            self._service, linked, item.bitrix_user_id, cid, allow_summary=allow_summary
        )
        if isinstance(res, str):
            msg = NOT_ALLOWED if res == "agent.access_revoked" else TURNED_OFF
            return await self._reply(item, msg, res)
        return res

    def _confirmable(self, atype: object) -> bool:
        return (
            bool(self.settings.report_jobs)
            if atype == "report.generate"
            else atype in BITRIX_ACTIONS
        )

    def _reply_links(self, sources: list[dict[str, Any]], text: str) -> list[fmt.ReplyLink]:
        if not (portal := bitrix_portal_url(self.runtime.settings)):
            return []
        named = set(_NUMBER.findall(text))
        return [
            fmt.ReplyLink(label=str(s.get("label") or "Open"), url=url)
            for s in sources
            if s.get("kind") in CRM_KINDS
            and str(s.get("id")) in named
            and (url := deal_url(portal, str(s.get("id"))))
        ]

    async def _finish_reply(
        self, item, linked, run_id: str, text="", sources=(), actions=(), code=None
    ) -> Outcome:
        if code is not None:
            return await self._reply(item, RUN_FAILURES.get(code, SORRY), code, run_id=run_id)
        buttons, prepared = [], []
        for a in actions:
            if a.get("status") != "pending":
                continue
            if self._confirmable(a.get("type")):
                buttons.append(a)
            else:
                summ = a.get("summary") if isinstance(a.get("summary"), dict) else {}
                label = summ.get("confirm_label")
                if not label:
                    spec = self.runtime.agent.actions().get(str(a.get("type") or ""))
                    label = spec.label if spec else "an action"
                prepared.append(str(label))
        rlinks = self._reply_links(list(sources), text)
        msgs = fmt.to_bitrix(text, prepared=prepared, can_confirm=linked.web_access, sources=rlinks)
        await self._send_all(item.dialog_id, msgs, reply_to=self._reply_to(item))
        for action in buttons:
            await self._send_action_card(
                item.dialog_id, action, group=not item.is_private, tenant_id=item.tenant_id
            )
        return Outcome("answered", None, run_id)

    async def _turn(self, item: inbox.InboxItem, linked: LinkedUser, text: str) -> Outcome:
        started = await self._agent(item, linked, allow_summary=item.is_private)
        if isinstance(started, Outcome):
            return started
        service, _ = started
        key, desired, sent_st, last_at = (
            f"bitrix-event-{item.event_id}",
            st.THINKING_STATUS,
            None,
            None,
        )

        async def sync(code: str) -> None:
            nonlocal desired, sent_st, last_at
            desired = code
            due = last_at is None or self.monotonic() - last_at >= THINKING_RENEW_SECONDS
            if (desired != sent_st or due) and await self._notify_action(
                item.dialog_id, status_code=desired
            ):
                sent_st, last_at = desired, self.monotonic()

        await sync(st.THINKING_STATUS)
        fresh, adm, cmd, sid = False, None, None, None
        for _ in range(3):
            try:

                def load_conv(s: AgentStore, *, is_fresh: bool = fresh):
                    return self._conversation(
                        s, linked.link_id, item.dialog_id, fresh=is_fresh, codec=service.codec
                    )

                sid, ver = await service.work(load_conv, commit=True)
                cmd = TurnCommand(text, ver, key)
                adm = await service.admit(sid, cmd)
                break
            except err.ConflictError as exc:
                if exc.error_code == "agent.stale_version":
                    continue
                if exc.error_code in _ROLLOVER:
                    fresh = True
                    continue
                return await self._refused(item, exc)
            except err.ResourceNotFoundError:
                fresh = True
            except err.ApplicationError as exc:
                return await self._refused(item, exc)
        if adm is None:
            return await self._reply(
                item, "I'm busy with that conversation. Try again shortly.", "agent.busy"
            )
        if adm.duplicate:
            return await self._resend(item, linked, service, sid, adm.run_id)

        proposed, replaced_ids, final = [], [], None
        by_lbl = {t.display_label: t.name for t in service.registry.visible_tools(service.context)}
        async for ev in service.stream(adm, cmd, include_tool_name=True):
            kind = ev.get("type")
            if kind == "tool.started":
                tname = ev.get("tool") or by_lbl.get(ev.get("label", ""))
                spec = service.registry.get(tname) if tname else None
                feat = service.registry.feature_of(tname) if tname else None
                code = st.status_for_tool(
                    tname, feature=feat.name if feat else None, effect=spec.effect if spec else None
                )
                await sync(code)
            elif kind in {"tool.completed", "assistant.delta"}:
                await sync(st.THINKING_STATUS if kind == "tool.completed" else st.COMPOSING_STATUS)
            elif kind == "action.proposed":
                act = ev.get("action") or {}
                if repl := list(act.get("replaced") or ()):
                    proposed = [a for a in proposed if a.get("id") not in set(repl)]
                    replaced_ids.extend(repl)
                if act.get("status") == "pending":
                    proposed.append(act)
            elif kind in {"run.completed", "run.failed", "run.cancelled"}:
                final = ev
            elif kind == "heartbeat" and final is None:
                await sync(desired)

        if replaced_ids:
            await self._clear_cards(item.tenant_id, replaced_ids, CARD_REPLACED)
        if final is None or final.get("type") != "run.completed":
            code = (final or {}).get("code") or "agent.interrupted"
            if proposed and (final is None or code == "agent.persistence_uncertain"):
                ids = list(dict.fromkeys(str(a.get("id") or "") for a in proposed if a.get("id")))
                if ids:
                    upd = {"status": "expired", "payload": None, "error_code": code}

                    def expire_pending(s: Session) -> None:
                        s.query(AA).filter(
                            AA.tenant_id == item.tenant_id, AA.id.in_(ids), AA.status == "pending"
                        ).update(upd, synchronize_session=False)

                    await self._db(
                        expire_pending, swallow="bitrix bot could not expire failed turn actions"
                    )
            return await self._finish_reply(item, linked, adm.run_id, code=code)
        t_out, srcs = str(final.get("text") or ""), list(final.get("sources") or [])
        return await self._finish_reply(item, linked, adm.run_id, t_out, srcs, proposed)

    # Daily summary -----------------------------------------------------------

    async def _summary(self, item: inbox.InboxItem, linked: LinkedUser, rest: str | None):
        started = await self._agent(item, linked)
        if isinstance(started, Outcome):
            return started
        service, _ = started
        if not offers_summary(service):
            return await self._reply(item, unknown_command("summary"), "bitrix_bot.unknown_command")
        from core.application.agent.daily_summary.feature import default_days
        from core.application.agent.daily_summary.profiles import profile_for

        today = business_time.eastern_date(self.clock())
        if not (rest or "").strip():
            if not item.is_private:
                await self.send(
                    item.dialog_id, SUMMARY_MENU_SENT_PRIVATELY, reply_to=self._reply_to(item)
                )
            profile = await self._db(profile_for, service.context, commit=False)
            first, last = default_days(today)
            kb = [
                {"TEXT": label, "ACTION": "SEND", "ACTION_VALUE": cmd}
                for label, cmd in summary_menu(profile)
            ]
            if kb:
                kb[0]["BG_COLOR_TOKEN"] = "primary"

            def fmt_day(d: date) -> str:
                return d.strftime("%a, %b %d").replace(" 0", " ")

            span = fmt_day(first) if first == last else f"{fmt_day(first)} to {fmt_day(last)}"
            prompt = f"[b]Which summary?[/b] Each covers {span} unless you add a day or week after /summary, like /summary requests week."
            err_m = "Bitrix did not take the summary buttons."
            await self._bx(
                self.client.send_card, item.bitrix_user_id, prompt, keyboard=kb, err_msg=err_m
            )
            return Outcome("answered")
        args = summary_args(rest, today)
        if args is not None and args.get("part", "all") != "all":
            profile = await self._db(profile_for, service.context, commit=False)
            parts = {
                SUMMARY_PARTS.get(s.removeprefix("/summary ").strip(), "all")
                for _, s in summary_menu(profile)
            }
            if args["part"] not in ({"all"} | parts):
                args = None
        if args is None:
            return await self._reply(item, SUMMARY_USAGE, "bitrix_bot.summary_usage")
        if not item.is_private:
            await self.send(item.dialog_id, SUMMARY_SENT_PRIVATELY, reply_to=self._reply_to(item))
        return await self.deliver_summary(service, item.bitrix_user_id, args)

    async def morning_summary(self, linked: LinkedUser, bitrix_user_id: str, day: date) -> Outcome:
        cid = f"bitrix-morning-{linked.link_id}"
        started = await asyncio.to_thread(self._service, linked, bitrix_user_id, cid)
        if isinstance(started, str):
            return Outcome("ignored", started)
        if not offers_summary(started[0]):
            return Outcome("ignored", "bitrix_bot.summary_not_shared")
        from core.application.agent.daily_summary.feature import default_days

        first, last = default_days(day)
        days = {"day_from": first.isoformat(), "day_to": last.isoformat()}
        return await self.deliver_summary(started[0], bitrix_user_id, days, asked=False)

    async def deliver_summary(
        self, service, dialog_id: str, args: dict[str, str], *, asked: bool = True
    ) -> Outcome:
        await self._notify_action(dialog_id, status_code=st.ANALYZING_STATUS)
        from core.application.agent.daily_summary.feature import direct_summary

        outcome = await asyncio.to_thread(direct_summary, service, {**args, "with_trend": True})
        if outcome.status == "invalid_arguments":
            await self.send(dialog_id, SUMMARY_USAGE)
            return Outcome("answered", "bitrix_bot.summary_usage")
        if outcome.status != "ok":
            if not asked:
                raise SummaryNotMadeError(
                    f"The daily summary tool returned {outcome.status}.", status=outcome.status
                )
            await self.send(dialog_id, SUMMARY_FAILED)
            return Outcome("answered", f"bitrix_bot.summary_{outcome.status}")
        portal, ev = (
            bitrix_portal_url(self.runtime.settings),
            outcome.envelope.get("evidence") or [],
        )
        dl = {
            str(s["id"]): deal_url(portal, str(s["id"]))
            for s in ev
            if s.get("kind") in CRM_KINDS and portal
        }
        data = outcome.envelope.get("data") or {}
        await self._send_all(dialog_id, fmt.linked_card(str(data.get("card") or ""), dl))
        if (data.get("trend") or {}).get("days") or {"renewals", "ccm"} & set(data):
            from core.application.agent.daily_summary.report import render_pdf, render_png

            try:
                pdf = await asyncio.to_thread(render_pdf, data)
                png = await asyncio.to_thread(render_png, pdf)
                part = data.get("part", "all")
                suf = f"-to-{data['day_to']}" if data.get("day_to") != data.get("day_from") else ""
                name = f"{'daily-summary' if part == 'all' else part}-{data['day_from']}{suf}"
                for fname, blob in ((f"{name}.png", png), (f"{name}.pdf", pdf)):
                    await asyncio.to_thread(self.client.upload_file, dialog_id, fname, blob)
            except Exception as exc:
                log_failure(logger, "daily summary charts failed", exc)
                await self.send(dialog_id, SUMMARY_CHARTS_FAILED)
        return Outcome("answered")

    # Confirmation buttons & artifact delivery --------------------------------

    async def _send_action_card(
        self, dialog_id: str, action: dict[str, Any], *, group: bool, tenant_id: int = TENANT_ID
    ) -> None:
        summary = action.get("summary") if isinstance(action.get("summary"), dict) else {}
        grid, label = card_grid(summary), BITRIX_ACTIONS[str(action.get("type"))]
        aid = str(action.get("id") or "")
        sent = f"{label} #{card_number(aid)}"
        if group and self.settings.bot_id:
            sent = f"[USER={self.settings.bot_id}]TNI Assistant[/USER] {sent}"
        kb = [{"TEXT": label, "ACTION": "SEND", "ACTION_VALUE": sent, "BG_COLOR_TOKEN": "primary"}]
        attach = {"COLOR_TOKEN": "primary", "BLOCKS": [{"GRID": grid}]} if grid else None
        kw = {"attach": attach, "keyboard": kb, "err_msg": "Bitrix did not take the card."}
        mid = await self._bx(self.client.send_card, dialog_id, card_header(aid, summary), **kw)
        if mid and int(mid) > 0 and aid:
            Card, m_id = bm.BitrixBotCard, int(mid)

            def save(s: Session) -> None:
                ok = s.query(AA.id).filter_by(id=aid, tenant_id=tenant_id).one_or_none()
                dup = (
                    s.query(Card.id)
                    .filter_by(tenant_id=tenant_id, action_id=aid, bitrix_message_id=m_id)
                    .one_or_none()
                )
                if ok and not dup:
                    s.add(
                        Card(
                            tenant_id=tenant_id,
                            action_id=aid,
                            dialog_id=dialog_id,
                            bitrix_message_id=m_id,
                            created_at=self.clock(),
                        )
                    )
                    s.flush()

            await self._db(save, swallow="bitrix bot could not record card message")

    async def _clear_cards(
        self, tenant_id: int, action_ids: Sequence[str], final_line: str
    ) -> None:
        if not (ids := list(dict.fromkeys(aid for aid in action_ids if aid))):
            return
        Card = bm.BitrixBotCard

        def load(s: Session):
            q = s.query(Card.bitrix_message_id, AA.id, AA.summary).join(AA, AA.id == Card.action_id)
            q = q.filter(
                Card.tenant_id == tenant_id, Card.action_id.in_(ids), AA.tenant_id == tenant_id
            )
            return [
                (int(m), f"{card_header(a, sm)}\n{final_line}")
                for m, a, sm in q.order_by(Card.id).all()
            ]

        sw = "bitrix bot could not load cards to update"
        for mid, text in await self._db(load, commit=False, swallow=sw) or ():
            try:
                await asyncio.to_thread(self.client.update_message, mid, text=text, keyboard="N")
            except Exception as exc:
                log_failure(logger, "bitrix bot could not update card message", exc)

    @staticmethod
    def _action_dialog_id(s: Session, action: AA) -> str | None:
        for model, filt, order in (
            (bm.BitrixBotCard, {"action_id": action.id}, bm.BitrixBotCard.id.desc()),
            (bm.BitrixBotInbox, {"run_id": action.run_id}, None),
            (bm.BitrixBotConversation, {"agent_session_id": action.session_id}, None),
        ):
            q = s.query(model.dialog_id).filter_by(tenant_id=action.tenant_id, **filt)
            if (d := (q.order_by(order) if order is not None else q).limit(1).scalar()) is not None:
                return str(d)
        return None

    async def _press(self, item: inbox.InboxItem, number: str, action_type: str) -> Outcome:
        def say(text: str, code: str | None = None, quote: bool = False):
            return self._reply(item, text, code, quote=quote)

        if not self._confirmable(action_type):
            return await say(BUTTON_GONE, "bitrix_bot.action_unavailable", True)
        linked, since = (
            await self._db(self._linked_user, item, commit=False),
            self.clock() - timedelta(days=1),
        )

        def find(s: Session):
            q = s.query(AA).filter(
                AA.tenant_id == item.tenant_id,
                AA.action_type == action_type,
                AA.created_at >= since,
            )
            rows = [
                r for r in q.order_by(AA.created_at.desc()).all() if card_number(r.id) == number
            ]
            own = [r for r in rows if linked is not None and r.user_id == linked.user_id]
            if not own:
                return ("others" if rows else "gone"), None
            # Bind confirmation and uploaded files to the originating dialog.
            mine = [r for r in own if self._action_dialog_id(s, r) == item.dialog_id]
            pending = [r for r in mine if r.status == "pending"]

            def pick(r: AA):
                return (r.session_id, r.id, r.status, r.error_code)

            if len(pending) == 1:
                return "pending", pick(pending[0])
            if mine and not pending and mine[0].status in {"executing", "executed"}:
                return "pressed", pick(mine[0])
            return ("gone", pick(mine[0]) if not pending and len(mine) == 1 else None)

        found, target = await self._db(find, commit=False)
        resend = found == "pressed" and item.attempts > 1
        if found == "others":
            return await say(NOT_YOURS, "bitrix_bot.not_owner", True)
        if found == "pressed" and not resend:
            if target:
                await self._clear_cards(item.tenant_id, [target[1]], CARD_DONE)
            return await say(ALREADY_PRESSED, "bitrix_bot.already_pressed", True)
        if found == "gone" or linked is None:
            if target and linked:
                _, aid, gst, gerr = target
                c = gerr if gst == "failed" else f"agent.action_{gst}"
                ln = (
                    card_failure_line(c)
                    if gst in {"expired", "cancelled", "failed"}
                    else CARD_EXPIRED
                )
                await self._clear_cards(item.tenant_id, [aid], ln)
            return await say(BUTTON_GONE, "bitrix_bot.action_unavailable", True)

        session_id, action_id, _, _ = target

        def clear(line: str):
            return self._clear_cards(item.tenant_id, [action_id], line)

        started = await self._agent(item, linked)
        if isinstance(started, Outcome):
            if started.error_code == "agent.access_revoked":
                await clear(card_failure_line("agent.access_revoked"))
            return started
        service, actor = started
        result: dict[str, Any] = {}
        if not resend:
            await self._notify_action(item.dialog_id)
            try:
                result = await service.confirm_action(
                    session_id, action_id, f"bitrix-press-{item.event_id}"
                )
            except (err.ResourceNotFoundError, err.ConflictError) as exc:
                codes = set(CARD_FAILURE_REASONS) | {"agent.action_failed"}
                if isinstance(exc, err.ConflictError) and exc.error_code in codes:
                    await clear(card_failure_line(exc.error_code))
                return await say(BUTTON_GONE, "bitrix_bot.action_unavailable")
            except err.ApplicationError as exc:
                if exc.error_code in {"auth.missing_capability", "agent.access_revoked"}:
                    await clear(card_failure_line(exc.error_code, exc.detail))
                return await self._refused(item, exc)

        def settled(s: Session):
            r = s.get(AA, action_id)
            return (r.status, dict(r.outcome or {})) if r is not None else (None, {})

        status, outcome = await self._db(settled, commit=False)
        if resend:
            if status in {"executed", "executing"}:
                delivered = (
                    await self._deliver(item, actor, outcome) if status == "executed" else False
                )
                await clear(CARD_DONE)
                if delivered:
                    return Outcome("answered")
            return await say(ALREADY_PRESSED, "bitrix_bot.already_pressed", True)
        run_id = result.get("run_id")
        if status != "executed":
            text = str(result.get("text") or "") or SORRY
            code = result.get("error_code") or "agent.action_failed"
            await clear(card_failure_line(code, text))
            await self._send_all(item.dialog_id, fmt.to_bitrix(text))
            return Outcome("answered", code, run_id)
        await clear(CARD_DONE)
        if not await self._deliver(item, actor, outcome):
            await self._send_all(item.dialog_id, fmt.to_bitrix(str(result.get("text") or "Done.")))
        return Outcome("answered", None, run_id)

    def _report_state(self, s: Session, actor: AuditActor, job_uuid: str):
        rj = self.runtime.report_jobs(s, actor=actor)
        detail = rj.detail(job_uuid)
        if detail is None:
            return "failed"
        sv = detail.snapshot.status
        if sv != JobStatus.SUCCEEDED:
            return "failed" if sv.is_terminal else "running"
        art = rj.artifact_record(job_uuid)
        if (
            not art
            or art.status != "ready"
            or (art.expires_at and art.expires_at <= datetime.utcnow())
        ):
            return "failed"
        if int(art.byte_count) > MAX_UPLOAD_BYTES:
            return "too_large"
        return (
            str(art.storage_key),
            str(art.filename),
            str(art.artifact_uuid),
            int(art.byte_count),
            str(art.sha256),
        )

    async def _deliver(self, item: inbox.InboxItem, actor: AuditActor, outcome: dict) -> bool:
        if not (job_uuid := str(outcome.get("job_uuid") or "")):
            return False
        kind = await self._db(
            lambda s: s.query(Job.job_type).filter(Job.job_uuid == job_uuid).scalar(), commit=False
        )
        is_coi = kind == COI_GENERATE_PDF_JOB_TYPE
        if is_coi:

            def load_meta(s: Session):
                return self.runtime.coi_composition(s, actor=actor).ready_artifact_metadata(
                    job_uuid, require_pdf=True
                )

            key, fname, _, art_uuid, size, sha = await self._db(load_meta, commit=False)
            target, msg, err_msg = (
                item.dialog_id,
                "Here is your COI.",
                "Bitrix did not take the certificate.",
            )
            rec_lbl = "bitrix bot could not record COI delivery"

            def record(s: Session, b: bytes) -> None:
                self.runtime.coi_composition(s, actor=actor).record_download(
                    job_uuid=job_uuid,
                    artifact_uuid=art_uuid,
                    byte_count=len(b),
                    content=b,
                    channel="bitrix_upload",
                )
        elif kind in SUPPORTED_REPORT_JOB_TYPES:
            target = item.dialog_id if item.is_private else item.bitrix_user_id
            if not item.is_private:
                await self.send(item.dialog_id, REPORT_PRIVATE, reply_to=self._reply_to(item))
            await self.send(target, REPORT_STARTED)
            deadline, renewed = self.monotonic() + REPORT_WAIT_SECONDS, self.monotonic()
            while (
                meta := await self._db(self._report_state, actor, job_uuid, commit=False)
            ) == "running":
                if self.monotonic() > deadline:
                    await self.send(target, REPORT_SLOW)
                    return True
                if self.monotonic() - renewed >= 60:
                    await self._db(inbox.renew, item.id, now=self.clock())
                    renewed = self.monotonic()
                await self.sleep(3)
            if isinstance(meta, str):
                await self.send(target, REPORT_TOO_LARGE if meta == "too_large" else REPORT_FAILED)
                return True
            key, fname, art_uuid, size, sha = meta
            msg, err_msg = "Here is your report.", "Bitrix did not take the report."
            rec_lbl = "bitrix bot could not record report download"

            def record(s: Session, b: bytes):
                kw = {
                    "category": "database",
                    "outcome": "success",
                    "actor": actor,
                    "object_type": "artifact",
                    "object_id": art_uuid,
                    "metadata": {"job_uuid": job_uuid, "byte_count": len(b), "channel": "bitrix"},
                    "commit": False,
                }
                self.runtime.audit(s).record("database.report_artifact_downloaded", **kw)
        else:
            return False

        content = await asyncio.to_thread(self.runtime.artifact_store().get, key)
        if len(content) != size or hashlib.sha256(content).hexdigest() != sha:
            if is_coi:
                raise err.ResourceNotFoundError("COI artifact was not found.")
            await self.send(target, REPORT_FAILED)
            return True
        await self._bx(
            self.client.upload_file, target, fname, content, message=msg, err_msg=err_msg
        )
        # Retry DB recording briefly in place after upload; never re-upload the file.
        for delay in (*RECORD_RETRY_DELAYS, None):
            try:
                await self._db(record, content)
                break
            except err.ApplicationError as exc:
                log_failure(logger, rec_lbl, exc)
                break
            except Exception as exc:
                if delay is None:
                    log_failure(logger, rec_lbl, exc)
                    break
                await self.sleep(delay)
        return True

    async def _refused(self, item: inbox.InboxItem, exc: err.ApplicationError) -> Outcome:
        code = exc.error_code or "agent.refused"
        busy = "You already have a reply running, maybe in TNI Ops. Try again when it finishes."
        text = (
            busy
            if code == "agent.busy"
            else (exc.detail if code in _SHOWN else RUN_FAILURES.get(code, SORRY))
        )
        return await self._reply(item, text, code)

    async def _resend(self, item, linked, service, session_id: str, run_id: str) -> Outcome:
        deadline = self.monotonic() + service.settings.deadline_seconds + 30

        def poll_reply(store: AgentStore) -> dict[str, Any]:
            store.recover()
            return store.run_reply(session_id, run_id)

        while True:
            reply = await service.work(poll_reply, commit=True)
            if reply["status"] != "running" or self.monotonic() > deadline:
                break
            await self.sleep(2.0)
        failed = reply["status"] != "completed" or not reply["text"]
        code = (reply.get("error_code") or "agent.interrupted") if failed else None
        acts = list(reply.get("actions") or [])
        return await self._finish_reply(
            item, linked, run_id, reply["text"], reply["sources"], acts, code
        )
