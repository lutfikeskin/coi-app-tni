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
    python scripts/register_bitrix_bot.py --code tni_assistant_dev --name "TNI Assistant (dev)" --hidden --reactions --apply
    python scripts/register_bitrix_bot.py --code tni_assistant_dev --bot-id 77 --unregister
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

BOT_CODE, BOT_NAME, BOT_POSITION = "tni_assistant", "TNI Assistant", "Assistant"
COMMANDS = (
    ("summary", "Daily summary in our private chat", "intakes|quotes|requests|renewals day|week"),
    ("new", "Start a fresh conversation", "question"),
    ("help", "What I can do", ""),
)
INSPECT_SHOWN_KEYS = frozenset(
    {"type", "messageType", "entityType", "extranet", "bot", "connector", "active"}
    | {"isSystem", "externalAuthId", "intranetUser", "internalAccount", "eventMode"}
)
EXIT_COMPLETED, EXIT_FAILED, EXIT_ENVIRONMENT = 0, 2, 3


def _err(msg: str, code: int = EXIT_ENVIRONMENT) -> int:
    print(msg, file=sys.stderr)
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    m = p.add_mutually_exclusive_group()
    m.add_argument("--apply", action="store_true", help="register the bot in Bitrix")
    m.add_argument("--smoke", action="store_true", help="read events once and answer one")
    m.add_argument(
        "--inspect",
        action="store_true",
        help="show how waiting events are labelled, without text, names or acknowledging",
    )
    m.add_argument(
        "--avatar", metavar="IMAGE", help="replace the bot's profile picture (PNG, JPEG or GIF)"
    )
    m.add_argument(
        "--commands",
        action="store_true",
        help="list the registered chat commands and what --register-commands would add",
    )
    m.add_argument(
        "--register-commands",
        action="store_true",
        help="list /summary, /new and /help when people type / in a chat with the bot",
    )
    m.add_argument(
        "--unregister-command", type=int, metavar="ID", help="remove a chat command by its id"
    )
    m.add_argument(
        "--unregister",
        action="store_true",
        help="remove a non-production bot (requires --code != tni_assistant and --bot-id matching BITRIX_BOT_ID)",
    )
    p.add_argument(
        "--code",
        default=None,
        help=f"bot code to register or unregister (default for register: {BOT_CODE})",
    )
    p.add_argument(
        "--bot-id",
        type=int,
        default=None,
        metavar="ID",
        help="bot id to confirm when using --unregister (must match BITRIX_BOT_ID)",
    )
    p.add_argument(
        "--i-am-not-production",
        action="store_true",
        help="fallback confirmation for --unregister if imbot.v2.Bot.get cannot confirm the bot code",
    )
    p.add_argument(
        "--name",
        default=BOT_NAME,
        help=f"bot display name at registration (default: {BOT_NAME!r})",
    )
    p.add_argument(
        "--hidden",
        action="store_true",
        help="hide the bot from Bitrix contact search at registration (isHidden=true)",
    )
    p.add_argument(
        "--reactions",
        action="store_true",
        help="enable reaction events at registration (isReactionsEnabled=true)",
    )
    p.add_argument("--env-file", help="read the BITRIX_BOT_* variables from this file")
    return p


def load_environment(env_file: str | None) -> Mapping[str, str]:
    if not env_file:
        return os.environ
    from dotenv import dotenv_values

    return {**{k: v for k, v in dotenv_values(env_file).items() if v is not None}, **os.environ}


def build_client(source: Mapping[str, str], *, need_id: bool) -> BitrixBotClient:
    url = (source.get("BITRIX_BOT_WEBHOOK_URL") or "").strip()
    token = (source.get("BITRIX_BOT_TOKEN") or "").strip()
    if not url or not token:
        raise ValueError("Set BITRIX_BOT_WEBHOOK_URL and BITRIX_BOT_TOKEN.")
    raw_id = (source.get("BITRIX_BOT_ID") or "").strip()
    bot_id = int(raw_id) if raw_id.isdigit() else None
    if need_id and bot_id is None:
        raise ValueError("Set BITRIX_BOT_ID (run with --apply first).")
    return BitrixBotClient(url, bot_id=bot_id, bot_token=token)


def unregister(
    client: BitrixBotClient, *, code: str, expected_bot_id: int, i_am_not_production: bool = False
) -> int:
    if client.bot_id != expected_bot_id:
        return _err(
            f"Refusing to unregister: --bot-id {expected_bot_id} does not match BITRIX_BOT_ID ({client.bot_id})."
        )
    try:
        reg_code = client.bot_code()
    except BitrixApiError as exc:
        if exc.code != "ERROR_METHOD_NOT_FOUND":
            raise
        reg_code = None
    if reg_code is not None:
        if reg_code.lower() == BOT_CODE.lower():
            return _err(f"Refusing to unregister: Bitrix reports production code '{BOT_CODE}'.")
        if reg_code.lower() != code.lower():
            return _err(
                f"Refusing to unregister: Bitrix reports code '{reg_code}', which does not match --code '{code}'."
            )
    elif not i_am_not_production:
        return _err(
            "Refusing to unregister: imbot.v2.Bot.get could not confirm the bot's code; pass --i-am-not-production to proceed."
        )
    client.unregister()
    print(f"Bot '{code}' (id {client.bot_id}) unregistered.")
    return EXIT_COMPLETED


