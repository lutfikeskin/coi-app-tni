"""Run the Bitrix chat bot locally, reading settings from an env file.

Usage (from the repository root, while the web server uses the same database):
    python scripts/run_bitrix_bot.py --env-file .env

Needs BITRIX_BOT_ENABLED=true, BITRIX_BOT_WEBHOOK_URL, BITRIX_BOT_TOKEN and
BITRIX_BOT_ID, plus the assistant's own settings (AGENT_ENABLED, AGENT_MODEL
and the provider key). Answers come from the database this process opens, the
same one the web server uses with the same env file. Stop with Ctrl+C.

Do not run it while another copy (for example production) serves the same
bot: both would read the same Bitrix queue.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env-file", help="load settings from this file before starting")
    args = parser.parse_args(argv)
    if args.env_file:
        from dotenv import load_dotenv

        # The shell's own variables win, as with uvicorn --env-file.
        load_dotenv(args.env_file, override=False)

    from worker.bitrix_bot import main as run_bot

    return run_bot()


if __name__ == "__main__":
    raise SystemExit(main())
