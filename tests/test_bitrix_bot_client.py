"""Bitrix bot client: request shapes, event parsing, and no duplicate sends. No network."""

from __future__ import annotations

import json
from typing import ClassVar

import pytest
import requests

from integrations.bitrix.bot_client import BitrixBotClient, parse_event
from integrations.bitrix.client import BitrixApiError
from scripts import register_bitrix_bot

WEBHOOK = "https://tni.bitrix24.com/rest/7/bot-webhook-secret/"
TOKEN = "bot-token-secret"


class _Response:
    headers: ClassVar[dict] = {}

    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=None):
        return iter([json.dumps(self._payload).encode("utf-8")])

    def close(self):
        return None


class FakeBitrix:
    """Answers each method from a queue of responses or exceptions; records every call."""

    def __init__(self, answers=None):
        self.answers = {method: list(items) for method, items in (answers or {}).items()}
        self.calls: list[tuple[str, dict]] = []

    def post(self, url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[-1].removesuffix(".json")
        self.calls.append((method, json))
        queue = self.answers.get(method) or [{"result": True}]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return _Response(answer[1], status_code=answer[0])
        return _Response(answer)

    def methods(self):
        return [method for method, _ in self.calls]


def _client(fake, bot_id=42):
    return BitrixBotClient(
        WEBHOOK, bot_id=bot_id, bot_token=TOKEN, http_session=fake, sleep=lambda _: None
    )


def _message_event(
    event_id=1001,
    *,
    author=1295,
    text="Which policies expire this month?",
    message_type="P",
    user=None,
    chat=None,
):
    return {
        "eventId": event_id,
        "type": "ONIMBOTV2MESSAGEADD",
        "date": "2026-10-20T10:00:00+00:00",
        "data": {
            "bot": {"id": 42},
            "dialogId": str(author) if message_type == "P" else "chat5",
            "message": {
                "id": 789,
                "chatId": 5,
                "authorId": author,
                "text": text,
                "isSystem": False,
            },
            "chat": {
                "id": 5,
                "dialogId": "chat5",
                "messageType": message_type,
                "entityType": "",
                **(chat or {}),
            },
            # As the production portal sent it on 2026-10-20 (the docs say "employee").
            "user": {
                "id": author,
                "type": "user",
                "active": True,
                "extranet": False,
                "bot": False,
                "connector": False,
                "externalAuthId": "socservices",
                "intranetUser": True,
                "internalAccount": True,
                **(user or {}),
            },
        },
    }


# Event parsing ---------------------------------------------------------------


def test_private_message_from_employee_is_accepted_and_replies_to_the_person():
    event = parse_event(_message_event())
    assert event.kind == "message"
    assert event.is_private and event.accepted and not event.is_system
    assert event.dialog_id == "1295"
    assert event.author_id == "1295"
    assert event.message_id == "789"
    assert event.text == "Which policies expire this month?"


def test_documented_employee_type_is_also_staff():
    assert parse_event(_message_event(user={"type": "employee"})).accepted is True


def test_group_message_replies_to_the_group():
    event = parse_event(_message_event(message_type="C"))
    assert not event.is_private
    assert event.dialog_id == "chat5"


@pytest.mark.parametrize(
    ("user", "chat"),
    [
        ({"type": "extranet"}, None),
        ({"type": "email"}, None),
        ({"type": "collaber"}, None),
        ({"intranetUser": False}, None),
        ({"intranetUser": None}, None),
        ({"extranet": True}, None),
        ({"bot": True}, None),
        ({"connector": True}, None),
        ({"active": False}, None),
        (None, {"entityType": "LINES"}),
        (None, {"extranet": True}),
    ],
)
def test_anyone_but_an_active_employee_in_an_ordinary_chat_is_refused(user, chat):
    assert parse_event(_message_event(user=user, chat=chat)).accepted is False


def test_missing_user_is_refused():
    raw = _message_event()
    del raw["data"]["user"]
    assert parse_event(raw).accepted is False


def test_system_messages_are_marked():
    raw = _message_event(author=0)
    assert parse_event(raw).is_system is True
    raw = _message_event()
    raw["data"]["message"]["isSystem"] = True
    assert parse_event(raw).is_system is True


def test_join_event():
    event = parse_event(
        {
            "eventId": 7,
            "type": "ONIMBOTV2JOINCHAT",
            "data": {
                "dialogId": "chat9",
                "chat": {"id": 9, "messageType": "C"},
                "user": {"id": 3, "type": "employee"},
            },
        }
    )
    assert event.kind == "join"
    assert event.dialog_id == "chat9"
    assert event.author_id == "3"
    assert event.message_id is None


def _command_event(command="/summary", params="intakes week", **kwargs):
    raw = _message_event(text=f"{command} {params}".strip(), **kwargs)
    raw["type"] = "ONIMBOTV2COMMANDADD"
    raw["data"]["command"] = {"id": 24, "command": command, "params": params, "context": "textarea"}
    return raw


def test_registered_command_reads_as_the_command_typed():
    # Once registered, a typed command arrives only as this event (portal, 2026-10-26).
    event = parse_event(_command_event())
    assert event.kind == "message"
    assert event.is_private and event.accepted and not event.is_system
    assert event.dialog_id == "1295"
    assert event.author_id == "1295"
    assert event.message_id == "789"
    assert event.text == "/summary intakes week"
    assert event.bitrix_type == "ONIMBOTV2COMMANDADD"


def test_command_event_text_is_its_own_command_when_a_message_holds_two():
    raw = _command_event(command="help", params="")
    raw["data"]["message"]["text"] = "/new /help"
    assert parse_event(raw).text == "/help"


def test_command_event_in_a_group_replies_to_the_group():
    event = parse_event(_command_event(message_type="C"))
    assert event.kind == "message"
    assert event.dialog_id == "chat5"
    assert event.text == "/summary intakes week"


def test_command_event_without_its_command_falls_back_to_the_message_text():
    raw = _command_event()
    del raw["data"]["command"]
    assert parse_event(raw).text == "/summary intakes week"


def test_command_event_from_extranet_is_refused():
    event = parse_event(_command_event(user={"extranet": True}))
    assert event.kind == "message"
    assert event.accepted is False


def test_event_without_id_is_skipped():
    assert parse_event({"type": "ONIMBOTV2MESSAGEADD", "data": {}}) is None


# Requests ----------------------------------------------------------------------


def test_register_sends_fields_and_returns_the_bot_id():
    fake = FakeBitrix({"imbot.v2.Bot.register": [{"result": {"bot": {"id": 42}}}]})
    client = _client(fake, bot_id=None)
    assert (
        client.register(code="tni_assistant", name="TNI Assistant", work_position="Assistant") == 42
    )
    method, payload = fake.calls[0]
    assert method == "imbot.v2.Bot.register"
    assert "botId" not in payload
    assert payload["fields"] == {
        "code": "tni_assistant",
        "botToken": TOKEN,
        "type": "bot",
        "eventMode": "fetch",
        "properties": {"name": "TNI Assistant", "workPosition": "Assistant"},
    }
    assert client.bot_id == 42


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


def test_avatar_is_sent_as_base64_and_only_for_images():
    fake = FakeBitrix()
    _client(fake).set_avatar(PNG)
    method, payload = fake.calls[0]
    assert method == "imbot.v2.Bot.update"
    assert payload == {
        "botId": 42,
        "botToken": TOKEN,
        "fields": {"properties": {"avatar": "iVBORw0KGgoAAAAAAAAAAA=="}},
    }
    with pytest.raises(ValueError):
        _client(fake).set_avatar(b"%PDF-1.7")
    assert len(fake.calls) == 1


def test_script_avatar_reads_the_file_and_reports(monkeypatch, capsys, tmp_path):
    fake = FakeBitrix()
    monkeypatch.setattr(register_bitrix_bot, "build_client", lambda source, need_id: _client(fake))
    image = tmp_path / "logo.png"
    image.write_bytes(PNG)
    assert register_bitrix_bot.main(["--avatar", str(image)]) == register_bitrix_bot.EXIT_COMPLETED
    assert fake.methods() == ["imbot.v2.Bot.update"]
    assert "Profile picture updated." in capsys.readouterr().out
    missing = str(tmp_path / "missing.png")
    assert register_bitrix_bot.main(["--avatar", missing]) == register_bitrix_bot.EXIT_ENVIRONMENT
    (tmp_path / "notes.txt").write_text("not an image")
    notes = str(tmp_path / "notes.txt")
    assert register_bitrix_bot.main(["--avatar", notes]) == register_bitrix_bot.EXIT_ENVIRONMENT
    assert len(fake.calls) == 1


def test_commands_are_listed_registered_and_removed():
    fake = FakeBitrix(
        {
            "imbot.v2.Command.list": [
                {"result": {"commands": [{"id": 22, "command": "/confirm"}]}}
            ],
            "imbot.v2.Command.register": [{"result": {"command": {"id": 23, "command": "/help"}}}],
        }
    )
    client = _client(fake)
    assert client.commands() == [{"id": 22, "command": "/confirm"}]
    assert client.register_command("help", title="What I can do") == 23
    assert client.register_command("new", title="Fresh", params="question") == 23
    client.unregister_command(22)
    (_, listed), (_, plain), (_, with_params), (_, removed) = fake.calls
    assert listed == {"botId": 42, "botToken": TOKEN}
    assert plain["fields"] == {
        "command": "help",
        "title": {"en": "What I can do"},
        "common": False,
        "hidden": False,
        "extranetSupport": False,
    }
    assert with_params["fields"]["params"] == {"en": "question"}
    assert removed == {"botId": 42, "botToken": TOKEN, "commandId": 22}


def test_script_lists_commands_and_registers_only_the_missing_ones(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Command.list": [
                {"result": {"commands": [{"id": 22, "command": "/confirm", "hidden": True}]}},
                {"result": {"commands": [{"id": 24, "command": "/help", "hidden": False}]}},
            ],
            "imbot.v2.Command.register": [{"result": {"command": {"id": 25}}}],
        }
    )
    monkeypatch.setattr(register_bitrix_bot, "build_client", lambda source, need_id: _client(fake))
    assert register_bitrix_bot.main(["--commands"]) == register_bitrix_bot.EXIT_COMPLETED
    out = capsys.readouterr().out
    assert "Registered: /confirm (id 22, hidden)" in out
    assert "--register-commands would list /summary" in out
    assert fake.methods() == ["imbot.v2.Command.list"]

    assert register_bitrix_bot.main(["--register-commands"]) == 0
    registered = [p["fields"]["command"] for m, p in fake.calls if m.endswith("register")]
    assert registered == ["summary", "new"]


