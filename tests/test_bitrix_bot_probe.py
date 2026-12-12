"""Tests for scripts/probe_bitrix_bot_v2.py with fakes (no network)."""

from __future__ import annotations

import pytest

from integrations.bitrix.bot_client import INPUT_ACTION_STATUS_CODES, BitrixBotClient
from scripts import probe_bitrix_bot_v2
from tests.test_bitrix_bot_client import TOKEN, WEBHOOK, FakeBitrix


def _client(fake: FakeBitrix, bot_id: int = 77) -> BitrixBotClient:
    return BitrixBotClient(
        WEBHOOK, bot_id=bot_id, bot_token=TOKEN, http_session=fake, sleep=lambda _: None
    )


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# Safety guard ----------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["--dialog-id", "1295"],
        ["--dev-code", "", "--dialog-id", "1295"],
        ["--dev-code", "tni_assistant", "--dialog-id", "1295"],
        ["--dev-code", "TNI_ASSISTANT", "--dialog-id", "1295", "--i-am-not-production"],
        ["--dev-code", "tni_assistant_dev", "--dialog-id", "chat5"],
        ["--dev-code", "tni_assistant_dev", "--dialog-id", "1295", "--listen-seconds", "-1"],
    ],
)
def test_probe_guard_refuses_invalid_or_production_args_before_network(argv, monkeypatch, capsys):
    called = False

    def fail_build(source, need_id):
        nonlocal called
        called = True
        return _client(FakeBitrix())

    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", fail_build)
    assert probe_bitrix_bot_v2.main(argv, env={}) == probe_bitrix_bot_v2.EXIT_ENVIRONMENT
    assert called is False
    err = capsys.readouterr().err
    assert "Refusing to run" in err or "--listen-seconds" in err


@pytest.mark.parametrize("remote_code", ["tni_assistant", "TNI_ASSISTANT", "other_dev"])
def test_probe_guard_refuses_production_or_mismatched_code_from_api(
    remote_code, monkeypatch, capsys
):
    fake = FakeBitrix({"imbot.v2.Bot.get": [{"result": {"bot": {"id": 77, "code": remote_code}}}]})
    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", lambda source, need_id: _client(fake))
    rc = probe_bitrix_bot_v2.main(
        ["--dev-code", "tni_assistant_dev", "--dialog-id", "1295", "--i-am-not-production"],
        env={},
    )
    assert rc == probe_bitrix_bot_v2.EXIT_ENVIRONMENT
    assert fake.methods() == ["imbot.v2.Bot.get"]
    err = capsys.readouterr().err
    assert "Refusing to run" in err


@pytest.mark.parametrize(
    ("dev_code", "extra_flags"),
    [
        ("tni_sandbox", ["--i-am-not-production"]),
        ("tni_assistant_dev", []),
    ],
)
def test_probe_guard_fallback_requires_dev_suffix_and_confirmation_flag(
    dev_code, extra_flags, monkeypatch, capsys
):
    fake = FakeBitrix(
        {"imbot.v2.Bot.get": [{"error": "ERROR_METHOD_NOT_FOUND", "error_description": "no"}]}
    )
    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", lambda source, need_id: _client(fake))
    rc = probe_bitrix_bot_v2.main(
        ["--dev-code", dev_code, "--dialog-id", "1295", "--listen-seconds", "0", *extra_flags],
        env={},
    )
    assert rc == probe_bitrix_bot_v2.EXIT_ENVIRONMENT
    assert fake.methods() == ["imbot.v2.Bot.get"]
    assert "Refusing to run" in capsys.readouterr().err


