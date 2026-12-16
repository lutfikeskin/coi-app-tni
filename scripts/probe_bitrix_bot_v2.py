"""Manual live probe for Bitrix24 Chatbots 2.0 (``imbot.v2``) features on a DEV bot.

Tests input-action statuses, message updates, BLOCK/LINE keyboards, keyboard
removal, reaction events, and ``Event.get`` payloads against a private chat with
a non-production dev bot. Refuses to run against the production bot code
(``tni_assistant``).

Usage:
    python scripts/probe_bitrix_bot_v2.py --env-file .env.devbot \\
        --dev-code tni_assistant_dev --dialog-id <your-bitrix-user-id>

Output is one line per step (``step: ok`` or ``step: error <code>``) plus event
types and payload key names only. Never prints message text, names, user ids,
the webhook URL, or the bot token.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integrations.bitrix.bot_client import INPUT_ACTION_STATUS_CODES, BitrixBotClient
from integrations.bitrix.client import BitrixApiError
from scripts import register_bitrix_bot as reg

PRODUCTION_BOT_CODE = reg.BOT_CODE
EXIT_COMPLETED, EXIT_FAILED, EXIT_ENVIRONMENT = (
    reg.EXIT_COMPLETED,
    reg.EXIT_FAILED,
    reg.EXIT_ENVIRONMENT,
)
build_client, load_environment = reg.build_client, reg.load_environment
DEFAULT_LISTEN_SECONDS, POLL_INTERVAL_SECONDS = 120, 2.0
_KB_TOKENS = ("keyboard", "button", "command", "action", "context")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--env-file", help="read the BITRIX_BOT_* variables from this file")
    p.add_argument(
        "--dev-code",
        default=None,
        help=f"registered code of the dev bot (must not be {PRODUCTION_BOT_CODE!r})",
    )
    p.add_argument(
        "--dialog-id",
        required=True,
        help="your own private chat dialog id with the dev bot (your Bitrix user id)",
    )
    p.add_argument(
        "--listen-seconds",
        type=int,
        default=DEFAULT_LISTEN_SECONDS,
        help=f"how long to poll Event.get for button/reaction events (default: {DEFAULT_LISTEN_SECONDS})",
    )
    p.add_argument(
        "--i-am-not-production",
        action="store_true",
        help="fallback confirmation required if Bitrix cannot return the bot's registered code",
    )
    return p


def payload_key_paths(value: Any, *, prefix: str = "") -> list[str]:
    """Sorted dot-separated key paths inside ``value``; never returns values or numeric keys."""
    paths: set[str] = set()

    def walk(node: Any, cur: str) -> None:
        if isinstance(node, dict):
            if not node and cur:
                paths.add(cur)
            for k, child in node.items():
                s = str(k).strip()
                seg = "<id>" if not s or s.isdigit() else s
                nxt = f"{cur}.{seg}" if cur else seg
                walk(child, nxt) if isinstance(child, (dict, list)) and child else paths.add(nxt)
        elif isinstance(node, list):
            if not node and cur:
                paths.add(cur)
            for it in node:
                walk(it, cur) if isinstance(it, (dict, list)) else (paths.add(cur) if cur else None)

    walk(value, prefix)
    return sorted(paths)


def _check_dev_code(dev_code: str) -> str | None:
    code = (dev_code or "").strip()
    if not code:
        return "Refusing to run: --dev-code is required."
    if code.lower() == PRODUCTION_BOT_CODE.lower():
        return f"Refusing to run: --dev-code must not be production '{PRODUCTION_BOT_CODE}'."
    return None


def verify_dev_bot(
    client: BitrixBotClient, *, dev_code: str, i_am_not_production: bool
) -> tuple[bool, str]:
    if err := _check_dev_code(dev_code):
        return False, err
    code, reg_code, api_err = dev_code.strip(), None, None
    try:
        reg_code = client.bot_code()
    except BitrixApiError as exc:
        api_err = exc.code or "REQUEST_FAILED"
    if reg_code is not None:
        if reg_code.lower() == PRODUCTION_BOT_CODE.lower():
            return (
                False,
                f"Refusing to run: Bitrix reports production bot code '{PRODUCTION_BOT_CODE}'.",
            )
        if reg_code.lower() != code.lower():
            return (
                False,
                f"Refusing to run: Bitrix reports code '{reg_code}', which does not match --dev-code '{code}'.",
            )
        return True, "guard.bot_get: ok"
    if not code.endswith("_dev") or not i_am_not_production:
        d = f" ({api_err})" if api_err else ""
        return (
            False,
            f"Refusing to run: could not read the bot's registered code from Bitrix{d}; pass --dev-code ending in '_dev' together with --i-am-not-production.",
        )
    return True, f"guard.bot_get: error {api_err or 'NO_CODE'} (fallback guard ok)"


def _btn(*vals: str) -> dict[str, Any]:
    return dict(
        zip(("TEXT", "ACTION", "ACTION_VALUE", "DISPLAY", "BG_COLOR_TOKEN"), vals, strict=True)
    )


def run_probe(
    client: BitrixBotClient,
    *,
    dialog_id: str,
    listen_seconds: int = DEFAULT_LISTEN_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    had_error = False

    def step(name: str, action: Callable[[], Any]) -> tuple[bool, Any]:
        nonlocal had_error
        try:
            res = action()
        except BitrixApiError as exc:
            had_error = True
            print(f"{name}: error {exc.code or 'REQUEST_FAILED'}")
            return False, None
        print(f"{name}: ok")
        return True, res

    for i, sc in enumerate(INPUT_ACTION_STATUS_CODES):
        step(
            f"input_action.{sc}",
            lambda sc=sc: client.notify_action(dialog_id, status_code=sc, seconds=5),
        )
        if i < len(INPUT_ACTION_STATUS_CODES) - 1:
            sleep(2.0)

    blk = [_btn("Block SEND (will be removed)", "SEND", "probe:block_send", "BLOCK", "primary")]
    for sn, sfn, un, ufn in (
        (
            "message.send",
            lambda: client.send(dialog_id, "[Probe] Message before update."),
            "message.update.text",
            lambda m: client.update_message(m, text="[Probe] Message updated."),
        ),
        (
            "message.send.block_keyboard",
            lambda: client.send_card(
                dialog_id, "[Probe] BLOCK keyboard (removing shortly).", keyboard=blk
            ),
            "message.update.remove_keyboard",
            lambda m: client.update_message(
                m, text="[Probe] BLOCK keyboard removed.", keyboard="N"
            ),
        ),
    ):
        ok, mid = step(sn, sfn)
        if ok and mid:
            sleep(2.0)
            step(un, lambda m=mid, fn=ufn: fn(m))
        elif ok:
            had_error = True
            print(f"{un}: error NO_MESSAGE_ID")

    line_kb = [
        _btn("Send A", "SEND", "probe:send_a", "LINE", "primary"),
        _btn("Send B", "SEND", "probe:send_b", "LINE", "secondary"),
        _btn("Put text", "PUT", "probe:put_text ", "LINE", "base"),
        _btn("Alert button", "SEND", "probe:alert", "LINE", "alert"),
    ]
    msg = "[Probe] Press the LINE buttons below and react to this message."
    step("message.send.line_keyboard", lambda: client.send_card(dialog_id, msg, keyboard=line_kb))
    step("bot.update.reactions", lambda: client.update_bot(reactions_enabled=True))

    counts: Counter[str] = Counter()
    listen_err, offset, acked, deadline = (
        False,
        None,
        None,
        monotonic() + max(0, int(listen_seconds)),
    )
    try:
        while monotonic() < deadline:
            try:
                res = client.raw_events(offset)
            except BitrixApiError as exc:
                listen_err = True
                print(f"event.get: error {exc.code or 'REQUEST_FAILED'}")
                if (rem := deadline - monotonic()) > 0:
                    sleep(min(POLL_INTERVAL_SECONDS, rem))
                continue
            if offset is not None:
                acked = offset
            for item in res.get("events") or []:
                if not isinstance(item, dict):
                    continue
                raw_t = str(item.get("type") or "").strip().upper()
                etype = re.sub(r"[^A-Za-z0-9_.-]", "", raw_t) or "UNKNOWN"
                counts[etype] += 1
                data = item.get("data") if isinstance(item.get("data"), dict) else {}
                keys = payload_key_paths(data)
                klist = ",".join(keys) if keys else "none"
                if "MESSAGE" in etype:
                    kb = [p for p in keys if any(t in p.lower() for t in _KB_TOKENS)]
                    kb_s = f"yes({','.join(kb)})" if kb else "no"
                    print(f"event: type={etype} keyboard_payload={kb_s} keys={klist}")
                else:
                    print(f"event: type={etype} keys={klist}")
            try:
                nxt = int(res.get("nextOffset"))
            except (TypeError, ValueError):
                nxt = 0
            if nxt > 0:
                offset = nxt
            if (rem := deadline - monotonic()) <= 0:
                break
            sleep(min(0.6 if res.get("hasMore") else POLL_INTERVAL_SECONDS, rem))
    except KeyboardInterrupt:
        print("event.listen: interrupted")
    if offset is not None and offset != acked:
        ok, _ = step("event.ack", lambda: client.raw_events(offset, limit=1))
        listen_err |= not ok
    had_error |= listen_err
    print(f"event.listen: {'error POLL_FAILED' if listen_err else 'ok'}")
    parts = [f"total={sum(counts.values())}", *(f"{t}={c}" for t, c in sorted(counts.items()))]
    print(f"summary: {' '.join(parts)}")
    return EXIT_FAILED if had_error else EXIT_COMPLETED


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    a = build_parser().parse_args(argv)
    did, err = (a.dialog_id or "").strip(), _check_dev_code(a.dev_code or "")
    if err is None and not did.isdigit():
        err = (
            "Refusing to run: --dialog-id must be your numeric Bitrix user id (private chat only)."
        )
    if err is None and a.listen_seconds < 0:
        err = "--listen-seconds must be at least 0."
    if err is not None:
        return reg._err(err)
    try:
        client = build_client(
            env if env is not None else load_environment(a.env_file), need_id=True
        )
    except ValueError as exc:
        return reg._err(str(exc))
    dev_code = (a.dev_code or "").strip()
    ok, msg = verify_dev_bot(
        client, dev_code=dev_code, i_am_not_production=bool(a.i_am_not_production)
    )
    if not ok:
        return reg._err(msg)
    print(msg)
    return run_probe(
        client, dialog_id=did, listen_seconds=a.listen_seconds, sleep=sleep, monotonic=monotonic
    )


if __name__ == "__main__":
    raise SystemExit(main())