def test_events_passes_offset_and_parses_the_batch():
    fake = FakeBitrix(
        {
            "imbot.v2.Event.get": [
                {"result": {"events": [_message_event()], "nextOffset": 1002, "hasMore": True}}
            ]
        }
    )
    batch = _client(fake).events(1001, limit=50)
    _, payload = fake.calls[0]
    assert payload == {"botId": 42, "botToken": TOKEN, "limit": 50, "offset": 1001}
    assert [event.event_id for event in batch.events] == ["1001"]
    assert batch.next_offset == 1002
    assert batch.has_more is True


def test_first_poll_has_no_offset_and_empty_queue_keeps_none():
    fake = FakeBitrix(
        {"imbot.v2.Event.get": [{"result": {"events": [], "nextOffset": 0, "hasMore": False}}]}
    )
    batch = _client(fake).events(None)
    assert "offset" not in fake.calls[0][1]
    assert batch.events == []
    assert batch.next_offset is None


def test_send_turns_off_link_previews():
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [{"result": {"id": 555}}]})
    assert _client(fake).send("1295", "Hello") == 555
    _, payload = fake.calls[0]
    assert payload == {
        "botId": 42,
        "botToken": TOKEN,
        "dialogId": "1295",
        "fields": {"message": "Hello", "urlPreview": False},
    }


