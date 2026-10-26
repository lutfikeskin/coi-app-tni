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

MAX_BOT_TOKEN_LENGTH = 40
MAX_EVENT_TEXT = 20_000
REQUEST_TIMEOUT_SECONDS = 15
THINKING_STATUS = "IMBOT_AGENT_ACTION_THINKING"

EventKind = Literal["message", "join", "other"]
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
# Bitrix states only a 5000x5000 pixel limit for the avatar; a profile picture
# never needs more than this.
MAX_AVATAR_BYTES = 5 * 1024 * 1024
# Leading bytes of the image types Bitrix shows as an avatar.
AVATAR_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")


@dataclass(frozen=True)
class BotEvent:
    """One bot event, reduced to what the application uses."""

    event_id: str
    kind: EventKind
    # Where a reply goes: the person's user id in a one-on-one chat, "chat<id>" in a group.
    dialog_id: str
    # The message author, for "join" the person who added the bot.
    author_id: str
    message_id: str | None
    text: str
    is_system: bool
    is_private: bool
    # From an active employee, not a bot, extranet, email or Open Channels user.
    accepted: bool
    # When Bitrix says it happened, as naive UTC; None if Bitrix sent no readable date.
    sent_at: datetime | None = None
    # The Bitrix event type and why the sender was refused, for logging skipped events.
    bitrix_type: str = ""
    refusals: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventBatch:
    events: list[BotEvent]
    # None when Bitrix answered 0, which it does for an empty queue.
    next_offset: int | None
    has_more: bool


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _flag(value: Any) -> bool:
    """Bitrix booleans arrive as JSON booleans in fetch mode, "Y"/"N" elsewhere."""

    if isinstance(value, str):
        return value.strip().upper() in {"Y", "TRUE", "1"}
    return bool(value)


