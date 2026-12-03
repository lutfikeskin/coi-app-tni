"""Bitrix24 Chatbots 2.0 (``imbot.v2``) calls for the TNI Assistant bot.

The bot has its own inbound webhook (scope ``imbot``), separate from the CRM
webhook. Over a webhook every ``imbot.v2`` call except registration carries
``botId`` and ``botToken``. Events are fetched (``imbot.v2.Event.get``), not
pushed, so the application needs no public endpoint for them.

Bitrix field names stay in this module: callers get ``BotEvent`` and
``EventBatch``. Neither the webhook URL nor the bot token ever appears in an
error message.
"""

from __future__ import annotations

import base64
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import requests

from integrations.bitrix.client import BitrixApiError, BitrixClient

MAX_BOT_TOKEN_LENGTH, MAX_EVENT_TEXT, REQUEST_TIMEOUT_SECONDS = 40, 20_000, 15
THINKING_STATUS = "IMBOT_AGENT_ACTION_THINKING"
_STATUS_NAMES = [
    "THINKING",
    "SEARCHING",
    "GENERATING",
    "ANALYZING",
    "PROCESSING",
    "TRANSLATING",
    "CONNECTING",
    "CHECKING",
    "CALCULATING",
    "READING_DOCS",
    "COMPOSING",
]
INPUT_ACTION_STATUS_CODES = tuple(f"IMBOT_AGENT_ACTION_{c}" for c in _STATUS_NAMES)
EventKind = Literal["message", "join", "other"]
MAX_UPLOAD_BYTES, MAX_AVATAR_BYTES = 100 * 1024 * 1024, 5 * 1024 * 1024
AVATAR_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")
# Docs list "employee"; production portal sends "user" for staff.
STAFF_USER_TYPES = frozenset({"employee", "user"})


@dataclass(frozen=True)
class BotEvent:
    event_id: str
    kind: EventKind
    dialog_id: str
    author_id: str
    message_id: str | None
    text: str
    is_system: bool
    is_private: bool
    accepted: bool
    sent_at: datetime | None = None
    bitrix_type: str = ""
    refusals: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventBatch:
    events: list[BotEvent]
    next_offset: int | None
    has_more: bool


def _as_dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _flag(v: Any) -> bool:
    return v.strip().upper() in {"Y", "TRUE", "1"} if isinstance(v, str) else bool(v)