def test_send_is_not_repeated_after_a_timeout():
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [requests.Timeout(), {"result": {"id": 1}}]})
    with pytest.raises(BitrixApiError):
        _client(fake).send("1295", "Hello")
    assert fake.methods() == ["imbot.v2.Chat.Message.send"]


def test_send_is_not_repeated_after_a_gateway_error():
    fake = FakeBitrix(
        {"imbot.v2.Chat.Message.send": [(502, {"error": "BAD_GATEWAY"}), {"result": {"id": 1}}]}
    )
    with pytest.raises(BitrixApiError):
        _client(fake).send("1295", "Hello")
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "refusal",
    [(429, {"error": "OPERATION_TIME_LIMIT"}), (503, {"error": "QUERY_LIMIT_EXCEEDED"})],
)
def test_send_is_retried_when_bitrix_refused_it(refusal):
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [refusal, {"result": {"id": 9}}]})
    assert _client(fake).send("1295", "Hello") == 9
    assert len(fake.calls) == 2


def test_reads_are_retried_after_a_timeout():
    fake = FakeBitrix(
        {
            "imbot.v2.Event.get": [
                requests.Timeout(),
                {"result": {"events": [], "nextOffset": 0, "hasMore": False}},
            ]
        }
    )
    assert _client(fake).events(None).events == []
    assert len(fake.calls) == 2