def _utc(value: Any) -> datetime | None:
    """An ISO 8601 time with an offset, as naive UTC (the application's clock)."""

    try:
        parsed = datetime.fromisoformat(_text(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


# The docs list "employee"; the production portal sends "user" for staff (2026-10-20).
STAFF_USER_TYPES = frozenset({"employee", "user"})


def refusal_reasons(user: dict[str, Any], chat: dict[str, Any]) -> list[str]:
    """Why a sender is not accepted; empty for an active employee in an ordinary chat.

    Staff are recognized by ``intranetUser`` (not in the docs, but sent by the
    production portal), so if Bitrix stops sending it everyone is refused.
    """

    if not user:
        return ["no user"]
    reasons = []
    if _text(user.get("type")).lower() not in STAFF_USER_TYPES:
        reasons.append("user type is not a staff type")
    if not _flag(user.get("intranetUser")):
        reasons.append("user is not an intranet user")
    reasons.extend(
        f"user is {key}" for key in ("extranet", "bot", "connector") if _flag(user.get(key))
    )
    if "active" in user and not _flag(user.get("active")):
        reasons.append("user is inactive")
    if _text(chat.get("entityType")).upper() == "LINES":
        reasons.append("Open Channels chat")
    if _flag(chat.get("extranet")):
        reasons.append("extranet chat")
    return reasons


def parse_event(raw: dict[str, Any]) -> BotEvent | None:
    """Parse one ``Event.get`` item; None when it has no usable id."""

    event_id = _text(raw.get("eventId"))
    if not event_id:
        return None
    event_type = _text(raw.get("type")).upper()
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    chat = data.get("chat") if isinstance(data.get("chat"), dict) else {}
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    is_private = (
        _text(chat.get("messageType")).upper() == "P" or _text(chat.get("type")) == "private"
    )
    text = _text(message.get("text"))
    if event_type == "ONIMBOTV2MESSAGEADD":
        kind: EventKind = "message"
        author_id = _text(message.get("authorId")) or _text(user.get("id"))
    elif event_type == "ONIMBOTV2COMMANDADD":
        # A command registered for the "/" list arrives only as this event, not as a
        # message (seen on the portal 2026-10-26). It reads as the command typed; one
        # message with two commands is two events, each its own command.
        kind = "message"
        author_id = _text(message.get("authorId")) or _text(user.get("id"))
        command = data.get("command") if isinstance(data.get("command"), dict) else {}
        name = _text(command.get("command"))
        if name:
            name = "/" + name.lstrip("/")
            text = f"{name} {_text(command.get('params'))}".strip()
    elif event_type == "ONIMBOTV2JOINCHAT":
        kind = "join"
        author_id = _text(user.get("id"))
    else:
        kind = "other"
        author_id = _text(user.get("id"))
    if is_private:
        # A one-on-one reply goes to the person, whatever the event calls the dialog.
        dialog_id = author_id
    else:
        dialog_id = _text(data.get("dialogId")) or _text(chat.get("dialogId"))
        if not dialog_id and _text(chat.get("id")):
            dialog_id = f"chat{_text(chat.get('id'))}"
    refusals = refusal_reasons(user, chat)
    return BotEvent(
        event_id=event_id,
        kind=kind,
        dialog_id=dialog_id,
        author_id=author_id,
        message_id=_text(message.get("id")) or None,
        text=text[:MAX_EVENT_TEXT],
        is_system=_flag(message.get("isSystem")) or author_id in {"", "0"},
        is_private=is_private,
        accepted=not refusals,
        sent_at=_utc(message.get("date")) or _utc(raw.get("date")),
        bitrix_type=event_type,
        refusals=tuple(refusals),
    )


class BitrixBotClient:
    """The bot's REST calls over its own inbound webhook.

    Calls are serialized: the underlying client spaces requests to stay under
    Bitrix's two requests a second, and the bot process calls from threads.
    """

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
        if not token:
            raise ValueError("BITRIX_BOT_TOKEN is required.")
        if len(token) > MAX_BOT_TOKEN_LENGTH:
            raise ValueError(f"BITRIX_BOT_TOKEN must be at most {MAX_BOT_TOKEN_LENGTH} characters.")
        options: dict[str, Any] = {
            "http_session": http_session,
            "timeout": REQUEST_TIMEOUT_SECONDS,
            "retry_delays": retry_delays,
        }
        if sleep is not None:
            options["sleep"] = sleep
        self._client = BitrixClient(webhook_url, **options)
        self._token = token
        self.bot_id = bot_id
        self._lock = threading.Lock()

    def _bot(self) -> dict[str, Any]:
        if self.bot_id is None:
            raise ValueError("BITRIX_BOT_ID is required; register the bot first.")
        return {"botId": self.bot_id, "botToken": self._token}

    def _call(self, method: str, payload: dict[str, Any], **options) -> dict[str, Any]:
        with self._lock:
            return self._client.call(method, payload, **options)

    def register(self, *, code: str, name: str, work_position: str) -> int:
        """Register the bot, or return the existing one registered with this code and token."""

        data = self._call(
            "imbot.v2.Bot.register",
            {
                "fields": {
                    "code": code,
                    "botToken": self._token,
                    "type": "bot",
                    "eventMode": "fetch",
                    "properties": {"name": name, "workPosition": work_position},
                }
            },
        )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        bot = result.get("bot") if isinstance(result.get("bot"), dict) else {}
        bot_id = _int_or_none(bot.get("id"))
        if bot_id is None:
            raise BitrixApiError("Bitrix did not return a bot id.")
        self.bot_id = bot_id
        return bot_id

    def set_avatar(self, image: bytes) -> None:
        """Replace the bot's profile picture with a PNG, JPEG or GIF image."""

        if not image.startswith(AVATAR_SIGNATURES):
            raise ValueError("The avatar must be a PNG, JPEG or GIF image.")
        if len(image) > MAX_AVATAR_BYTES:
            raise ValueError("The avatar must be at most 5 MB.")
        avatar = base64.b64encode(image).decode("ascii")
        self._call(
            "imbot.v2.Bot.update",
            {**self._bot(), "fields": {"properties": {"avatar": avatar}}},
        )

    def commands(self) -> list[dict[str, Any]]:
        """The bot's registered chat commands, as Bitrix lists them (``id``, ``command``...)."""

        data = self._call("imbot.v2.Command.list", self._bot())
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        rows = result.get("commands")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def register_command(self, command: str, *, title: str, params: str = "") -> int:
        """List ``/command`` when someone types "/" in a chat with the bot; returns its id.

        Only in the bot's own chats (not common), for staff (not extranet). A typed
        registered command reaches the bot as ``ONIMBOTV2COMMANDADD``, not as a message;
        ``parse_event`` reads it as the command typed.
        """

        fields: dict[str, Any] = {
            "command": command,
            "title": {"en": title},
            "common": False,
            "hidden": False,
            "extranetSupport": False,
        }
        if params:
            fields["params"] = {"en": params}
        data = self._call("imbot.v2.Command.register", {**self._bot(), "fields": fields})
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        registered = result.get("command") if isinstance(result.get("command"), dict) else {}
        command_id = _int_or_none(registered.get("id"))
        if command_id is None:
            raise BitrixApiError("Bitrix did not return a command id.")
        return command_id

    def unregister_command(self, command_id: int) -> None:
        self._call("imbot.v2.Command.unregister", {**self._bot(), "commandId": int(command_id)})

    def raw_events(self, offset: int | None, *, limit: int = 50) -> dict[str, Any]:
        """The ``Event.get`` result as Bitrix sent it. Passing ``offset`` acknowledges below it."""

        payload = {**self._bot(), "limit": max(1, min(int(limit), 1000))}
        if offset is not None:
            payload["offset"] = int(offset)
        data = self._call("imbot.v2.Event.get", payload)
        return data.get("result") if isinstance(data.get("result"), dict) else {}

    def events(self, offset: int | None, *, limit: int = 50) -> EventBatch:
        """Fetch events. Passing ``offset`` acknowledges every event below it."""

        result = self.raw_events(offset, limit=limit)
        raw_events = result.get("events") if isinstance(result.get("events"), list) else []
        events = [
            event
            for event in (parse_event(item) for item in raw_events if isinstance(item, dict))
            if event is not None
        ]
        return EventBatch(
            events=events,
            next_offset=_int_or_none(result.get("nextOffset")),
            has_more=_flag(result.get("hasMore")),
        )

    def send(self, dialog_id: str, text: str, *, reply_to: int | None = None) -> int:
        """Post a message, as a reply to message ``reply_to`` when given.

        Retried only when Bitrix refused it, so it is never posted twice.
        """

        fields: dict[str, Any] = {"message": text, "urlPreview": False}
        if reply_to:
            fields["replyId"] = reply_to
        data = self._call(
            "imbot.v2.Chat.Message.send",
            {**self._bot(), "dialogId": dialog_id, "fields": fields},
            retry_refused_only=True,
        )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        return _int_or_none(result.get("id")) or 0

    def send_card(
        self,
        dialog_id: str,
        text: str,
        *,
        attach: dict[str, Any] | None = None,
        keyboard: list[dict[str, Any]] | None = None,
    ) -> int:
        """Post a message with a card and buttons. Callers build both from server data."""

        fields: dict[str, Any] = {"message": text, "urlPreview": False}
        if attach:
            fields["attach"] = attach
        if keyboard:
            # The buttons carry the bot id, as in the payload tested on the portal.
            bot = self._bot()["botId"]
            fields["keyboard"] = {
                "BOT_ID": bot,
                "BUTTONS": [{**button, "BOT_ID": bot} for button in keyboard],
            }
        data = self._call(
            "imbot.v2.Chat.Message.send",
            {**self._bot(), "dialogId": dialog_id, "fields": fields},
            retry_refused_only=True,
        )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        return _int_or_none(result.get("id")) or 0

    def upload_file(self, dialog_id: str, name: str, content: bytes, *, message: str = "") -> int:
        """Upload a file into the chat with an optional message; returns the message id."""

        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError("The file is larger than Bitrix accepts.")
        fields: dict[str, Any] = {
            "name": name,
            "content": base64.b64encode(content).decode("ascii"),
        }
        if message:
            fields["message"] = message
        data = self._call(
            "imbot.v2.File.upload",
            {**self._bot(), "dialogId": dialog_id, "fields": fields},
            retry_refused_only=True,
        )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        return _int_or_none(result.get("messageId")) or 0

    def thinking(self, dialog_id: str, *, seconds: int = 30) -> None:
        """Show the bot as thinking in ``dialog_id`` for up to ``seconds``."""

        self._call(
            "imbot.v2.Chat.InputAction.notify",
            {
                **self._bot(),
                "dialogId": dialog_id,
                "statusMessageCode": THINKING_STATUS,
                "duration": max(1, min(int(seconds), 600)),
            },
        )

    def leave(self, dialog_id: str) -> None:
        """Leave a group chat."""

        self._call("imbot.v2.Chat.leave", {**self._bot(), "dialogId": dialog_id})
