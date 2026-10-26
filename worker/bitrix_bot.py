"""Entry point of the Bitrix chat bot process (``SERVICE_ROLE=bitrix-bot``).

Run exactly one: it polls Bitrix for the TNI Assistant bot's messages and
answers them with the in-app assistant. A second copy waits for the first's
lease instead of answering twice. Stop it with Ctrl+C or SIGTERM; answers in
progress finish first.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys

EXIT_ENVIRONMENT = 3


def _settings_or_exit():
    from core.application.bitrix_bot.settings import BitrixBotSettings

    try:
        settings = BitrixBotSettings.from_env()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return None
    if not settings.configured:
        print(
            "Set BITRIX_BOT_WEBHOOK_URL, BITRIX_BOT_TOKEN and BITRIX_BOT_ID for the bot process.",
            file=sys.stderr,
        )
        return None
    if not settings.enabled:
        print("BITRIX_BOT_ENABLED is not true; the bot will wait without polling.")
    return settings


def configure_job_dispatch(settings) -> None:
    """Send pressed reports where the web service sends them: Celery in production.

    The runtime reads ``WEB_REPORT_JOBS_DISPATCH`` when it dispatches a job and
    otherwise runs it inline, which here would be inside the bot process.
    """

    if settings.report_jobs:
        os.environ["WEB_REPORT_JOBS_DISPATCH"] = settings.report_jobs


async def serve(bot) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except (NotImplementedError, RuntimeError):
            # Windows: no loop signal handlers; Ctrl+C still reaches signal.signal.
            signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))
    await bot.run(stop)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    from core.platform.log_streams import route_stream_handlers
    from core.platform.production import validate_production_environment

    # INFO to stdout, warnings and errors to stderr, as for the other roles.
    route_stream_handlers(logging.getLogger())

    try:
        validate_production_environment(role="bitrix-bot")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ENVIRONMENT
    settings = _settings_or_exit()
    if settings is None:
        return EXIT_ENVIRONMENT

    from core.application.bitrix_bot.bot import BitrixBot
    from core.platform.runtime import AppRuntime
    from integrations.bitrix.bot_client import BitrixBotClient

    configure_job_dispatch(settings)
    runtime = AppRuntime()
    if not runtime.agent.current_settings().enabled:
        print("AGENT_ENABLED is not true; the bot will tell people the assistant is off.")
    client = BitrixBotClient(
        settings.webhook_url, bot_id=settings.bot_id, bot_token=settings.bot_token
    )
    bot = BitrixBot(runtime, settings, client, owner=f"{socket.gethostname()}:{os.getpid()}")
    try:
        asyncio.run(serve(bot))
    finally:
        runtime.engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