def test_thinking_and_leave():
    fake = FakeBitrix()
    client = _client(fake)
    client.thinking("1295", seconds=999)
    client.leave("chat5")
    assert fake.calls[0] == (
        "imbot.v2.Chat.InputAction.notify",
        {
            "botId": 42,
            "botToken": TOKEN,
            "dialogId": "1295",
            "statusMessageCode": "IMBOT_AGENT_ACTION_THINKING",
            "duration": 600,
        },
    )
    assert fake.calls[1] == (
        "imbot.v2.Chat.leave",
        {"botId": 42, "botToken": TOKEN, "dialogId": "chat5"},
    )


@pytest.mark.parametrize(
    "failure",
    [
        requests.Timeout(),
        (502, {"error": "BAD_GATEWAY"}),
        (429, {"error": "OPERATION_TIME_LIMIT"}),
    ],
)
def test_thinking_is_never_retried(failure):
    fake = FakeBitrix({"imbot.v2.Chat.InputAction.notify": [failure, {"result": True}]})
    with pytest.raises(BitrixApiError):
        _client(fake).thinking("1295")
    assert fake.methods() == ["imbot.v2.Chat.InputAction.notify"]


def test_token_rules_and_bot_id_requirement():
    with pytest.raises(ValueError):
        BitrixBotClient(WEBHOOK, bot_id=1, bot_token="")
    with pytest.raises(ValueError):
        BitrixBotClient(WEBHOOK, bot_id=1, bot_token="x" * 41)
    with pytest.raises(ValueError):
        _client(FakeBitrix(), bot_id=None).events(None)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ((403, {"error": "ACCESS_DENIED"}), "ACCESS_DENIED"),
        ({"error": "CHAT_NOT_FOUND", "error_description": "x"}, "CHAT_NOT_FOUND"),
    ],
)
def test_a_refused_send_carries_bitrix_error_code(answer, code):
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [answer]})
    with pytest.raises(BitrixApiError) as raised:
        _client(fake).send("chat5", "Hello")
    assert raised.value.code == code


@pytest.mark.parametrize("failure", [requests.Timeout(), (502, {"error": "BAD_GATEWAY"})])
def test_a_send_that_may_work_later_has_no_code(failure):
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [failure]})
    with pytest.raises(BitrixApiError) as raised:
        _client(fake).send("chat5", "Hello")
    assert raised.value.code is None


def test_errors_never_carry_the_webhook_or_token():
    fake = FakeBitrix(
        {
            "imbot.v2.Chat.Message.send": [
                {"error": "BOT_OWNERSHIP_ERROR", "error_description": "no"}
            ]
        }
    )
    with pytest.raises(BitrixApiError) as raised:
        _client(fake).send("1295", "Hello")
    assert TOKEN not in str(raised.value)
    assert "bot-webhook-secret" not in str(raised.value)