def commands(client: BitrixBotClient, *, apply: bool) -> int:
    reg = {str(r.get("command") or "").lstrip("/"): r for r in client.commands()}
    for name, row in sorted(reg.items()):
        print(
            f"Registered: /{name} (id {row.get('id')}, {'hidden' if row.get('hidden') else 'listed'})"
        )
    missing = [e for e in COMMANDS if e[0] not in reg]
    if not apply:
        for name, title, _ in missing:
            print(f"--register-commands would list /{name}: {title}")
        if not missing:
            print("Every command is registered.")
        return EXIT_COMPLETED
    for name, title, params in missing:
        print(f"Listed /{name} (id {client.register_command(name, title=title, params=params)}).")
    return EXIT_COMPLETED


def smoke(client: BitrixBotClient) -> int:
    batch = client.events(None)
    k, more = Counter(ev.kind for ev in batch.events), ("yes" if batch.has_more else "no")
    print(
        f"Read {len(batch.events)} event(s): {k['message']} message, {k['join']} join, {k['other']} other; more waiting: {more}."
    )
    target = next(
        (
            e
            for e in batch.events
            if e.kind == "message"
            and e.is_private
            and e.accepted
            and not e.is_system
            and e.dialog_id
        ),
        None,
    )
    if target is None:
        print("No one-on-one message from an employee yet. Message the bot in Bitrix and rerun.")
    else:
        client.send(target.dialog_id, "Connected. TNI Assistant can read and answer your messages.")
        print("Answered one one-on-one message with 'Connected.'")
    if batch.next_offset is not None:
        client.events(batch.next_offset, limit=1)
        print("Acknowledged the events read.")
    return EXIT_COMPLETED


def describe_shape(value, key: str = "") -> object:
    if isinstance(value, dict):
        return {k: describe_shape(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [describe_shape(value[0], key), f"... {len(value)} items"] if value else []
    if key in INSPECT_SHOWN_KEYS and (value is None or isinstance(value, (bool, int, str))):
        return value if not isinstance(value, str) or len(value) <= 40 else "<long string>"
    return None if value is None else f"<{type(value).__name__}>"


def inspect(client: BitrixBotClient) -> int:
    raw = [it for it in client.raw_events(None).get("events") or [] if isinstance(it, dict)]
    print(f"{len(raw)} event(s) waiting; nothing acknowledged.")
    for i, item in enumerate(raw, 1):
        ev = parse_event(item)
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        u = data.get("user") if isinstance(data.get("user"), dict) else {}
        c = data.get("chat") if isinstance(data.get("chat"), dict) else {}
        print(f"\nEvent {i}: {item.get('type')}")
        if ev is not None:
            print(
                f"  parsed: kind={ev.kind} private={ev.is_private} system={ev.is_system} accepted={ev.accepted} has_dialog={bool(ev.dialog_id)}"
            )
        print(f"  refused because: {', '.join(refusal_reasons(u, c)) or 'not refused'}")
        print("  shape: " + json.dumps(describe_shape(data), indent=2).replace("\n", "\n  "))
    return EXIT_COMPLETED


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    if a.unregister:
        code = (a.code or "").strip()
        if not code:
            return _err(f"Refusing to unregister without --code (must not be '{BOT_CODE}').")
        if code.lower() == BOT_CODE.lower():
            return _err(f"Refusing to unregister the production bot code '{BOT_CODE}'.")
        if a.bot_id is None or a.bot_id <= 0:
            return _err("Refusing to unregister without --bot-id matching BITRIX_BOT_ID.")
    flags = (
        a.smoke,
        a.inspect,
        a.avatar,
        a.commands,
        a.register_commands,
        a.unregister_command is not None,
        a.unregister,
    )
    try:
        client = build_client(load_environment(a.env_file), need_id=any(flags))
    except ValueError as exc:
        return _err(str(exc))
    code, name = (a.code or BOT_CODE).strip(), (a.name or BOT_NAME).strip()
    try:
        if a.avatar:
            try:
                client.set_avatar(Path(a.avatar).read_bytes())
            except OSError:
                return _err(f"Cannot read {a.avatar}.")
            except ValueError as exc:
                return _err(str(exc))
            print("Profile picture updated.")
            return EXIT_COMPLETED
        if a.unregister:
            kw = {
                "code": (a.code or "").strip(),
                "expected_bot_id": a.bot_id,
                "i_am_not_production": bool(a.i_am_not_production),
            }
            return unregister(client, **kw)
        if a.commands or a.register_commands:
            return commands(client, apply=a.register_commands)
        if a.unregister_command is not None:
            client.unregister_command(a.unregister_command)
            print(f"Removed command id {a.unregister_command}.")
            return EXIT_COMPLETED
        if a.inspect:
            return inspect(client)
        if a.apply:
            kw = {
                "code": code,
                "name": name,
                "work_position": BOT_POSITION,
                "hidden": a.hidden,
                "reactions_enabled": a.reactions,
            }
            bid = client.register(**kw)
            print(
                f"Bot registered (or already registered): id {bid}.\nAdd this to the environment of the bot process: BITRIX_BOT_ID={bid}"
            )
            return EXIT_COMPLETED
        if a.smoke:
            return smoke(client)
    except BitrixApiError as exc:
        return _err(f"Bitrix refused the request: {exc}", EXIT_FAILED)
    extras = [*(["hidden"] if a.hidden else []), *(["reactions enabled"] if a.reactions else [])]
    ex_s = f" ({', '.join(extras)})" if extras else ""
    print(
        f"Dry run. --apply would register code '{code}', name '{name}', position '{BOT_POSITION}', type 'bot', event mode 'fetch'{ex_s}."
    )
    return EXIT_COMPLETED


if __name__ == "__main__":
    raise SystemExit(main())
