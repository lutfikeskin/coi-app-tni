"""Register the TNI Assistant bot in Bitrix24, or check that it can chat.

The bot uses its own inbound webhook, created by a Bitrix administrator under
Developer resources > Other > Inbound webhook with the ``imbot`` scope and no
expiry date. Set in the environment (or pass ``--env-file .env``):

    BITRIX_BOT_WEBHOOK_URL   the webhook URL (secret)
    BITRIX_BOT_TOKEN         a secret of at most 40 characters you choose
    BITRIX_BOT_ID            printed by --apply; needed for --smoke

Usage:
    python scripts/register_bitrix_bot.py              # dry run: shows what would be registered
    python scripts/register_bitrix_bot.py --apply      # registers (repeatable) and prints the bot id
    python scripts/register_bitrix_bot.py --smoke      # reads waiting events once, answers one
    python scripts/register_bitrix_bot.py --inspect    # shows how waiting events are labelled
    python scripts/register_bitrix_bot.py --avatar logo.png   # replaces the profile picture
    python scripts/register_bitrix_bot.py --commands         # lists the chat commands, and what
                                                             # --register-commands would add
    python scripts/register_bitrix_bot.py --register-commands  # lists /help, /new and /summary
                                                             # when people type "/" with the bot
    python scripts/register_bitrix_bot.py --unregister-command 22  # removes one by id

``--smoke`` prints counts only. If someone has sent the bot a one-on-one
message, it answers that person "Connected." and acknowledges the events it
read, so the bot process later starts from an empty queue. The webhook URL and
the token are never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integrations.bitrix.bot_client import BitrixBotClient, parse_event, refusal_reasons
from integrations.bitrix.client import BitrixApiError

BOT_CODE = "tni_assistant"
BOT_NAME = "TNI Assistant"
BOT_POSITION = "Assistant"
SMOKE_REPLY = "Connected. TNI Assistant can read and answer your messages."
# Commands Bitrix lists when someone types "/" in a chat with the bot: (command,
# title, parameter hint). The list is the same for everyone in those chats.
# A typed registered command arrives as a command event, not a message (seen on
# the portal 2026-10-26), which the bot reads as the command typed.
COMMANDS = (
    ("summary", "Daily summary in our private chat", "intakes|quotes|requests|renewals day|week"),
    ("new", "Start a fresh conversation", "question"),
    ("help", "What I can do", ""),
)

EXIT_COMPLETED = 0
EXIT_FAILED = 2
EXIT_ENVIRONMENT = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="register the bot in Bitrix")
    mode.add_argument("--smoke", action="store_true", help="read events once and answer one")
    mode.add_argument(
        "--inspect",
        action="store_true",
        help="show how waiting events are labelled, without text, names or acknowledging",
    )
    mode.add_argument(
        "--avatar", metavar="IMAGE", help="replace the bot's profile picture (PNG, JPEG or GIF)"
    )
    mode.add_argument(
        "--commands",
        action="store_true",
        help="list the registered chat commands and what --register-commands would add",
    )
    mode.add_argument(
        "--register-commands",
        action="store_true",
        help="list /summary, /new and /help when people type / in a chat with the bot",
    )
    mode.add_argument(
        "--unregister-command", type=int, metavar="ID", help="remove a chat command by its id"
    )
    parser.add_argument("--env-file", help="read the BITRIX_BOT_* variables from this file")
    return parser


def load_environment(env_file: str | None) -> Mapping[str, str]:
    if not env_file:
        return os.environ
    from dotenv import dotenv_values

    values = {key: value for key, value in dotenv_values(env_file).items() if value is not None}
    return {**values, **os.environ}


def _bot_id(source: Mapping[str, str]) -> int | None:
    raw = (source.get("BITRIX_BOT_ID") or "").strip()
    return int(raw) if raw.isdigit() else None


def build_client(source: Mapping[str, str], *, need_id: bool) -> BitrixBotClient:
    url = (source.get("BITRIX_BOT_WEBHOOK_URL") or "").strip()
    token = (source.get("BITRIX_BOT_TOKEN") or "").strip()
    if not url or not token:
        raise ValueError("Set BITRIX_BOT_WEBHOOK_URL and BITRIX_BOT_TOKEN.")
    bot_id = _bot_id(source)
    if need_id and bot_id is None:
        raise ValueError("Set BITRIX_BOT_ID (run with --apply first).")
    return BitrixBotClient(url, bot_id=bot_id, bot_token=token)


def register(client: BitrixBotClient) -> int:
    bot_id = client.register(code=BOT_CODE, name=BOT_NAME, work_position=BOT_POSITION)
    print(f"Bot registered (or already registered): id {bot_id}.")
    print(f"Add this to the environment of the bot process: BITRIX_BOT_ID={bot_id}")
    return EXIT_COMPLETED


def set_avatar(client: BitrixBotClient, path: Path) -> int:
    try:
        client.set_avatar(path.read_bytes())
    except OSError:
        print(f"Cannot read {path}.", file=sys.stderr)
        return EXIT_ENVIRONMENT
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ENVIRONMENT
    except BitrixApiError as exc:
        print(f"Bitrix refused the request: {exc}", file=sys.stderr)
        return EXIT_FAILED
    print("Profile picture updated.")
    return EXIT_COMPLETED


def commands(client: BitrixBotClient, *, apply: bool) -> int:
    registered = {str(row.get("command") or "").lstrip("/"): row for row in client.commands()}
    for name, row in sorted(registered.items()):
        shown = "hidden" if row.get("hidden") else "listed"
        print(f"Registered: /{name} (id {row.get('id')}, {shown})")
    missing = [entry for entry in COMMANDS if entry[0] not in registered]
    if not apply:
        for name, title, _ in missing:
            print(f"--register-commands would list /{name}: {title}")
        if not missing:
            print("Every command is registered.")
        return EXIT_COMPLETED
    for name, title, params in missing:
        command_id = client.register_command(name, title=title, params=params)
        print(f"Listed /{name} (id {command_id}).")
    return EXIT_COMPLETED


def smoke(client: BitrixBotClient) -> int:
    batch = client.events(None)
    kinds = Counter(event.kind for event in batch.events)
    print(
        f"Read {len(batch.events)} event(s): {kinds['message']} message, {kinds['join']} join, "
        f"{kinds['other']} other; more waiting: {'yes' if batch.has_more else 'no'}."
    )
    target = next(
        (
            event
            for event in batch.events
            if event.kind == "message"
            and event.is_private
            and event.accepted
            and not event.is_system
            and event.dialog_id
        ),
        None,
    )
    if target is None:
        print("No one-on-one message from an employee yet. Message the bot in Bitrix and rerun.")
    else:
        client.send(target.dialog_id, SMOKE_REPLY)
        print("Answered one one-on-one message with 'Connected.'")
    if batch.next_offset is not None:
        client.events(batch.next_offset, limit=1)
        print("Acknowledged the events read.")
    return EXIT_COMPLETED


# Short labels and flags the bot filters on; every other value prints as its type only.
INSPECT_SHOWN_KEYS = frozenset(
    {
        "type",
        "messageType",
        "entityType",
        "extranet",
        "bot",
        "connector",
        "active",
        "isSystem",
        "externalAuthId",
        "intranetUser",
        "internalAccount",
        "eventMode",
    }
)


def describe_shape(value, key: str = "") -> object:
    """``value`` with names, text and ids replaced by their type."""

    if isinstance(value, dict):
        return {name: describe_shape(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [describe_shape(value[0], key), f"... {len(value)} items"] if value else []
    if key in INSPECT_SHOWN_KEYS and (value is None or isinstance(value, (bool, int, str))):
        return value if not isinstance(value, str) or len(value) <= 40 else "<long string>"
    if value is None:
        return None
    return f"<{type(value).__name__}>"


def inspect(client: BitrixBotClient) -> int:
    result = client.raw_events(None)
    raw = [item for item in result.get("events") or [] if isinstance(item, dict)]
    print(f"{len(raw)} event(s) waiting; nothing acknowledged.")
    for number, item in enumerate(raw, start=1):
        event = parse_event(item)
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        chat = data.get("chat") if isinstance(data.get("chat"), dict) else {}
        print(f"\nEvent {number}: {item.get('type')}")
        if event is not None:
            print(
                f"  parsed: kind={event.kind} private={event.is_private} "
                f"system={event.is_system} accepted={event.accepted} "
                f"has_dialog={bool(event.dialog_id)}"
            )
        print(f"  refused because: {', '.join(refusal_reasons(user, chat)) or 'not refused'}")
        print("  shape: " + json.dumps(describe_shape(data), indent=2).replace("\n", "\n  "))
    return EXIT_COMPLETED


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        source = load_environment(args.env_file)
        needs_id = (
            args.smoke
            or args.inspect
            or args.avatar
            or args.commands
            or args.register_commands
            or args.unregister_command is not None
        )
        client = build_client(source, need_id=bool(needs_id))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ENVIRONMENT
    if args.avatar:
        return set_avatar(client, Path(args.avatar))
    try:
        if args.commands or args.register_commands:
            return commands(client, apply=args.register_commands)
        if args.unregister_command is not None:
            client.unregister_command(args.unregister_command)
            print(f"Removed command id {args.unregister_command}.")
            return EXIT_COMPLETED
    except BitrixApiError as exc:
        print(f"Bitrix refused the request: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if not (args.apply or args.smoke or args.inspect):
        print(
            f"Dry run. --apply would register code '{BOT_CODE}', name '{BOT_NAME}', "
            f"position '{BOT_POSITION}', type 'bot', event mode 'fetch'."
        )
        return EXIT_COMPLETED
    try:
        if args.inspect:
            return inspect(client)
        return register(client) if args.apply else smoke(client)
    except BitrixApiError as exc:
        print(f"Bitrix refused the request: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