def test_refusal_reasons_name_each_failed_check():
    from integrations.bitrix.bot_client import refusal_reasons

    assert refusal_reasons({}, {}) == ["no user"]
    staff = {"type": "user", "active": True, "intranetUser": True}
    assert refusal_reasons(staff, {"entityType": ""}) == []
    assert refusal_reasons({"type": "extranet", "bot": True}, {"entityType": "LINES"}) == [
        "user type is not a staff type",
        "user is not an intranet user",
        "user is bot",
        "Open Channels chat",
    ]


# Registration script --------------------------------------------------------


def test_script_inspect_shows_labels_without_text_names_or_acknowledging(monkeypatch, capsys):
    event = _message_event(user={"name": "Pat Example", "email": "pat@example.com"})
    fake = FakeBitrix(
        {
            "imbot.v2.Event.get": [
                {"result": {"events": [event], "nextOffset": 1002, "hasMore": False}}
            ]
        }
    )
    monkeypatch.setattr(register_bitrix_bot, "build_client", lambda source, need_id: _client(fake))
    assert register_bitrix_bot.main(["--inspect"]) == register_bitrix_bot.EXIT_COMPLETED
    output = capsys.readouterr().out
    assert "accepted=True" in output
    assert '"messageType": "P"' in output
    assert '"type": "user"' in output
    assert '"intranetUser": true' in output
    for secret in ("Which policies", "Pat Example", "pat@example.com", "1295", TOKEN):
        assert secret not in output
    assert len(fake.calls) == 1
    assert "offset" not in fake.calls[0][1]


def test_script_dry_run_and_missing_environment(monkeypatch, capsys):
    monkeypatch.delenv("BITRIX_BOT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("BITRIX_BOT_TOKEN", raising=False)
    assert register_bitrix_bot.main([]) == register_bitrix_bot.EXIT_ENVIRONMENT
    monkeypatch.setenv("BITRIX_BOT_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("BITRIX_BOT_TOKEN", TOKEN)
    assert register_bitrix_bot.main([]) == register_bitrix_bot.EXIT_COMPLETED
    assert "Dry run" in capsys.readouterr().out


def test_script_smoke_answers_one_private_message_and_acknowledges(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Event.get": [
                {
                    "result": {
                        "events": [_message_event(1001, message_type="C"), _message_event(1002)],
                        "nextOffset": 1003,
                        "hasMore": False,
                    }
                },
                {"result": {"events": [], "nextOffset": 0, "hasMore": False}},
            ]
        }
    )
    monkeypatch.setattr(
        register_bitrix_bot,
        "build_client",
        lambda source, need_id: _client(fake),
    )
    assert register_bitrix_bot.main(["--smoke"]) == register_bitrix_bot.EXIT_COMPLETED
    sends = [payload for method, payload in fake.calls if method == "imbot.v2.Chat.Message.send"]
    assert [payload["dialogId"] for payload in sends] == ["1295"]
    assert fake.calls[-1][1]["offset"] == 1003
    output = capsys.readouterr().out
    assert "1295" not in output
    assert "Which policies" not in output


def test_a_group_reply_quotes_the_question():
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [{"result": {"id": 9}}]})
    _client(fake).send("chat9", "Hi", reply_to=77)
    assert fake.calls[0][1]["fields"] == {"message": "Hi", "urlPreview": False, "replyId": 77}


def test_cards_carry_the_attachment_and_buttons():
    fake = FakeBitrix({"imbot.v2.Chat.Message.send": [{"result": {"id": 10}}]})
    attach = {"COLOR_TOKEN": "primary", "BLOCKS": [{"GRID": [{"NAME": "a", "VALUE": "b"}]}]}
    button = {"TEXT": "Generate COI", "ACTION": "SEND", "ACTION_VALUE": "Generate COI #1234"}
    assert _client(fake).send_card("1295", "Card", attach=attach, keyboard=[button]) == 10
    fields = fake.calls[0][1]["fields"]
    assert fields["attach"] == attach
    assert fields["keyboard"] == {"BOT_ID": 42, "BUTTONS": [{**button, "BOT_ID": 42}]}