def test_probe_guard_fallback_allows_dev_suffix_with_confirmation_flag(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [{"error": "ERROR_METHOD_NOT_FOUND", "error_description": "no"}],
            "imbot.v2.Chat.Message.send": [{"result": {"id": 10}}, {"result": {"id": 11}}],
        }
    )
    clock = _FakeClock()
    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", lambda source, need_id: _client(fake))
    rc = probe_bitrix_bot_v2.main(
        [
            "--dev-code",
            "tni_assistant_dev",
            "--dialog-id",
            "1295",
            "--listen-seconds",
            "0",
            "--i-am-not-production",
        ],
        env={},
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert rc == probe_bitrix_bot_v2.EXIT_COMPLETED
    out = capsys.readouterr().out
    assert "fallback guard ok" in out
    assert "bot.update.reactions: ok" in out


# Full probe flow, payloads, events, errors, and secret hygiene ---------------


def test_probe_runs_all_steps_and_never_prints_secrets_or_values(monkeypatch, capsys):
    message_event = {
        "eventId": 501,
        "type": "ONIMBOTV2MESSAGEADD",
        "data": {
            "bot": {"id": 77},
            "dialogId": "1295",
            "message": {
                "id": 9001,
                "authorId": 1295,
                "text": "probe:send_a SECRET_MESSAGE_TEXT",
                "params": {"KEYBOARD_ACTION": "SEND"},
            },
            "user": {"id": 1295, "name": "Alex Secret", "email": "alex@example.com"},
            "users": {"1295": {"name": "Alex Secret"}},
        },
    }
    reaction_event = {
        "eventId": 502,
        "type": "ONIMBOTV2REACTIONCHANGE",
        "data": {
            "bot": {"id": 77},
            "reaction": "thumbs_up_secret_val",
            "action": "add",
            "message": {"id": 9002},
            "chat": {"id": 5},
            "user": {"id": 1295, "name": "Alex Secret"},
        },
    }
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [{"result": {"bot": {"id": 77, "code": "tni_assistant_dev"}}}],
            "imbot.v2.Chat.Message.send": [
                {"result": {"id": 101}},
                {"result": {"id": 102}},
                {"result": {"id": 103}},
            ],
            "imbot.v2.Event.get": [
                {
                    "result": {
                        "events": [message_event, reaction_event],
                        "nextOffset": 503,
                        "hasMore": False,
                    }
                },
                {"result": {"events": [], "nextOffset": 0, "hasMore": False}},
            ],
        }
    )
    clock = _FakeClock()
    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", lambda source, need_id: _client(fake))

    rc = probe_bitrix_bot_v2.main(
        ["--dev-code", "tni_assistant_dev", "--dialog-id", "1295", "--listen-seconds", "4"],
        env={},
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert rc == probe_bitrix_bot_v2.EXIT_COMPLETED

    # Step a: all 11 input action status codes sent with 2s spacing
    notify_calls = [p for m, p in fake.calls if m == "imbot.v2.Chat.InputAction.notify"]
    assert [p["statusMessageCode"] for p in notify_calls] == list(INPUT_ACTION_STATUS_CODES)
    assert all(p["dialogId"] == "1295" for p in notify_calls)
    assert clock.sleeps[: len(INPUT_ACTION_STATUS_CODES) - 1] == [2.0] * (
        len(INPUT_ACTION_STATUS_CODES) - 1
    )

    # Step b: send + update text; BLOCK keyboard (COMMAND-less SEND) + remove ("N")
    sends = [p for m, p in fake.calls if m == "imbot.v2.Chat.Message.send"]
    updates = [p for m, p in fake.calls if m == "imbot.v2.Chat.Message.update"]
    assert len(sends) == 3
    assert len(updates) == 2

    assert updates[0]["messageId"] == 101
    assert "message" in updates[0]["fields"]

    block_buttons = sends[1]["fields"]["keyboard"]["BUTTONS"]
    assert len(block_buttons) == 1
    assert block_buttons[0]["DISPLAY"] == "BLOCK"
    assert block_buttons[0]["ACTION"] == "SEND"
    assert "COMMAND" not in block_buttons[0]
    assert updates[1]["messageId"] == 102
    assert updates[1]["fields"]["keyboard"] == "N"

    # Step c: LINE keyboard with 2 SEND, 1 PUT, 1 alert
    line_buttons = sends[2]["fields"]["keyboard"]["BUTTONS"]
    assert all(btn["DISPLAY"] == "LINE" for btn in line_buttons)
    send_buttons = [btn for btn in line_buttons if btn["ACTION"] == "SEND"]
    put_buttons = [btn for btn in line_buttons if btn["ACTION"] == "PUT"]
    alert_buttons = [btn for btn in line_buttons if btn.get("BG_COLOR_TOKEN") == "alert"]
    assert len(send_buttons) >= 2
    assert len(put_buttons) == 1
    assert len(alert_buttons) == 1

    # Step d: Bot.update with isReactionsEnabled: True
    bot_updates = [p for m, p in fake.calls if m == "imbot.v2.Bot.update"]
    assert bot_updates == [{"botId": 77, "botToken": TOKEN, "fields": {"isReactionsEnabled": True}}]

    # Step e: Event.get polled and acknowledged with nextOffset=503
    event_calls = [p for m, p in fake.calls if m == "imbot.v2.Event.get"]
    assert "offset" not in event_calls[0]
    assert any(p.get("offset") == 503 for p in event_calls[1:])

    captured = capsys.readouterr()
    out = captured.out
    assert "guard.bot_get: ok" in out
    assert "message.update.text: ok" in out
    assert "message.update.remove_keyboard: ok" in out
    assert "message.send.line_keyboard: ok" in out
    assert "bot.update.reactions: ok" in out
    assert (
        "event: type=ONIMBOTV2MESSAGEADD keyboard_payload=yes(message.params.KEYBOARD_ACTION)"
        in out
    )
    assert "users.<id>.name" in out
    assert "event: type=ONIMBOTV2REACTIONCHANGE" in out
    assert "summary: total=2 ONIMBOTV2MESSAGEADD=1 ONIMBOTV2REACTIONCHANGE=1" in out

    # No secrets, message text, names, emails, values, or user ids anywhere in output
    for forbidden in (
        WEBHOOK,
        "bot-webhook-secret",
        TOKEN,
        "SECRET_MESSAGE_TEXT",
        "probe:send_a",
        "Alex Secret",
        "alex@example.com",
        "thumbs_up_secret_val",
        "1295",
        "9001",
    ):
        assert forbidden not in out
        assert forbidden not in captured.err


def test_probe_reports_step_error_codes_and_acknowledges_final_batch(monkeypatch, capsys):
    fake = FakeBitrix(
        {
            "imbot.v2.Bot.get": [{"result": {"bot": {"id": 77, "code": "tni_assistant_dev"}}}],
            "imbot.v2.Chat.InputAction.notify": [
                {"error": "ACCESS_DENIED", "error_description": "nope"}
            ],
            "imbot.v2.Chat.Message.send": [
                {"result": {"id": 201}},
                {"result": {"id": 202}},
                {"result": {"id": 203}},
            ],
            "imbot.v2.Chat.Message.update": [
                {"error": "MESSAGE_NOT_FOUND", "error_description": "missing"},
                {"result": True},
            ],
            "imbot.v2.Event.get": [
                {
                    "result": {
                        "events": [
                            {
                                "eventId": 801,
                                "type": "ONIMBOTV2MESSAGEADD",
                                "data": {"message": {"id": 1, "text": "hello"}},
                            }
                        ],
                        "nextOffset": 802,
                        "hasMore": False,
                    }
                },
                {"result": {"events": [], "nextOffset": 0, "hasMore": False}},
            ],
        }
    )
    clock = _FakeClock()
    monkeypatch.setattr(probe_bitrix_bot_v2, "build_client", lambda source, need_id: _client(fake))

    # listen_seconds=1 -> first poll sleeps 1s to hit deadline, then explicit event.ack runs
    rc = probe_bitrix_bot_v2.main(
        ["--dev-code", "tni_assistant_dev", "--dialog-id", "1295", "--listen-seconds", "1"],
        env={},
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert rc == probe_bitrix_bot_v2.EXIT_FAILED
    out = capsys.readouterr().out
    assert "input_action.IMBOT_AGENT_ACTION_THINKING: error ACCESS_DENIED" in out
    assert "message.update.text: error MESSAGE_NOT_FOUND" in out
    assert "message.update.remove_keyboard: ok" in out
    assert "event: type=ONIMBOTV2MESSAGEADD keyboard_payload=no" in out
    assert "event.ack: ok" in out
    assert "summary: total=1 ONIMBOTV2MESSAGEADD=1" in out

    event_calls = [p for m, p in fake.calls if m == "imbot.v2.Event.get"]
    assert event_calls[-1] == {"botId": 77, "botToken": TOKEN, "limit": 1, "offset": 802}


def test_register_and_probe_scripts_help_includes_safety_descriptions():
    """S8: --help flag descriptions and safety docstrings are preserved on both bot scripts."""
    from scripts import register_bitrix_bot

    reg_help = " ".join(register_bitrix_bot.build_parser().format_help().split())
    assert "remove a non-production bot (requires --code != tni_assistant" in reg_help
    assert "must match BITRIX_BOT_ID" in reg_help
    assert "imbot.v2.Bot.get cannot confirm the bot code" in reg_help
    assert "The webhook URL and\nthe token are never printed." in (
        register_bitrix_bot.__doc__ or ""
    )

    probe_help = " ".join(probe_bitrix_bot_v2.build_parser().format_help().split())
    assert "registered code of the dev bot" in probe_help
    assert "fallback confirmation required" in probe_help
    assert "Never prints message text, names, user ids," in (probe_bitrix_bot_v2.__doc__ or "")