def _utc(v: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(_text(v))
    except ValueError:
        return None
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else None


def _pos_int(v: Any) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def refusal_reasons(user: dict[str, Any], chat: dict[str, Any]) -> list[str]:
    """Why a sender is not accepted; empty for an active employee in an ordinary chat.

    Staff are recognized by ``intranetUser`` (not in the docs, but sent by the
    production portal), so if Bitrix stops sending it everyone is refused.
    """
    if not user:
        return ["no user"]
    checks = (
        (_text(user.get("type")).lower() not in STAFF_USER_TYPES, "user type is not a staff type"),
        (not _flag(user.get("intranetUser")), "user is not an intranet user"),
        *((_flag(user.get(k)), f"user is {k}") for k in ("extranet", "bot", "connector")),
        ("active" in user and not _flag(user.get("active")), "user is inactive"),
        (_text(chat.get("entityType")).upper() == "LINES", "Open Channels chat"),
        (_flag(chat.get("extranet")), "extranet chat"),
    )
    return [r for bad, r in checks if bad]


def parse_event(raw: dict[str, Any]) -> BotEvent | None:
    """Parse one ``Event.get`` item; None when it has no usable id."""
    if not (eid := _text(raw.get("eventId"))):
        return None
    etype, data = _text(raw.get("type")).upper(), _as_dict(raw.get("data"))
    chat, user, msg = (_as_dict(data.get(k)) for k in ("chat", "user", "message"))
    priv = _text(chat.get("messageType")).upper() == "P" or _text(chat.get("type")) == "private"
    text, aid = _text(msg.get("text")), _text(user.get("id"))
    if etype in {"ONIMBOTV2MESSAGEADD", "ONIMBOTV2COMMANDADD"}:
        kind: EventKind = "message"
        aid = _text(msg.get("authorId")) or aid
        cmd = _as_dict(data.get("command"))
        if etype == "ONIMBOTV2COMMANDADD" and (name := _text(cmd.get("command"))):
            # Registered "/" commands arrive only as COMMANDADD, not MESSAGEADD.
            text = f"/{name.lstrip('/')} {_text(cmd.get('params'))}".strip()
    else:
        kind = "join" if etype == "ONIMBOTV2JOINCHAT" else "other"
    cid = _text(chat.get("id"))
    did = (
        aid
        if priv
        else (
            _text(data.get("dialogId"))
            or _text(chat.get("dialogId"))
            or (f"chat{cid}" if cid else "")
        )
    )
    ref = refusal_reasons(user, chat)
    is_sys = _flag(msg.get("isSystem")) or aid in {"", "0"}
    sent = _utc(msg.get("date")) or _utc(raw.get("date"))
    return BotEvent(
        event_id=eid,
        kind=kind,
        dialog_id=did,
        author_id=aid,
        message_id=_text(msg.get("id")) or None,
        text=text[:MAX_EVENT_TEXT],
        is_system=is_sys,
        is_private=priv,
        accepted=not ref,
        sent_at=sent,
        bitrix_type=etype,
        refusals=tuple(ref),
    )


class BitrixBotClient:
    """Serialized ``imbot.v2`` REST calls (rate-limited to Bitrix's 2 req/s across threads)."""

    def __init__(
        self,
        webhook_url: str,
        *,
        bot_id: int | None,
        bot_token: str,
        http_session: requests.Session | None = None,
        retry_delays: tuple[float, ...] = (2.0, 5.0),
        sleep=None,
    ) -> None:
        token = (bot_token or "").strip()
        if not token or len(token) > MAX_BOT_TOKEN_LENGTH:
            msg = (
                "BITRIX_BOT_TOKEN is required."
                if not token
                else f"BITRIX_BOT_TOKEN must be at most {MAX_BOT_TOKEN_LENGTH} characters."
            )
            raise ValueError(msg)
        kw = {
            "http_session": http_session,
            "timeout": REQUEST_TIMEOUT_SECONDS,
            "retry_delays": retry_delays,
        }
        if sleep is not None:
            kw["sleep"] = sleep
        self._client = BitrixClient(webhook_url, **kw)
        self._token, self.bot_id, self._lock = token, bot_id, threading.Lock()

    def _bot(self) -> dict[str, Any]:
        if self.bot_id is None:
            raise ValueError("BITRIX_BOT_ID is required; register the bot first.")
        return {"botId": self.bot_id, "botToken": self._token}

    def _call(
        self, method: str, payload: dict[str, Any] | None = None, *, with_bot: bool = True, **opts
    ) -> dict[str, Any]:
        body = {**(self._bot() if with_bot else {}), **(payload or {})}
        with self._lock:
            return self._client.call(method, body, **opts)

    def _res(self, method: str, payload: dict[str, Any] | None = None, **opts) -> dict[str, Any]:
        return _as_dict(self._call(method, payload, **opts).get("result"))

    def _req_id(self, res: dict[str, Any], key: str, what: str) -> int:
        if (val := _pos_int(_as_dict(res.get(key)).get("id"))) is None:
            raise BitrixApiError(f"Bitrix did not return a {what} id.")
        return val

    def _kb(self, kb: list[dict[str, Any]]) -> dict[str, Any]:
        bot = self._bot()["botId"]
        return {"BOT_ID": bot, "BUTTONS": [{**b, "BOT_ID": bot} for b in kb]}

    def _send(self, dialog_id: str, text: str, **extra: Any) -> int:
        # Retried only when Bitrix refused it, so a message is never posted twice.
        fields = {"message": text, "urlPreview": False, **{k: v for k, v in extra.items() if v}}
        res = self._res(
            "imbot.v2.Chat.Message.send",
            {"dialogId": dialog_id, "fields": fields},
            retry_refused_only=True,
        )
        return _pos_int(res.get("id")) or 0

    def register(
        self,
        *,
        code: str,
        name: str,
        work_position: str,
        hidden: bool = False,
        reactions_enabled: bool = False,
    ) -> int:
        fields: dict[str, Any] = {
            "code": code,
            "botToken": self._token,
            "type": "bot",
            "eventMode": "fetch",
            "properties": {"name": name, "workPosition": work_position},
        }
        if hidden:
            fields["isHidden"] = True
        if reactions_enabled:
            fields["isReactionsEnabled"] = True
        self.bot_id = self._req_id(
            self._res("imbot.v2.Bot.register", {"fields": fields}, with_bot=False), "bot", "bot"
        )
        return self.bot_id

    def bot_code(self) -> str | None:
        res = self._res("imbot.v2.Bot.get")
        bot = res.get("bot") if isinstance(res.get("bot"), dict) else res
        return _text(bot.get("code")) or None

    def update_bot(
        self, *, hidden: bool | None = None, reactions_enabled: bool | None = None
    ) -> None:
        pairs = (("isHidden", hidden), ("isReactionsEnabled", reactions_enabled))
        fields = {k: bool(v) for k, v in pairs if v is not None}
        if not fields:
            raise ValueError("At least one bot field must be specified.")
        self._call("imbot.v2.Bot.update", {"fields": fields})

    def unregister(self) -> None:
        self._call("imbot.v2.Bot.unregister")

    def set_avatar(self, image: bytes) -> None:
        if not image.startswith(AVATAR_SIGNATURES):
            raise ValueError("The avatar must be a PNG, JPEG or GIF image.")
        if len(image) > MAX_AVATAR_BYTES:
            raise ValueError("The avatar must be at most 5 MB.")
        b64 = base64.b64encode(image).decode("ascii")
        self._call("imbot.v2.Bot.update", {"fields": {"properties": {"avatar": b64}}})

    def commands(self) -> list[dict[str, Any]]:
        rows = self._res("imbot.v2.Command.list").get("commands")
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def register_command(self, command: str, *, title: str, params: str = "") -> int:
        fields: dict[str, Any] = {
            "command": command,
            "title": {"en": title},
            "common": False,
            "hidden": False,
            "extranetSupport": False,
        }
        if params:
            fields["params"] = {"en": params}
        return self._req_id(
            self._res("imbot.v2.Command.register", {"fields": fields}), "command", "command"
        )

    def unregister_command(self, command_id: int) -> None:
        self._call("imbot.v2.Command.unregister", {"commandId": int(command_id)})

    def raw_events(self, offset: int | None, *, limit: int = 50) -> dict[str, Any]:
        payload = {"limit": max(1, min(int(limit), 1000))}
        if offset is not None:
            payload["offset"] = int(offset)
        return self._res("imbot.v2.Event.get", payload)

    def events(self, offset: int | None, *, limit: int = 50) -> EventBatch:
        res = self.raw_events(offset, limit=limit)
        raw = res.get("events") if isinstance(res.get("events"), list) else []
        evs = [ev for r in raw if isinstance(r, dict) and (ev := parse_event(r)) is not None]
        return EventBatch(evs, _pos_int(res.get("nextOffset")), _flag(res.get("hasMore")))

    def send(self, dialog_id: str, text: str, *, reply_to: int | None = None) -> int:
        return self._send(dialog_id, text, replyId=reply_to)

    def send_card(
        self,
        dialog_id: str,
        text: str,
        *,
        attach: dict[str, Any] | None = None,
        keyboard: list[dict[str, Any]] | None = None,
    ) -> int:
        return self._send(
            dialog_id, text, attach=attach, keyboard=self._kb(keyboard) if keyboard else None
        )

    def update_message(
        self,
        message_id: int,
        *,
        text: str | None = None,
        attach: dict[str, Any] | str | None = None,
        keyboard: list[dict[str, Any]] | Literal["N"] | None = None,
        url_preview: bool | None = None,
    ) -> None:
        kb = keyboard if keyboard in (None, "N") else self._kb(keyboard)
        up = None if url_preview is None else bool(url_preview)
        fields = {
            k: v
            for k, v in (
                ("message", text),
                ("attach", attach),
                ("urlPreview", up),
                ("keyboard", kb),
            )
            if v is not None
        }
        if not fields:
            raise ValueError("At least one message field must be specified.")
        self._call("imbot.v2.Chat.Message.update", {"messageId": int(message_id), "fields": fields})

    def upload_file(self, dialog_id: str, name: str, content: bytes, *, message: str = "") -> int:
        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError("The file is larger than Bitrix accepts.")
        fields = {"name": name, "content": base64.b64encode(content).decode("ascii")}
        if message:
            fields["message"] = message
        res = self._res(
            "imbot.v2.File.upload",
            {"dialogId": dialog_id, "fields": fields},
            retry_refused_only=True,
        )
        return _pos_int(res.get("messageId")) or 0

    def notify_action(
        self, dialog_id: str, *, status_code: str = THINKING_STATUS, seconds: int = 30
    ) -> None:
        body = {
            "dialogId": dialog_id,
            "statusMessageCode": status_code,
            "duration": max(1, min(int(seconds), 600)),
        }
        self._call("imbot.v2.Chat.InputAction.notify", body, retry=False)

    def thinking(self, dialog_id: str, *, seconds: int = 30) -> None:
        self.notify_action(dialog_id, status_code=THINKING_STATUS, seconds=seconds)

    def leave(self, dialog_id: str) -> None:
        self._call("imbot.v2.Chat.leave", {"dialogId": dialog_id})