def test_files_are_uploaded_as_base64_once():
    fake = FakeBitrix({"imbot.v2.File.upload": [{"result": {"messageId": 31}}]})
    assert _client(fake).upload_file("chat9", "coi.pdf", b"%PDF-1.7", message="Here") == 31
    method, payload = fake.calls[0]
    assert method.endswith("imbot.v2.File.upload")
    assert payload["fields"] == {"name": "coi.pdf", "content": "JVBERi0xLjc=", "message": "Here"}
    timeout = FakeBitrix({"imbot.v2.File.upload": [requests.Timeout(), {"result": {}}]})
    with pytest.raises(BitrixApiError):
        _client(timeout).upload_file("chat9", "coi.pdf", b"x")
    assert len(timeout.calls) == 1


# Dev bot client extensions and registration flags ----------------------------


def test_register_optional_hidden_and_reactions_flags():
    fake = FakeBitrix({"imbot.v2.Bot.register": [{"result": {"bot": {"id": 99}}}]})
    client = _client(fake, bot_id=None)
    assert (
        client.register(
            code="tni_assistant_dev",
            name="TNI Assistant (dev)",
            work_position="Assistant",
            hidden=True,
            reactions_enabled=True,
        )
        == 99
    )
    method, payload = fake.calls[0]
    assert method == "imbot.v2.Bot.register"
    assert payload["fields"] == {
        "code": "tni_assistant_dev",
        "botToken": TOKEN,
        "type": "bot",
        "eventMode": "fetch",
        "properties": {"name": "TNI Assistant (dev)", "workPosition": "Assistant"},
        "isHidden": True,
        "isReactionsEnabled": True,
    }


def test_bot_code_update_bot_and_unregister_payloads():
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [
                {"result": {"bot": {"id": 42, "code": "tni_assistant_dev"}}},
                {"result": {"code": "alt_dev"}},
                {"result": True},
            ]
        }
    )
    client = _client(fake)
    assert client.bot_code() == "tni_assistant_dev"
    assert client.bot_code() == "alt_dev"
    assert client.bot_code() is None
    client.update_bot(hidden=True, reactions_enabled=True)
    client.unregister()

    assert fake.calls[0] == ("imbot.v2.Bot.get", {"botId": 42, "botToken": TOKEN})
    assert fake.calls[3] == (
        "imbot.v2.Bot.update",
        {
            "botId": 42,
            "botToken": TOKEN,
            "fields": {"isHidden": True, "isReactionsEnabled": True},
        },
    )
    assert fake.calls[4] == ("imbot.v2.Bot.unregister", {"botId": 42, "botToken": TOKEN})

    with pytest.raises(ValueError):
        client.update_bot()


def test_notify_action_and_update_message_payloads():
    fake = FakeBitrix()
    client = _client(fake)
    client.notify_action("1295", status_code="IMBOT_AGENT_ACTION_SEARCHING", seconds=0)
    client.update_message(77, text="Updated", url_preview=False)
    client.update_message(78, keyboard="N")
    button = {"TEXT": "Ok", "ACTION": "SEND", "ACTION_VALUE": "ok"}
    client.update_message(79, keyboard=[button])

    assert fake.calls[0] == (
        "imbot.v2.Chat.InputAction.notify",
        {
            "botId": 42,
            "botToken": TOKEN,
            "dialogId": "1295",
            "statusMessageCode": "IMBOT_AGENT_ACTION_SEARCHING",
            "duration": 1,
        },
    )
    assert fake.calls[1] == (
        "imbot.v2.Chat.Message.update",
        {
            "botId": 42,
            "botToken": TOKEN,
            "messageId": 77,
            "fields": {"message": "Updated", "urlPreview": False},
        },
    )
    assert fake.calls[2] == (
        "imbot.v2.Chat.Message.update",
        {
            "botId": 42,
            "botToken": TOKEN,
            "messageId": 78,
            "fields": {"keyboard": "N"},
        },
    )
    assert fake.calls[3] == (
        "imbot.v2.Chat.Message.update",
        {
            "botId": 42,
            "botToken": TOKEN,
            "messageId": 79,
            "fields": {"keyboard": {"BOT_ID": 42, "BUTTONS": [{**button, "BOT_ID": 42}]}},
        },
    )
    with pytest.raises(ValueError):
        client.update_message(80)


def test_script_defaults_unchanged_for_production(monkeypatch, capsys):
    parsed = register_bitrix_bot.build_parser().parse_args([])
    assert parsed.code is None
    assert parsed.name == "TNI Assistant"
    assert parsed.hidden is False
    assert parsed.reactions is False
    assert parsed.unregister is False

    fake = FakeBitrix({"imbot.v2.Bot.register": [{"result": {"bot": {"id": 42}}}]})
    monkeypatch.setattr(
        register_bitrix_bot, "build_client", lambda source, need_id: _client(fake, bot_id=None)
    )
    assert register_bitrix_bot.main(["--apply"]) == register_bitrix_bot.EXIT_COMPLETED
    method, payload = fake.calls[0]
    assert method == "imbot.v2.Bot.register"
    assert payload["fields"] == {
        "code": "tni_assistant",
        "botToken": TOKEN,
        "type": "bot",
        "eventMode": "fetch",
        "properties": {"name": "TNI Assistant", "workPosition": "Assistant"},
    }
    output = capsys.readouterr().out
    assert "42" in output
    assert TOKEN not in output
    assert "bot-webhook-secret" not in output


def test_script_register_dev_bot_flags_and_dry_run(monkeypatch, capsys):
    fake = FakeBitrix({"imbot.v2.Bot.register": [{"result": {"bot": {"id": 77}}}]})
    monkeypatch.setattr(
        register_bitrix_bot, "build_client", lambda source, need_id: _client(fake, bot_id=None)
    )
    argv = [
        "--code",
        "tni_assistant_dev",
        "--name",
        "TNI Assistant (dev)",
        "--hidden",
        "--reactions",
    ]
    assert register_bitrix_bot.main(argv) == register_bitrix_bot.EXIT_COMPLETED
    dry_out = capsys.readouterr().out
    assert "tni_assistant_dev" in dry_out
    assert "TNI Assistant (dev)" in dry_out
    assert "hidden" in dry_out
    assert "reactions enabled" in dry_out
    assert fake.calls == []

    assert register_bitrix_bot.main([*argv, "--apply"]) == register_bitrix_bot.EXIT_COMPLETED
    method, payload = fake.calls[0]
    assert method == "imbot.v2.Bot.register"
    assert payload["fields"]["code"] == "tni_assistant_dev"
    assert payload["fields"]["properties"]["name"] == "TNI Assistant (dev)"
    assert payload["fields"]["isHidden"] is True
    assert payload["fields"]["isReactionsEnabled"] is True
    out = capsys.readouterr().out
    assert TOKEN not in out
    assert "bot-webhook-secret" not in out


@pytest.mark.parametrize(
    "argv",
    [
        ["--unregister"],
        ["--unregister", "--code", "", "--bot-id", "77"],
        ["--unregister", "--code", "   ", "--bot-id", "77"],
        ["--unregister", "--code", "tni_assistant", "--bot-id", "77"],
        ["--unregister", "--code", "TNI_ASSISTANT", "--bot-id", "77"],
        ["--unregister", "--code", "tni_assistant_dev"],
        ["--unregister", "--code", "tni_assistant_dev", "--bot-id", "0"],
    ],
)
def test_script_unregister_refuses_missing_or_production_code_or_missing_bot_id(
    argv, monkeypatch, capsys
):
    called = False

    def fail_build(source, need_id):
        nonlocal called
        called = True
        return _client(FakeBitrix())

    monkeypatch.setattr(register_bitrix_bot, "build_client", fail_build)
    assert register_bitrix_bot.main(argv) == register_bitrix_bot.EXIT_ENVIRONMENT
    assert called is False
    err = capsys.readouterr().err
    assert "Refusing to unregister" in err


def test_script_unregister_refuses_mismatched_bot_id(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [{"result": {"bot": {"id": 42, "code": "tni_assistant_dev"}}}],
            "imbot.v2.Bot.unregister": [{"result": True}],
        }
    )
    monkeypatch.setattr(
        register_bitrix_bot, "build_client", lambda source, need_id: _client(fake, bot_id=42)
    )
    assert (
        register_bitrix_bot.main(
            [
                "--unregister",
                "--code",
                "tni_assistant_dev",
                "--bot-id",
                "77",
                "--i-am-not-production",
            ]
        )
        == register_bitrix_bot.EXIT_ENVIRONMENT
    )
    assert fake.calls == []
    err = capsys.readouterr().err
    assert "Refusing to unregister" in err
    assert "does not match BITRIX_BOT_ID" in err
    assert TOKEN not in err
    assert "bot-webhook-secret" not in err


def test_script_unregister_refuses_if_api_reports_production_or_mismatch(monkeypatch, capsys):
    for remote_code in ("tni_assistant", "some_other_dev"):
        fake = FakeBitrix(
            {"imbot.v2.Bot.get": [{"result": {"bot": {"id": 42, "code": remote_code}}}]}
        )
        monkeypatch.setattr(
            register_bitrix_bot, "build_client", lambda source, need_id, f=fake: _client(f)
        )
        assert (
            register_bitrix_bot.main(
                [
                    "--unregister",
                    "--code",
                    "tni_assistant_dev",
                    "--bot-id",
                    "42",
                    "--i-am-not-production",
                ]
            )
            == register_bitrix_bot.EXIT_ENVIRONMENT
        )
        assert fake.methods() == ["imbot.v2.Bot.get"]
        err = capsys.readouterr().err
        assert "Refusing to unregister" in err
        assert TOKEN not in err
        assert "bot-webhook-secret" not in err


def test_script_unregister_dev_bot_succeeds_and_never_prints_secrets(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [{"result": {"bot": {"id": 77, "code": "tni_assistant_dev"}}}],
            "imbot.v2.Bot.unregister": [{"result": True}],
        }
    )
    monkeypatch.setattr(
        register_bitrix_bot, "build_client", lambda source, need_id: _client(fake, bot_id=77)
    )
    assert (
        register_bitrix_bot.main(["--unregister", "--code", "tni_assistant_dev", "--bot-id", "77"])
        == register_bitrix_bot.EXIT_COMPLETED
    )
    assert fake.methods() == ["imbot.v2.Bot.get", "imbot.v2.Bot.unregister"]
    assert fake.calls[1][1] == {"botId": 77, "botToken": TOKEN}
    captured = capsys.readouterr()
    assert "unregistered" in captured.out
    for secret in (TOKEN, WEBHOOK, "bot-webhook-secret"):
        assert secret not in captured.out
        assert secret not in captured.err


@pytest.mark.parametrize(
    "bot_get_response",
    [
        {"error": "ERROR_METHOD_NOT_FOUND", "error_description": "no"},
        {"result": True},
    ],
)
def test_script_unregister_when_bot_get_cannot_confirm_requires_confirmation_flag(
    bot_get_response, monkeypatch, capsys
):
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [bot_get_response],
            "imbot.v2.Bot.unregister": [{"result": True}],
        }
    )
    monkeypatch.setattr(
        register_bitrix_bot, "build_client", lambda source, need_id: _client(fake, bot_id=77)
    )
    assert (
        register_bitrix_bot.main(["--unregister", "--code", "tni_assistant_dev", "--bot-id", "77"])
        == register_bitrix_bot.EXIT_ENVIRONMENT
    )
    assert fake.methods() == ["imbot.v2.Bot.get"]
    err = capsys.readouterr().err
    assert "Refusing to unregister" in err
    assert "--i-am-not-production" in err
    assert TOKEN not in err
    assert "bot-webhook-secret" not in err

    assert (
        register_bitrix_bot.main(
            [
                "--unregister",
                "--code",
                "tni_assistant_dev",
                "--bot-id",
                "77",
                "--i-am-not-production",
            ]
        )
        == register_bitrix_bot.EXIT_COMPLETED
    )
    assert fake.methods() == ["imbot.v2.Bot.get", "imbot.v2.Bot.get", "imbot.v2.Bot.unregister"]
    captured = capsys.readouterr()
    assert TOKEN not in captured.out
    assert "bot-webhook-secret" not in captured.out
