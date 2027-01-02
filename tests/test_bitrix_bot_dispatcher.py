"""The Bitrix bot process end to end: fake Bitrix, scripted fake model, synthetic SQLite data."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from core.agent_models import AgentAction, AgentRun, AgentSession
from core.application.agent.prompt import BITRIX_CONTEXT, build_instructions
from core.application.artifact_storage import InMemoryArtifactStore
from core.application.bitrix_bot import dispatcher as texts
from core.application.bitrix_bot.bot import BitrixBot
from core.application.bitrix_bot.links import create_link_code
from core.application.bitrix_bot.settings import BitrixBotSettings
from core.bitrix_bot_models import (
    BitrixBotCard,
    BitrixBotConversation,
    BitrixBotInbox,
    BitrixBotLink,
    BitrixBotState,
)
from core.platform.runtime import AppRuntime
from core.platform.unit_of_work import UnitOfWork
from integrations.agent.pydantic_runtime import PydanticAIRuntime
from integrations.bitrix.bot_client import (
    INPUT_ACTION_STATUS_CODES,
    THINKING_STATUS,
    BotEvent,
    EventBatch,
)
from integrations.bitrix.client import BitrixApiError
from tests.agent_support import add_user, context_for, make_engine, seed_policies

ORIGIN = "https://ops.example.com"
PERSON = "1295"


class FakeBitrixBot:
    """Queues event batches; records what the bot sends. Set ``fail_sends`` or
    ``fail_uploads`` to time out that many sends or uploads, and add a dialog
    to ``refusing`` for Bitrix to refuse every send there."""

    def __init__(self):
        self.batches: list[list[BotEvent]] = []
        self.sent: list[tuple[str, str]] = []
        self.replies: list[int | None] = []
        self.cards: list[tuple[str, str, dict | None, list]] = []
        self.updates: list[tuple[int, dict]] = []
        self.uploads: list[tuple[str, str, bytes, str]] = []
        self.left: list[str] = []
        self.thinking_calls = 0
        self.status_calls: list[tuple[str, str, int]] = []
        self.fail_sends = 0
        self.fail_uploads = 0
        self.fail_updates = 0
        self.fail_notifies = 0
        self.refusing: set[str] = set()
        self.offsets: list[int | None] = []
        self._next = 100

    def events(self, offset, *, limit=50):
        self.offsets.append(offset)
        events = self.batches.pop(0) if self.batches else []
        self._next += len(events)
        return EventBatch(events=events, next_offset=self._next if events else None, has_more=False)

    def send(self, dialog_id, text, *, reply_to=None):
        if dialog_id in self.refusing:
            raise BitrixApiError(
                "Bitrix imbot.v2.Chat.Message.send request failed: ACCESS_DENIED",
                code="ACCESS_DENIED",
            )
        if self.fail_sends:
            self.fail_sends -= 1
            raise BitrixApiError("Bitrix imbot.v2.Chat.Message.send request failed: Timeout")
        self.sent.append((dialog_id, text))
        self.replies.append(reply_to)
        return len(self.sent)

    def send_card(self, dialog_id, text, *, attach=None, keyboard=None):
        self.cards.append((dialog_id, text, attach, keyboard or []))
        return len(self.cards)

    def update_message(
        self, message_id, *, text=None, attach=None, keyboard=None, url_preview=None
    ):
        if self.fail_updates:
            self.fail_updates -= 1
            raise BitrixApiError(
                "Bitrix imbot.v2.Chat.Message.update request failed for 9300217157"
            )
        fields = {}
        if text is not None:
            fields["message"] = text
        if attach is not None:
            fields["attach"] = attach
        if keyboard is not None:
            fields["keyboard"] = keyboard
        if url_preview is not None:
            fields["urlPreview"] = bool(url_preview)
        self.updates.append((int(message_id), fields))

    def upload_file(self, dialog_id, name, content, *, message=""):
        if self.fail_uploads:
            self.fail_uploads -= 1
            raise BitrixApiError("Bitrix im.disk.file.commit request failed: Timeout")
        self.uploads.append((dialog_id, name, content, message))
        return len(self.uploads)

    def notify_action(self, dialog_id, *, status_code=THINKING_STATUS, seconds=30):
        if self.fail_notifies:
            self.fail_notifies -= 1
            raise BitrixApiError("Bitrix imbot.v2.Chat.InputAction.notify request failed: Timeout")
        self.status_calls.append((dialog_id, status_code, seconds))
        if status_code == THINKING_STATUS:
            self.thinking_calls += 1

    def thinking(self, dialog_id, *, seconds=30):
        self.notify_action(dialog_id, status_code=THINKING_STATUS, seconds=seconds)

    def leave(self, dialog_id):
        self.left.append(dialog_id)

    def texts(self):
        return [text for _, text in self.sent]


_ids = iter(range(5000, 10_000))


def event(
    text="Which policy expires soonest?",
    *,
    kind="message",
    author=PERSON,
    private=True,
    accepted=True,
    sent_at=None,
    event_id=None,
):
    number = event_id or next(_ids)
    return BotEvent(
        event_id=str(number),
        kind=kind,
        dialog_id=author if private else "chat9",
        author_id=author,
        message_id=str(number) if kind == "message" else None,
        text=text if kind != "join" else "",
        is_system=False,
        is_private=private,
        accepted=accepted,
        sent_at=sent_at or datetime.utcnow(),
    )


class Model:
    """Searches policies once, then answers. Counts model streams."""

    def __init__(self, tool="policy_search", args=None, answer="Found **9300217157**."):
        self.calls = 0
        self.tool = tool
        self.args = args if args is not None else {"query": "9300217157"}
        self.answer = answer
        self.before = None
        self.instructions = ""
        self.tools: list[str] = []

    async def stream(self, messages, info):
        self.calls += 1
        self.instructions = next(
            (message.instructions for message in messages if getattr(message, "instructions", "")),
            "",
        )
        self.tools = [tool.name for tool in getattr(info, "function_tools", ())]
        if self.before is not None:
            self.before()
        if any(part.part_kind == "tool-return" for message in messages for part in message.parts):
            yield self.answer
            return
        yield {0: DeltaToolCall(name=self.tool, json_args=json.dumps(self.args))}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    engine = make_engine(tmp_path)
    seed_policies(engine)
    admin = add_user(engine)
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    model = Model()
    runtime.agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=model.stream)
    )
    settings = BitrixBotSettings(
        enabled=True,
        webhook_url="https://tni.bitrix24.com/rest/1/x/",
        bot_token="token",
        bot_id=676,
        public_origin=ORIGIN,
    )
    fake = FakeBitrixBot()
    bot = BitrixBot(runtime, settings, fake, owner="test-bot")
    return {
        "engine": engine,
        "admin": admin,
        "runtime": runtime,
        "model": model,
        "fake": fake,
        "bot": bot,
        "settings": settings,
    }


async def _drain(bot: BitrixBot):
    while bot.running:
        await asyncio.gather(*list(bot.running.values()))
        await bot.dispatch()


def cycle(world, *events):
    """One poll with ``events``, then answer everything that can be answered."""

    if events:
        world["fake"].batches.append(list(events))

    async def run():
        result = await world["bot"].poll_once()
        await world["bot"].dispatch()
        await _drain(world["bot"])
        return result

    return asyncio.run(run())


def link(world, bitrix_user=PERSON):
    with UnitOfWork(world["engine"]) as uow:
        code, _ = create_link_code(uow.session, context_for(world["admin"]))
        uow.commit()
    cycle(world, event(f"/link {code}", author=bitrix_user))
    assert world["fake"].texts()[-1] == texts.LINKED


def inbox_rows(world):
    with UnitOfWork(world["engine"]) as uow:
        return [
            (row.status, row.error_code, row.text, row.run_id)
            for row in uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id)
        ]


def test_unlinked_people_are_told_how_to_link_and_the_model_is_not_called(world):
    cycle(world, event())
    reply = world["fake"].texts()[-1]
    assert "Ask a TNI Ops admin to add you" in reply
    assert f"[url={ORIGIN}/bitrix-chat]" in reply
    assert world["model"].calls == 0
    assert inbox_rows(world) == [("answered", "bitrix_bot.not_linked", None, None)]


def test_a_linked_admin_gets_a_short_answer_without_links_into_the_app(world):
    link(world)
    cycle(world, event("Which policy expires soonest?"))
    reply = world["fake"].texts()[-1]
    assert reply.startswith("Found [b]9300217157[/b].")
    assert "Checked" not in reply
    assert BITRIX_CONTEXT in world["model"].instructions
    # Everyone in a group sees the answer, Bitrix-only people too: no TNI Ops links.
    assert ORIGIN not in reply and "[url=" not in reply
    assert world["fake"].thinking_calls >= 1
    with UnitOfWork(world["engine"]) as uow:
        conversation = uow.session.query(AgentSession).one()
        assert conversation.channel == "bitrix"
        assert conversation.user_id == world["admin"]
        mapped = uow.session.query(BitrixBotConversation).one()
        assert (mapped.dialog_id, mapped.agent_session_id) == (PERSON, conversation.id)
    status, code, text, run_id = inbox_rows(world)[-1]
    assert (status, code, text) == ("answered", None, None)
    assert run_id is not None


def test_follow_ups_continue_the_conversation_and_new_starts_another(world):
    link(world)
    cycle(world, event("first"))
    cycle(world, event("second"))
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentSession).count() == 1
        assert uow.session.query(AgentRun).count() == 2
    cycle(world, event("/new"))
    assert world["fake"].texts()[-1] == texts.NEW_STARTED
    cycle(world, event("third"))
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentSession).count() == 2
    cycle(world, event("/new Which policy expires soonest?"))
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentSession).count() == 3


def test_command_words_without_a_slash_are_questions(world):
    link(world)
    for question in ("new", "help", "link the COI to this deal", "New policies this week?"):
        cycle(world, event(question))
        assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")
    assert world["model"].calls >= 4
    assert not any(code == "bitrix_bot.link_invalid" for _, code, _, _ in inbox_rows(world))


def test_slash_commands(world):
    cycle(world, event("/help"))
    assert "Ask a TNI Ops admin to add you" in world["fake"].texts()[-1]
    link(world)
    cycle(world, event("/HELP"))
    assert world["fake"].texts()[-1] == texts.help_text(summary=True)
    cycle(world, event("/nwe"))
    assert world["fake"].texts()[-1] == "I don't know /nwe. Commands: /summary, /new, /help."
    cycle(world, event("/link"))
    assert "Ask a TNI Ops admin to add you" in world["fake"].texts()[-1]
    assert world["model"].calls == 0
    cycle(world, event("/database/policies/1 what is this?"))
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")


def test_summary_is_the_tools_card_with_deal_links_and_no_model(world, monkeypatch):
    from core.application.agent.features.bitrix import clear_option_cache
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import WEBHOOK, FakeBitrix
    from tests.test_daily_summary import stock_portal

    clear_option_cache()
    portal = FakeBitrix()
    runtime = world["runtime"]
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=portal, min_interval=0, retry_delays=(), sleep=lambda _: None
    )
    stock_portal(runtime, portal, monkeypatch)
    monkeypatch.setattr(texts, "bitrix_portal_url", lambda settings: "https://tni.bitrix24.com")
    link(world)

    cycle(world, event("/summary 2026-10-23"))
    sent = world["fake"].texts()[-1]
    assert sent.startswith("[b]Daily summary: Fri, Oct 23, 2026[/b]")
    assert "[b]Intakes: 3[/b] (Ayaz 2, Anwar 1)" in sent
    assert "[url=https://tni.bitrix24.com/crm/deal/details/200001/]#200001[/url]" in sent
    assert world["model"].calls == 0
    # Then the page of charts: an image to look at, the PDF to keep.
    uploads = world["fake"].uploads
    assert [name for _, name, _, _ in uploads] == [
        "daily-summary-2026-10-23.png",
        "daily-summary-2026-10-23.pdf",
    ]
    assert uploads[0][2][1:4] == b"PNG" and uploads[1][2].startswith(b"%PDF")

    for wrong in ("/summary last week", "/summary 2026-10-01 2026-10-23"):
        cycle(world, event(wrong))
        assert world["fake"].texts()[-1] == texts.SUMMARY_USAGE
    assert world["model"].calls == 0


def test_summary_week_renders_full_card_on_large_busy_day(world, monkeypatch):
    """A busy /summary week renders the full card (25 deals/section) without hitting 32 KiB."""

    from core.application.agent.features.bitrix import clear_option_cache
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import WEBHOOK, FakeBitrix
    from tests.test_daily_summary import stock_large_day, stock_portal

    clear_option_cache()
    portal = FakeBitrix()
    runtime = world["runtime"]
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=portal, min_interval=0, retry_delays=(), sleep=lambda _: None
    )
    stock_portal(runtime, portal, monkeypatch)
    stock_large_day(world["engine"], portal, monkeypatch)
    monkeypatch.setattr(texts, "bitrix_portal_url", lambda settings: "https://tni.bitrix24.com")
    link(world)

    cycle(world, event("/summary 2026-10-17 2026-10-23"))
    sent_text = "\n".join(world["fake"].texts())
    assert "[b]Daily summary: Sat, Oct 17 to Fri, Oct 23, 2026[/b]" in sent_text
    assert "[b]Quoted: 30[/b]" in sent_text
    assert "[url=https://tni.bitrix24.com/crm/deal/details/310029/]#310029[/url]" in sent_text
    assert "[url=https://tni.bitrix24.com/crm/deal/details/310005/]#310005[/url]" in sent_text
    assert "• and 5 more" in sent_text
    assert texts.SUMMARY_FAILED not in sent_text
    assert world["model"].calls == 0


def test_charts_bitrix_refused_are_said_in_one_line_after_the_numbers(world, monkeypatch):
    from core.application.agent.features.bitrix import clear_option_cache
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import WEBHOOK, FakeBitrix
    from tests.test_daily_summary import stock_portal

    clear_option_cache()
    portal = FakeBitrix()
    runtime = world["runtime"]
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=portal, min_interval=0, retry_delays=(), sleep=lambda _: None
    )
    stock_portal(runtime, portal, monkeypatch)
    link(world)
    world["fake"].fail_uploads = 1
    cycle(world, event("/summary 2026-10-23"))
    *_, card, note = world["fake"].texts()
    assert card.startswith("[b]Daily summary: Fri, Oct 23, 2026[/b]")
    assert note == texts.SUMMARY_CHARTS_FAILED
    assert world["fake"].uploads == []


def _summary_portal(world, monkeypatch):
    """The fake portal with Oct 23's deals, and the sheets on a fake BigQuery."""

    from core.application.agent.features.bitrix import clear_option_cache
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import WEBHOOK, FakeBitrix
    from tests.test_daily_summary import stock_portal

    clear_option_cache()
    portal = FakeBitrix()
    runtime = world["runtime"]
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=portal, min_interval=0, retry_delays=(), sleep=lambda _: None
    )
    stock_portal(runtime, portal, monkeypatch)


def _member(world, profile=None, bitrix_user_id="77"):
    from core.application.bitrix_bot.links import add_chat_member, set_summary_profile
    from core.bitrix_bot_models import BitrixBotLink

    admin = context_for(world["admin"])
    with UnitOfWork(world["engine"]) as uow:
        add_chat_member(uow.session, admin, bitrix_user_id=bitrix_user_id, name="Ayse Agent")
        uow.session.flush()
        user_id = (
            uow.session.query(BitrixBotLink).filter_by(bitrix_user_id=bitrix_user_id).one().user_id
        )
        if profile is not None:
            set_summary_profile(uow.session, admin, user_id, profile)
        uow.commit()
    return user_id


def test_people_without_a_summary_profile_are_never_told_it_exists(world):
    """/summary is answered like any unknown command, and /help leaves it out."""

    _member(world)
    world["runtime"].agent.crm_client = lambda: pytest.fail("Bitrix was read for a refused summary")
    for command in ("/summary", "/summary 2026-10-23", "/summary yesterday please"):
        cycle(world, event(command, author="77"))
        assert world["fake"].texts()[-1] == "I don't know /summary. Commands: /new, /help."
    cycle(world, event("/help", author="77"))
    assert world["fake"].texts()[-1] == texts.help_text(summary=False)
    assert "summary" not in world["fake"].texts()[-1]
    cycle(world, event("/nwe", author="77"))
    assert world["fake"].texts()[-1] == "I don't know /nwe. Commands: /new, /help."
    assert world["model"].calls == 0


def test_a_profile_taken_away_after_the_reply_started_reads_nothing(world, monkeypatch):
    """Each run re-checks the profile (check_active), and says nothing about access.

    An admin's role holds daily_summary.read, so only the re-check takes it away.
    """

    from core.application.bitrix_bot.dispatcher import offers_summary

    _summary_portal(world, monkeypatch)
    link(world)
    admin = context_for(world["admin"])
    service = world["runtime"].agent.service(admin, web_session_id=None)
    assert offers_summary(service)
    _set_profile(world, "none")
    world["runtime"].agent.crm_client = lambda: pytest.fail(
        "Bitrix was read after the profile went"
    )
    outcome = asyncio.run(world["bot"].dispatcher.deliver_summary(service, PERSON, {}))
    assert outcome.error_code == "bitrix_bot.summary_unavailable"
    assert world["fake"].texts()[-1] == texts.SUMMARY_FAILED
    assert not offers_summary(world["runtime"].agent.service(admin, web_session_id=None))


def test_an_agent_manager_gets_the_summary_without_sales_or_team_figures(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    _member(world, "agent_manager")
    cycle(world, event("/summary 2026-10-23", author="77"))
    card = next(text for text in world["fake"].texts() if text.startswith("[b]Daily summary"))
    assert "[b]Intakes: 3[/b]" in card
    assert "Sales" not in card and "Anwar" not in card and "Ayaz" not in card
    assert [dialog for dialog, *_ in world["fake"].uploads] == ["77", "77"]


def test_a_summary_asked_in_a_group_arrives_in_the_private_chat(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    link(world)
    cycle(world, event(f"{BOT_MENTION} /summary 2026-10-23", private=False))
    sent = world["fake"].sent
    assert ("chat9", texts.SUMMARY_SENT_PRIVATELY) in sent
    card = next(text for dialog, text in sent if text.startswith("[b]Daily summary"))
    assert next(dialog for dialog, text in sent if text == card) == PERSON
    assert not any(dialog == "chat9" for dialog, *_ in world["fake"].uploads)


def test_group_chat_turns_do_not_get_the_daily_summary_tool_or_skill(world):
    link(world)
    cycle(world, event("Which policy expires soonest?", private=True))
    assert "daily_summary" in world["model"].tools
    assert "daily-summary" in world["model"].instructions

    world["runtime"].agent.crm_client = lambda: pytest.fail(
        "Bitrix was read for a group daily_summary"
    )
    world["model"].tool = "daily_summary"
    world["model"].args = {}
    cycle(world, event(f"{BOT_MENTION} summarize yesterday", private=False))
    assert "daily_summary" not in world["model"].tools
    assert "daily-summary" not in world["model"].instructions
    # Even if a model hallucinates a daily_summary call in a group, it never executes.
    assert inbox_rows(world)[-1][1] == "agent.model_no_answer"


def _morning_bot(world, eastern, hour=8):
    """The bot with its clock at ``eastern`` (a US Eastern wall time in October 2026)."""

    utc = eastern + timedelta(hours=4)  # EDT until Nov 1
    settings = replace(world["settings"], summary_hour=hour)
    return BitrixBot(world["runtime"], settings, world["fake"], owner="t", clock=lambda: utc)


def _set_profile(world, profile):
    from core.application.bitrix_bot.links import set_summary_profile

    with UnitOfWork(world["engine"]) as uow:
        set_summary_profile(uow.session, context_for(world["admin"]), world["admin"], profile)
        uow.commit()


@pytest.mark.parametrize(
    ("eastern", "hour", "due"),
    [
        (datetime(2026, 10, 27, 8, 30), 8, True),  # Tuesday, the hour
        (datetime(2026, 10, 27, 11, 59), 8, True),  # still in the window
        (datetime(2026, 10, 27, 7, 59), 8, False),  # before
        (datetime(2026, 10, 27, 12, 0), 8, False),  # after the window
        (datetime(2026, 10, 31, 9, 0), 8, False),  # Saturday
        (datetime(2026, 10, 27, 9, 0), -1, False),  # turned off
    ],
)
def test_the_morning_post_is_due_on_weekday_mornings_eastern(world, eastern, hour, due):
    assert _morning_bot(world, eastern, hour).morning_due() == (eastern.date() if due else None)


def test_the_morning_post_goes_once_to_the_private_chat_and_retries_a_failure(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    link(world)
    tuesday = datetime(2026, 10, 27, 8, 30)
    bot = _morning_bot(world, tuesday)
    # The default profile never gets the post, admins included.
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0

    _set_profile(world, "full")
    # A send that fails frees the post for the next check.
    real = bot.dispatcher.morning_summary

    async def failing(*args, **kwargs):
        raise BitrixApiError("Bitrix imbot.v2.Chat.Message.send request failed: Timeout")

    bot.dispatcher.morning_summary = failing
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    bot.dispatcher.morning_summary = real

    before = len(world["fake"].sent)
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 1
    cards = [(d, t) for d, t in world["fake"].sent[before:] if t.startswith("[b]Daily summary")]
    # Tuesday's post covers Monday.
    assert cards == [(PERSON, cards[0][1])] and "Mon, Oct 26, 2026" in cards[0][1]
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    assert world["model"].calls == 0


def test_a_morning_summary_that_could_not_be_made_is_tried_again_unannounced(world, monkeypatch):
    from core.application.agent.daily_summary import feature as ds

    _summary_portal(world, monkeypatch)
    link(world)
    _set_profile(world, "full")
    tuesday = datetime(2026, 10, 27, 8, 30)
    bot = _morning_bot(world, tuesday)
    card = ds.format_card

    def broken(data):
        raise RuntimeError("the summary broke")

    # The tool fails (tool_failed), as a database or Bitrix hiccup at the hour would.
    monkeypatch.setattr(ds, "format_card", broken)
    before = len(world["fake"].sent)
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    # Nobody asked for the post, so nobody is told to try again: the next check does.
    assert texts.SUMMARY_FAILED not in [text for _, text in world["fake"].sent[before:]]
    monkeypatch.setattr(ds, "format_card", card)
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 1
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0


def test_morning_post_caps_transient_retries_per_recipient(world, monkeypatch):
    """Transient morning-post failures retry up to SUMMARY_MAX_ATTEMPTS, then stop for the day."""

    from core.application.bitrix_bot.bot import SUMMARY_MAX_ATTEMPTS

    _summary_portal(world, monkeypatch)
    link(world)
    _set_profile(world, "full")
    tuesday = datetime(2026, 10, 27, 8, 30)
    bot = _morning_bot(world, tuesday)
    calls = 0

    async def transient(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise texts.DeliveryError("Bitrix did not take the reply.", code=None)

    bot.dispatcher.morning_summary = transient
    for _ in range(SUMMARY_MAX_ATTEMPTS + 3):
        assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    assert calls == SUMMARY_MAX_ATTEMPTS


def test_morning_post_does_not_retry_deterministic_refusals(world, monkeypatch):
    """Bitrix error-code refusals and deterministic summary tool failures are never retried."""

    _summary_portal(world, monkeypatch)
    link(world)
    _set_profile(world, "full")
    tuesday = datetime(2026, 10, 27, 8, 30)
    wednesday = datetime(2026, 10, 28, 8, 30)
    bot = _morning_bot(world, tuesday)

    # 1. Bitrix refusal with an error code (e.g., CHAT_NOT_FOUND): 1 attempt, no retry.
    calls = 0

    async def refused_chat(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise texts.DeliveryError("Bitrix did not take the reply.", code="CHAT_NOT_FOUND")

    bot.dispatcher.morning_summary = refused_chat
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    assert calls == 1

    # 2. Deterministic tool failure (status attribute, independent of message text): no retry.
    calls = 0

    async def too_large(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise texts.SummaryNotMadeError(
            "Summary exceeded size cap (details here).", status="result_too_large"
        )

    bot.dispatcher.morning_summary = too_large
    assert asyncio.run(bot.post_morning_summaries(wednesday.date())) == 0
    assert asyncio.run(bot.post_morning_summaries(wednesday.date())) == 0
    assert calls == 1

    # 3. deliver_summary(asked=False) populates SummaryNotMadeError.status directly.
    admin = context_for(world["admin"])
    service = world["runtime"].agent.service(admin, web_session_id=None)
    _set_profile(world, "none")
    with pytest.raises(texts.SummaryNotMadeError) as exc_info:
        asyncio.run(bot.dispatcher.deliver_summary(service, PERSON, {}, asked=False))
    assert exc_info.value.status == "unavailable"


def test_no_morning_post_goes_out_while_it_is_turned_off(world, monkeypatch):
    from core.application.bitrix_bot.links import set_summary_post

    _summary_portal(world, monkeypatch)
    link(world)
    _set_profile(world, "full")
    with UnitOfWork(world["engine"]) as uow:
        set_summary_post(uow.session, context_for(world["admin"]), False)
        uow.commit()
    tuesday = datetime(2026, 10, 27, 8, 30)
    bot = _morning_bot(world, tuesday)
    before = len(world["fake"].sent)
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 0
    assert len(world["fake"].sent) == before
    with UnitOfWork(world["engine"]) as uow:
        set_summary_post(uow.session, context_for(world["admin"]), True)
        uow.commit()
    assert asyncio.run(bot.post_morning_summaries(tuesday.date())) == 1


def test_a_monday_post_covers_the_weekend(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    link(world)
    _set_profile(world, "agent_manager")
    monday = datetime(2026, 10, 26, 9, 0)
    bot = _morning_bot(world, monday)
    assert asyncio.run(bot.post_morning_summaries(monday.date())) == 1
    card = next(t for _, t in world["fake"].sent if t.startswith("[b]Daily summary"))
    assert "Fri, Oct 23 to Sun, Oct 25, 2026" in card and "Sales" not in card


@pytest.mark.parametrize(
    ("rest", "expected"),
    [
        (None, {}),
        ("2026-10-23", {"day_from": "2026-10-23", "day_to": "2026-10-23"}),
        ("2026-10-19 2026-10-23", {"day_from": "2026-10-19", "day_to": "2026-10-23"}),
        ("2026-10-19 to 2026-10-23", {"day_from": "2026-10-19", "day_to": "2026-10-23"}),
        ("requests", {"part": "requests"}),
        ("Renewals", {"part": "renewals"}),
        ("sales 2026-10-23", {"part": "intakes", "day_from": "2026-10-23", "day_to": "2026-10-23"}),
        # week: the 7 days ending yesterday (today is Mon Oct 26).
        ("quotes week", {"part": "quotes", "day_from": "2026-10-19", "day_to": "2026-10-25"}),
        ("week requests", {"part": "requests", "day_from": "2026-10-19", "day_to": "2026-10-25"}),
        ("all 2026-10-23", {"day_from": "2026-10-23", "day_to": "2026-10-23"}),
        ("yesterday", None),
        ("requests quotes", None),
        ("week 2026-10-23", None),
        ("2026-10-21 2026-10-22 2026-10-23", None),
    ],
)
def test_summary_takes_a_part_and_one_or_two_dates_or_a_week(rest, expected):
    assert texts.summary_args(rest, date(2026, 10, 26)) == expected


def _menu(world, dialog):
    """The buttons of the last summary menu sent to ``dialog``: (label, what a press sends)."""

    dialog_id, text, _, keyboard = world["fake"].cards[-1]
    assert dialog_id == dialog and text.startswith("[b]Which summary?[/b]")
    return [(button["TEXT"], button["ACTION_VALUE"]) for button in keyboard]


def test_summary_alone_shows_the_buttons_the_person_gets(world):
    world["runtime"].agent.crm_client = lambda: pytest.fail("Bitrix was read for the menu")
    link(world)
    cycle(world, event("/summary"))
    assert _menu(world, PERSON) == [
        ("Full summary", "/summary all"),
        ("Full summary, last 7 days", "/summary week"),
        ("Service requests", "/summary requests"),
        ("Quotes and cancellations", "/summary quotes"),
        ("Intakes and sales", "/summary intakes"),
        ("Renewals", "/summary renewals"),
        ("CCM report", "/summary ccm"),
    ]
    assert world["fake"].cards[-1][3][0]["BG_COLOR_TOKEN"] == "primary"

    # An agent manager's summary has no sales, and the button says so.
    _member(world, "agent_manager")
    cycle(world, event("/summary", author="77"))
    labels = [label for label, _ in _menu(world, "77")]
    assert "Intakes" in labels and "Intakes and sales" not in labels
    # The CCM report is per person: full summaries only.
    assert "CCM report" not in labels
    assert world["model"].calls == 0


def test_summary_buttons_asked_in_a_group_arrive_in_the_private_chat(world):
    link(world)
    cycle(world, event(f"{BOT_MENTION} /summary", private=False))
    assert ("chat9", texts.SUMMARY_MENU_SENT_PRIVATELY) in world["fake"].sent
    assert _menu(world, PERSON)[0] == ("Full summary", "/summary all")
    assert not any(dialog == "chat9" for dialog, *_ in world["fake"].cards)


def test_a_pressed_summary_button_sends_that_summary(world, monkeypatch):
    """A press posts the button's command as the presser, like typing it."""

    _summary_portal(world, monkeypatch)
    link(world)
    cycle(world, event("/summary"))
    sent = dict(_menu(world, PERSON))["Renewals"]
    cycle(world, event(sent))
    assert any(text.startswith("[b]Renewals: as of") for text in world["fake"].texts())


def test_the_ccm_report_answers_full_summaries_and_reads_like_a_typo_to_others(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    link(world)
    cycle(world, event("/summary ccm 2026-10-23"))
    assert any(text.startswith("[b]CCM report: Fri, Oct 23") for text in world["fake"].texts())
    assert [name for _, name, *_ in world["fake"].uploads][-1] == "ccm-2026-10-23.pdf"

    _member(world, "agent_manager")
    cycle(world, event("/summary ccm", author="77"))
    assert world["fake"].texts()[-1] == texts.SUMMARY_USAGE


def test_only_a_summary_profile_gets_buttons():
    assert texts.summary_menu("none") == []
    assert texts.summary_menu("unknown") == []
    assert len(texts.summary_menu("full")) == len(texts.SUMMARY_MENU)


def test_a_summary_part_sends_only_that_part(world, monkeypatch):
    _summary_portal(world, monkeypatch)
    link(world)
    cycle(world, event("/summary requests 2026-10-23"))
    card = next(t for t in world["fake"].texts() if t.startswith("[b]Service requests"))
    assert "Fri, Oct 23, 2026" in card and "Open now: 4" in card
    assert card.count("Service requests") == 1
    for other in ("Intakes", "Quoted", "Renewals", "COIs issued"):
        assert other not in card, other
    names = [name for _, name, *_ in world["fake"].uploads]
    assert names == ["requests-2026-10-23.png", "requests-2026-10-23.pdf"]
    assert world["model"].calls == 0


def test_unlinked_people_can_link_without_the_slash(world):
    with UnitOfWork(world["engine"]) as uow:
        code, _ = create_link_code(uow.session, context_for(world["admin"]))
        uow.commit()
    cycle(world, event(f"link {code}"))
    assert world["fake"].texts()[-1] == texts.LINKED


def test_an_idle_conversation_is_not_continued(world):
    link(world)
    cycle(world, event("first"))
    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotConversation).one()
        row.last_message_at = datetime.utcnow() - timedelta(hours=9)
        uow.commit()
    cycle(world, event("later"))
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentSession).count() == 2


def test_a_lost_reply_is_resent_without_running_the_model_again(world):
    link(world)
    world["fake"].fail_sends = 1
    cycle(world, event("Which policy expires soonest?"))
    calls = world["model"].calls
    assert inbox_rows(world)[-1][0] == "processing"
    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).filter_by(status="processing").one()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    assert world["model"].calls == calls
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")
    assert inbox_rows(world)[-1][0] == "answered"
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentRun).count() == 1


def test_resent_reply_includes_confirmation_cards_and_tni_ops_footer(world):
    link(world)
    _coi_ready(world)
    world["fake"].fail_sends = 1
    cycle(world, event("COI for Rebber to HH Express"))
    calls = world["model"].calls
    assert not world["fake"].cards
    assert inbox_rows(world)[-1][0] == "processing"

    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    assert world["model"].calls == calls
    assert len(world["fake"].cards) == 1
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    cycle(world, event(pressed))
    assert len(world["fake"].uploads) == 1 and world["fake"].uploads[-1][0] == PERSON

    # Non-confirmable actions also keep their TNI Ops confirmation footer on resend.
    world["model"].tool = "letter_cancellation_prepare"
    world["model"].args = {"policy_id": _policy_id(world)}
    world["model"].answer = "I prepared the cancellation request."
    world["fake"].fail_sends = 1
    cycle(world, event("/new Cancellation request for Rebber"))
    assert inbox_rows(world)[-1][0] == "processing"
    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    assert (
        world["fake"]
        .texts()[-1]
        .endswith("Only TNI Ops users can do this: confirm it in TNI Ops within 10 minutes.")
    )


def test_a_replaced_card_in_the_same_turn_is_not_sent_to_bitrix(world):
    link(world)
    _coi_ready(world)
    policy_id = _policy_id(world)
    step = [0]

    async def prepare_twice(messages, info):
        step[0] += 1
        if step[0] == 1:
            yield {
                0: DeltaToolCall(
                    name="coi_prepare",
                    json_args=json.dumps({"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}),
                )
            }
            return
        if step[0] == 2:
            yield {
                0: DeltaToolCall(
                    name="coi_prepare",
                    json_args=json.dumps(
                        {
                            "policy_id": policy_id,
                            "holder_name": "HH EXPRESS INC",
                            "coi_type": "Certificate Holder",
                        }
                    ),
                )
            }
            return
        yield "Replaced the first card with the updated one."

    world["runtime"].agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=prepare_twice)
    )
    cycle(world, event("COI for Rebber to HH Express"))
    assert len(world["fake"].cards) == 1
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    with UnitOfWork(world["engine"]) as uow:
        actions = (
            uow.session.query(AgentAction).order_by(AgentAction.created_at, AgentAction.id).all()
        )
        assert [a.status for a in actions] == ["cancelled", "pending"]
        assert pressed == f"Generate COI #{texts.card_number(actions[1].id)}"
    cycle(world, event(pressed))
    assert len(world["fake"].uploads) == 1


def test_chat_user_can_update_a_holder_address_with_a_bitrix_button(world):
    from core.database import AuditEvent, CoiHolder

    _member(world, bitrix_user_id="77")
    _coi_ready(world)
    world["model"].tool = "coi_holder_update"
    world["model"].args = {
        "name": "HH EXPRESS INC",
        "address": "100 New Dock Rd",
        "city": "Nashville",
        "state": "TN",
        "zip": "37201",
    }
    world["model"].answer = "The holder address update card is below."
    cycle(
        world,
        event("Update HH Express address to 100 New Dock Rd, Nashville TN 37201", author="77"),
    )
    assert "Only TNI Ops users" not in world["fake"].texts()[-1]
    dialog, text, attach, keyboard = world["fake"].cards[-1]
    assert dialog == "77" and "Change this certificate holder's address?" in text
    grid = {row["NAME"]: row["VALUE"] for row in attach["BLOCKS"][0]["GRID"]}
    assert grid["Name"] == "HH EXPRESS INC"
    assert "Chattanooga" in grid["Current address"]
    assert "100 New Dock Rd" in grid["New address"]
    assert (keyboard[0]["TEXT"], keyboard[0]["ACTION"]) == ("Update holder", "SEND")
    pressed = keyboard[0]["ACTION_VALUE"]
    assert re.fullmatch(r"Update holder #\d{4}", pressed)

    # Another user cannot confirm it.
    link(world)
    cycle(world, event(pressed))
    assert world["fake"].texts()[-1] == texts.NOT_YOURS

    # The chat user presses it and the holder address updates and is audited.
    cycle(world, event(pressed, author="77"))
    assert "Updated [b]HH EXPRESS INC[/b]" in world["fake"].texts()[-1]
    with UnitOfWork(world["engine"]) as uow:
        holder = uow.session.query(CoiHolder).filter_by(name_key="hh express inc").one()
        assert (holder.address, holder.city, holder.state, holder.zip) == (
            "100 New Dock Rd",
            "Nashville",
            "TN",
            "37201",
        )
        assert uow.session.query(AuditEvent).filter_by(action="coi.holder_updated").count() == 1
    cycle(world, event(pressed, author="77"))
    assert world["fake"].texts()[-1] == texts.ALREADY_PRESSED


def test_a_chat_bitrix_refuses_fails_at_once_and_does_not_hold_up_the_private_chat(world):
    link(world)
    world["fake"].refusing.add("chat9")
    cycle(world, event(kind="join", private=False))
    assert inbox_rows(world)[-1][:2] == ("failed", "bitrix_bot.undeliverable")
    cycle(world, event("Which policy expires soonest?", private=True))
    assert inbox_rows(world)[-1][0] == "answered"
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")


def test_the_same_event_delivered_twice_is_answered_once(world):
    link(world)
    repeated = event("Which policy expires soonest?")
    world["fake"].batches.append([repeated])
    world["fake"].batches.append([repeated])
    cycle(world)
    cycle(world)
    answers = [text for text in world["fake"].texts() if text.startswith("Found")]
    assert len(answers) == 1


BOT_MENTION = "[USER=676]TNI Assistant[/USER]"


def test_a_group_gets_a_welcome_and_people_not_listed_are_refused(world):
    cycle(world, event(kind="join", private=False))
    assert world["fake"].sent[-1] == ("chat9", texts.GROUP_WELCOME)
    question = event(f"{BOT_MENTION} hello", private=False)
    cycle(world, question)
    assert world["fake"].sent[-1] == ("chat9", texts.GROUP_NOT_LISTED)
    assert world["fake"].replies[-1] == int(question.message_id)
    assert world["fake"].left == []
    assert world["model"].calls == 0


def test_a_listed_person_tagging_the_bot_in_a_group_gets_an_answer_there(world):
    link(world)
    cycle(world, event("private question"))
    question = event(f"{BOT_MENTION} Which policy expires soonest?", private=False)
    cycle(world, question)
    assert world["fake"].sent[-1][0] == "chat9"
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")
    assert world["fake"].replies[-1] == int(question.message_id)
    with UnitOfWork(world["engine"]) as uow:
        # The group has its own conversation, apart from the one-on-one chat.
        dialogs = {row.dialog_id for row in uow.session.query(BitrixBotConversation)}
        assert dialogs == {PERSON, "chat9"}
        assert uow.session.query(AgentSession).count() == 2


def test_link_codes_are_never_used_in_a_group(world):
    with UnitOfWork(world["engine"]) as uow:
        code, _ = create_link_code(uow.session, context_for(world["admin"]))
        uow.commit()
    cycle(world, event(f"{BOT_MENTION} /link {code}", private=False))
    assert world["fake"].texts()[-1] == texts.GROUP_CODE_CANCELLED
    # Anyone in the group saw the code, so it no longer links anyone.
    cycle(world, event(f"/link {code}"))
    assert world["fake"].texts()[-1].startswith("That code isn't valid")
    cycle(world, event(f"{BOT_MENTION} /link ABCD-2345", private=False))
    assert world["fake"].texts()[-1] == texts.GROUP_NO_LINK


def test_a_code_pasted_anywhere_in_a_group_message_is_cancelled(world):
    with UnitOfWork(world["engine"]) as uow:
        code, _ = create_link_code(uow.session, context_for(world["admin"]))
        uow.commit()
    pasted = code.replace("-", " ").lower()
    cycle(world, event(f"{BOT_MENTION} is this right? {pasted} thanks", private=False))
    assert world["fake"].texts()[-1] == texts.GROUP_CODE_CANCELLED
    cycle(world, event(f"/link {code}"))
    assert world["fake"].texts()[-1].startswith("That code isn't valid")

    # Codes split with extra hyphens or spaces in a group are cancelled too.
    for transform in (
        lambda raw: "-".join(raw[i : i + 2] for i in range(0, 8, 2)),
        lambda raw: f"{raw[:4]}  {raw[4:]}",
    ):
        with UnitOfWork(world["engine"]) as uow:
            code, _ = create_link_code(uow.session, context_for(world["admin"]))
            uow.commit()
        odd = transform(code.replace("-", ""))
        cycle(world, event(f"{BOT_MENTION} try {odd}", private=False))
        assert world["fake"].texts()[-1] == texts.GROUP_CODE_CANCELLED
        cycle(world, event(f"/link {code}"))
        assert world["fake"].texts()[-1].startswith("That code isn't valid")


def test_mentions_are_removed_from_the_question():
    assert texts.strip_mentions(f"{BOT_MENTION} hi [USER=5]Ali Veli[/USER]", 676) == "hi Ali Veli"


def test_opening_a_chat_gets_a_welcome(world):
    cycle(world, event(kind="join"))
    assert "Ask a TNI Ops admin to add you" in world["fake"].texts()[-1]
    link(world)
    cycle(world, event(kind="join"))
    assert world["fake"].texts()[-1] == texts.WELCOME_LINKED


def test_non_staff_messages_are_not_stored(world):
    cycle(world, event(accepted=False))
    assert world["fake"].sent == []
    assert inbox_rows(world) == []


def test_old_messages_get_a_missed_note(world):
    link(world)
    cycle(world, event(sent_at=datetime.utcnow() - timedelta(hours=2)))
    assert world["fake"].texts()[-1] == texts.MISSED
    assert world["model"].calls == 0


def test_operators_are_refused_even_when_linked(world):
    link(world)
    with UnitOfWork(world["engine"]) as uow:
        from core.database import AppUser

        uow.session.get(AppUser, world["admin"]).role = "operator"
        uow.commit()
    cycle(world, event())
    assert world["fake"].texts()[-1] == texts.NOT_ALLOWED
    assert world["model"].calls == 0


def test_unlinking_during_a_reply_stops_it(world):
    link(world)

    def unlink_now():
        with UnitOfWork(world["engine"]) as uow:
            uow.session.query(BitrixBotLink).update({"bitrix_user_id": None})
            uow.commit()

    world["model"].before = unlink_now
    cycle(world, event())
    assert world["fake"].texts()[-1] == texts.NOT_ALLOWED
    assert not any(text.startswith("Found") for text in world["fake"].texts())


def test_wrong_codes_lock_after_five_tries(world):
    for _ in range(5):
        cycle(world, event("/link ZZZZ-ZZZZ"))
        assert world["fake"].texts()[-1].startswith("That code isn't valid")
    cycle(world, event("/link ZZZZ-ZZZZ"))
    assert world["fake"].texts()[-1] == texts.TOO_MANY_LINK_ATTEMPTS


def _policy_id(world, number="9300217157"):
    from core.database import Policy

    with UnitOfWork(world["engine"]) as uow:
        return uow.session.query(Policy).filter_by(policy_number=number).one().id


def test_actions_without_a_button_are_for_tni_ops_users_only(world):
    link(world)
    world["model"].tool = "letter_cancellation_prepare"
    world["model"].args = {"policy_id": _policy_id(world)}
    world["model"].answer = "I prepared the cancellation request."
    cycle(world, event("Cancellation request for Rebber"))
    reply = world["fake"].texts()[-1]
    assert reply.endswith(
        "Only TNI Ops users can do this: confirm it in TNI Ops within 10 minutes."
    )
    assert ORIGIN not in reply
    assert not world["fake"].cards


def reports_on(world, mode="inline"):
    """Report jobs run outside the bot process ("celery") or, in development, inline."""

    world["bot"].dispatcher.settings = replace(world["settings"], report_jobs=mode)


def _report_ready(world):
    world["model"].tool = "report_prepare"
    world["model"].args = {"kind": "expiring_policies", "days": 60}
    world["model"].answer = "The report card is below."


class HeldJobs:
    """Stands in for Celery: takes jobs and runs none of them."""

    def __init__(self):
        self.jobs: list[str] = []

    def dispatch(self, job_uuid):
        self.jobs.append(job_uuid)
        return True


def _use_luna(world):
    from core.application.agent.settings import AgentSettings

    runtime = world["runtime"]
    runtime.settings = replace(runtime.settings, openai_api_key="offline")
    runtime.agent.settings = AgentSettings.from_env(
        {"AGENT_ENABLED": "true", "AGENT_REASONING_EFFORT": "medium"}
    )
    runtime.agent.runtime_factory = None


@pytest.mark.parametrize("old_model", ["claude-haiku-5-5", "gpt-6-luna"])
def test_luna_rolls_over_legacy_bitrix_history_and_confirms_report_once(
    world, monkeypatch, old_model
):
    from core.application.bitrix_bot.status import COMPOSING_STATUS
    from tests.agent_responses import mark_anthropic_history, mock_responses

    link(world)
    reports_on(world)
    clock = iter(range(100, 500, 4))
    world["bot"].dispatcher.monotonic = lambda: next(clock)
    cycle(world, event("Old thread"))
    with UnitOfWork(world["engine"]) as uow:
        old = uow.session.query(AgentRun).one()
        old_id = old.session_id
        mark_anthropic_history(uow.session, old, model=old_model)
        uow.commit()

    _use_luna(world)
    args = dict.fromkeys(
        world["runtime"].agent.registry().get("report_prepare").input_model.model_fields
    )
    args.update(kind="expiring_policies", days=60)
    sent = mock_responses(monkeypatch, ("report_prepare", args), "The report card is below.")
    fake = world["fake"]
    fake.status_calls.clear()
    cycle(world, event("Prepare an expiring policies report"))
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert all("toolu_old" not in json.dumps(body["input"]) for _, body in sent)
    assert len(sent) == 4 and sent[-1][1]["reasoning"]["effort"] == "medium"
    assert any(code == COMPOSING_STATUS for _, code, _ in fake.status_calls)
    with UnitOfWork(world["engine"]) as uow:
        current = uow.session.query(BitrixBotConversation).one().agent_session_id
        assert current != old_id
        assert uow.session.get(AgentSession, current).model == "gpt-6-luna"
        assert uow.session.get(AgentSession, old_id).model == old_model
        assert uow.session.query(AgentAction).one().status == "pending"
    press = fake.cards[-1][3][0]["ACTION_VALUE"]
    cycle(world, event(press))
    cycle(world, event(press))
    assert len(fake.uploads) == 1 and fake.uploads[0][1].endswith(".xlsx")
    assert fake.texts()[-1] == texts.ALREADY_PRESSED
    assert len(sent) == 4


@pytest.mark.parametrize(
    "replies, code",
    [
        ((429, 429), "agent.provider_busy"),
        ((503, "Recovered."), None),
        ((401,), "agent.provider_unconfigured"),
        ((403,), "agent.provider_unconfigured"),
        ((TimeoutError,), "agent.provider_timeout"),
    ],
)
def test_luna_bot_handles_provider_failures_without_exposing_details(
    world, monkeypatch, replies, code
):
    from integrations.agent import pydantic_runtime
    from tests.agent_responses import mock_responses

    link(world)
    _use_luna(world)
    monkeypatch.setattr(pydantic_runtime, "RETRY_DELAY_SECONDS", 0)
    sent = mock_responses(monkeypatch, *replies)
    cycle(world, event())
    assert inbox_rows(world)[-1][:3] == ("answered", code, None)
    assert world["fake"].texts()[-1] == (texts.RUN_FAILURES[code] if code else "Recovered.")
    assert len([path for path, _ in sent if path == "/v1/responses"]) == len(replies)


def test_a_report_is_confirmed_with_a_button_and_arrives_as_a_file(world):
    link(world)
    reports_on(world)
    _report_ready(world)
    cycle(world, event("Report of policies expiring in 60 days"))
    assert "TNI Ops" not in world["fake"].texts()[-1]
    _, text, attach, keyboard = world["fake"].cards[-1]
    grid = {row["NAME"]: row["VALUE"] for row in attach["BLOCKS"][0]["GRID"]}
    assert grid["Report"] and grid["Format"] == "XLSX"
    pressed = keyboard[0]["ACTION_VALUE"]
    assert re.fullmatch(r"Create report #\d{4}", pressed)
    assert pressed[-4:] in text

    cycle(world, event(pressed))
    assert texts.REPORT_STARTED in world["fake"].texts()
    dialog, name, content, message = world["fake"].uploads[-1]
    assert dialog == PERSON and name.endswith(".xlsx") and content.startswith(b"PK")
    assert message == "Here is your report."
    assert world["model"].calls == 2  # the press never reached the model


def test_reports_have_no_button_while_they_would_run_in_the_bot_process(world):
    from core.database import Job

    link(world)
    _report_ready(world)
    cycle(world, event("Report of policies expiring in 60 days"))
    assert not world["fake"].cards
    assert "confirm it in TNI Ops" in world["fake"].texts()[-1]
    # Typing a button's words does not confirm one either.
    cycle(world, event("Create report #1234"))
    assert world["fake"].texts()[-1] == texts.BUTTON_GONE
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 0


def test_the_bot_dispatches_reports_the_way_the_web_service_does(world, monkeypatch):
    from core.application.job_dispatch import CeleryJobDispatcher, InlineJobDispatcher
    from worker.bitrix_bot import configure_job_dispatch

    def mode(**env):
        return BitrixBotSettings.from_env(env).report_jobs

    assert mode(WEB_REPORT_JOBS_CELERY="true") == "celery"
    assert mode(WEB_REPORT_JOBS_INLINE="true") == "inline"
    assert mode(WEB_REPORT_JOBS_INLINE="true", APP_ENV="production") == ""
    assert mode() == ""

    # Recorded so the value configure_job_dispatch sets is undone after the test.
    monkeypatch.setenv("WEB_REPORT_JOBS_DISPATCH", "")
    runtime = AppRuntime(engine=world["engine"])
    configure_job_dispatch(BitrixBotSettings.from_env({}))
    assert isinstance(runtime.job_dispatcher(), InlineJobDispatcher)  # but no report button
    configure_job_dispatch(BitrixBotSettings.from_env({"WEB_REPORT_JOBS_CELERY": "true"}))
    assert isinstance(runtime.job_dispatcher(), CeleryJobDispatcher)


def test_a_report_pressed_in_a_group_goes_to_the_private_chat(world):
    link(world)
    reports_on(world)
    _report_ready(world)
    cycle(world, event(f"{BOT_MENTION} Report of policies expiring in 60 days", private=False))
    dialog, _, _, keyboard = world["fake"].cards[-1]
    assert dialog == "chat9"
    cycle(world, event(keyboard[0]["ACTION_VALUE"], private=False))
    assert ("chat9", texts.REPORT_PRIVATE) in world["fake"].sent
    assert (PERSON, texts.REPORT_STARTED) in world["fake"].sent
    assert [upload[0] for upload in world["fake"].uploads] == [PERSON]
    assert texts.SORRY not in world["fake"].texts()


def test_a_report_too_large_for_bitrix_is_left_in_tni_ops(world, monkeypatch):
    from core.database import AuditEvent

    monkeypatch.setattr(texts, "MAX_UPLOAD_BYTES", 10)
    link(world)
    reports_on(world)
    _report_ready(world)
    cycle(world, event("Report of policies expiring in 60 days"))
    cycle(world, event(world["fake"].cards[-1][3][0]["ACTION_VALUE"]))
    assert world["fake"].texts()[-1] == texts.REPORT_TOO_LARGE
    assert not world["fake"].uploads
    with UnitOfWork(world["engine"]) as uow:
        downloads = uow.session.query(AuditEvent).filter_by(
            action="database.report_artifact_downloaded"
        )
        assert downloads.count() == 0


def test_a_slow_report_keeps_its_inbox_row_until_it_says_so(world):
    from core.application.bitrix_bot import inbox

    link(world)
    reports_on(world, "celery")
    held = HeldJobs()
    world["runtime"]._job_dispatcher = held
    _report_ready(world)
    cycle(world, event("Report of policies expiring in 60 days"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    # A clock that the report wait moves: each poll sleeps, and the bot's
    # lease recovery runs as it would between polls.
    dispatcher = world["bot"].dispatcher
    start, elapsed, statuses = datetime.utcnow(), [0.0], []
    dispatcher.monotonic = lambda: elapsed[0]
    dispatcher.clock = lambda: start + timedelta(seconds=elapsed[0])

    async def sleep(seconds):
        elapsed[0] += seconds
        with UnitOfWork(world["engine"]) as uow:
            inbox.recover(uow.session, tenant_id=1, now=dispatcher.clock())
            row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
            statuses.append(row.status)
            uow.commit()

    dispatcher.sleep = sleep
    cycle(world, event(pressed))
    assert len(held.jobs) == 1  # sent to the workers, not run here
    assert elapsed[0] > texts.REPORT_WAIT_SECONDS > inbox.ROW_LEASE_SECONDS
    assert set(statuses) == {"processing"}
    assert world["fake"].texts()[-1] == texts.REPORT_SLOW
    assert not world["fake"].uploads
    assert inbox_rows(world)[-1][:2] == ("answered", None)


def test_the_assistant_turned_off_is_said_plainly(world, monkeypatch):
    link(world)
    monkeypatch.setenv("AGENT_ENABLED", "false")
    cycle(world, event())
    assert world["fake"].texts()[-1] == texts.TURNED_OFF


def test_a_declined_request_is_said_plainly(world):
    from pydantic_ai.exceptions import ContentFilterError

    def refuse():
        raise ContentFilterError("Content filter triggered.")

    link(world)
    world["model"].before = refuse
    cycle(world, event())
    assert world["fake"].texts()[-1] == texts.RUN_FAILURES["agent.provider_refusal"]
    status, code, _, _ = inbox_rows(world)[-1]
    assert (status, code) == ("answered", "agent.provider_refusal")


def test_a_step_limit_failure_suggests_fewer_items_at_a_time(world):
    from pydantic_ai.exceptions import UsageLimitExceeded

    def hit_limit():
        raise UsageLimitExceeded("Exceeded request limit")

    link(world)
    world["model"].before = hit_limit
    cycle(world, event())
    reply = world["fake"].texts()[-1]
    assert reply == texts.RUN_FAILURES["agent.budget_exceeded"]
    assert "lookup steps" in reply and "fewer items" in reply
    status, code, _, _ = inbox_rows(world)[-1]
    assert (status, code) == ("answered", "agent.budget_exceeded")


def test_only_one_process_polls_and_offsets_move_with_the_inbox(world):
    cycle(world, event())
    other = BitrixBot(world["runtime"], world["settings"], world["fake"], owner="second-process")
    assert asyncio.run(other.poll_once()).held is False
    cycle(world)
    assert world["fake"].offsets[0] is None
    assert world["fake"].offsets[-1] == 101
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(BitrixBotState).one().next_offset == "101"


def test_bitrix_only_people_get_answers_without_links_into_the_app(world):
    from core.application.bitrix_bot.links import add_chat_member

    with UnitOfWork(world["engine"]) as uow:
        add_chat_member(
            uow.session, context_for(world["admin"]), bitrix_user_id="77", name="Ayse Agent"
        )
        uow.commit()
    cycle(world, event("Which policy expires soonest?", author="77"))
    reply = world["fake"].texts()[-1]
    assert reply.startswith("Found [b]9300217157[/b].")
    assert ORIGIN not in reply
    with UnitOfWork(world["engine"]) as uow:
        conversation = uow.session.query(AgentSession).one()
        assert conversation.user_id != world["admin"]


def _coi_ready(world):
    """A holder in the library, and the model preparing a COI for the Rebber auto policy."""

    from core.database import CoiHolder, Policy
    from tests.baseline_fixtures import seed_policy_master_term_and_baseline

    with UnitOfWork(world["engine"]) as uow:
        uow.session.add(
            CoiHolder(
                tenant_id=1,
                name_key="hh express inc",
                name="HH EXPRESS INC",
                address="6741 Ringgold Rd, Ste C",
                city="Chattanooga",
                state="TN",
                zip="37412",
                email="",
            )
        )
        policy = uow.session.query(Policy).filter_by(policy_number="9300217157").one()
        policy_id = policy.id
        # Recording a delivered certificate needs the policy's term and latest revision.
        seed_policy_master_term_and_baseline(uow.session, policy)
        uow.commit()
    world["model"].tool = "coi_prepare"
    world["model"].args = {"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}
    world["model"].answer = "Prepared the certificate."


def test_a_coi_is_confirmed_with_a_button_and_arrives_as_a_pdf(world):
    from core.application.bitrix_bot.links import add_chat_member
    from core.database import DocumentIssuance, Job

    with UnitOfWork(world["engine"]) as uow:
        add_chat_member(
            uow.session, context_for(world["admin"]), bitrix_user_id="77", name="Ayse Agent"
        )
        uow.commit()
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express", author="77"))
    assert world["fake"].texts()[-1].startswith("Prepared the certificate.")
    assert "I prepared" not in world["fake"].texts()[-1]
    dialog, text, attach, keyboard = world["fake"].cards[-1]
    assert dialog == "77" and "Generate this certificate?" in text
    grid = {row["NAME"]: row["VALUE"] for row in attach["BLOCKS"][0]["GRID"]}
    # Every field TNI Ops shows: a chat user confirms from this card alone.
    assert list(grid)[:7] == [
        "Policy",
        "Carrier",
        "Type",
        "Holder",
        "Vehicles",
        "Coverages",
        "Wording",
    ]
    assert grid["Policy"].startswith("9300217157") and "Chattanooga" in grid["Holder"]
    assert grid["Vehicles"] == "All 1 on the policy (none selected)"
    assert grid["Wording"] == "Standard"
    button = keyboard[0]
    # The portal does not deliver command-button presses, so the button sends its
    # words and the card number, which the card shows too.
    assert (button["TEXT"], button["ACTION"]) == ("Generate COI", "SEND")
    pressed = button["ACTION_VALUE"]
    assert re.fullmatch(r"Generate COI #\d{4}", pressed)
    assert pressed.removeprefix("Generate COI ") in text
    assert "BLOCK" not in button

    # Someone else pressing it, linked or not, gets nothing.
    link(world)
    cycle(world, event(pressed))
    assert world["fake"].texts()[-1] == texts.NOT_YOURS
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 0

    cycle(world, event(pressed, author="77"))
    dialog, name, content, message = world["fake"].uploads[-1]
    assert dialog == "77" and name.endswith(".pdf") and content.startswith(b"%PDF")
    assert message == "Here is your COI."
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 1
        channels = {row.delivery_channel for row in uow.session.query(DocumentIssuance)}
        assert channels == {"bitrix_upload"}
    # A second press does not generate again.
    cycle(world, event(pressed, author="77"))
    assert world["fake"].texts()[-1] == texts.ALREADY_PRESSED
    assert len(world["fake"].uploads) == 1
    assert world["model"].calls == 2  # the confirmations never reached the model


def test_a_coi_card_names_the_vehicles_it_is_for(world):
    from core.database import Vehicle

    link(world)
    _coi_ready(world)
    with UnitOfWork(world["engine"]) as uow:
        truck = uow.session.query(Vehicle).filter_by(vin="1FUJHHDR0LLLH1234").one().id
    world["model"].args = {**world["model"].args, "vehicle_ids": [truck]}
    cycle(world, event("COI for Rebber to HH Express, the Cascadia only"))
    attach = world["fake"].cards[-1][2]
    grid = {row["NAME"]: row["VALUE"] for row in attach["BLOCKS"][0]["GRID"]}
    assert grid["Vehicles"].startswith("2020 Freightliner Cascadia (VIN ")
    assert "1FUJHHDR0LLLH1234" not in grid["Vehicles"]


def test_card_values_are_clipped_and_empty_ones_left_out():
    summary = {
        "fields": [
            {"label": "Holder", "value": "x" * 700},
            {"label": "Description", "value": "y" * 2500, "long": True},
            {"label": "Coverages", "value": ""},
        ],
        "note": "Check the holder's ZIP.",
    }
    grid = texts.card_grid(summary)
    assert [row["NAME"] for row in grid] == ["Holder", "Description", "Note"]
    assert len(grid[0]["VALUE"]) == texts.CARD_VALUE_CHARS and grid[0]["VALUE"].endswith("…")
    assert len(grid[1]["VALUE"]) == texts.CARD_LONG_VALUE_CHARS
    assert grid[2]["VALUE"] == "Check the holder's ZIP."


def test_a_press_whose_file_bitrix_refused_sends_it_when_retried(world):
    from core.database import AuditEvent, DocumentIssuance, Job

    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    world["fake"].fail_uploads = 1
    cycle(world, event(pressed))
    assert not world["fake"].uploads
    assert inbox_rows(world)[-1][0] == "processing"  # retried once its lease expires
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(DocumentIssuance).count() == 0
        assert uow.session.query(AuditEvent).filter_by(action="coi.downloaded").count() == 0

    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    dialog, name, _, _ = world["fake"].uploads[-1]
    assert dialog == PERSON and name.endswith(".pdf")
    assert texts.ALREADY_PRESSED not in world["fake"].texts()
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 1  # sent again, not generated again
        assert uow.session.query(DocumentIssuance).count() == 1
        assert uow.session.query(AuditEvent).filter_by(action="coi.downloaded").count() == 1


def test_coi_and_report_uploads_keep_storage_and_upload_outside_db_transactions(world, monkeypatch):
    from contextlib import contextmanager

    from core.database import AuditEvent, DocumentIssuance

    open_uows = [0]
    real_uow = world["runtime"].unit_of_work

    @contextmanager
    def tracked_uow():
        open_uows[0] += 1
        try:
            with real_uow() as uow:
                yield uow
        finally:
            open_uows[0] -= 1

    monkeypatch.setattr(world["runtime"], "unit_of_work", tracked_uow)

    store = world["runtime"].artifact_store()
    real_get = store.get
    observed_get_uows: list[int] = []

    def tracked_get(key):
        observed_get_uows.append(open_uows[0])
        return real_get(key)

    monkeypatch.setattr(store, "get", tracked_get)

    real_upload = world["fake"].upload_file
    observed_upload_uows: list[int] = []

    def tracked_upload(dialog_id, name, content, *, message=""):
        observed_upload_uows.append(open_uows[0])
        return real_upload(dialog_id, name, content, message=message)

    monkeypatch.setattr(world["fake"], "upload_file", tracked_upload)

    # COI: permanent upload refusal records no issuance; normal upload keeps DB closed during I/O.
    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    def refuse_upload(dialog_id, name, content, *, message=""):
        observed_upload_uows.append(open_uows[0])
        raise BitrixApiError("Chat not found", code="CHAT_NOT_FOUND")

    monkeypatch.setattr(world["fake"], "upload_file", refuse_upload)
    cycle(world, event(pressed))
    assert inbox_rows(world)[-1][:2] == ("failed", "bitrix_bot.undeliverable")
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(DocumentIssuance).count() == 0

    # Report: transient failure records no download audit; retry records exactly once, outside UOW.
    monkeypatch.setattr(world["fake"], "upload_file", tracked_upload)
    reports_on(world)
    _report_ready(world)
    cycle(world, event("/new Report of policies expiring in 60 days"))
    report_press = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    world["fake"].fail_uploads = 1
    cycle(world, event(report_press))
    assert inbox_rows(world)[-1][0] == "processing"
    with UnitOfWork(world["engine"]) as uow:
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="database.report_artifact_downloaded")
            .count()
            == 0
        )

    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    with UnitOfWork(world["engine"]) as uow:
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="database.report_artifact_downloaded")
            .count()
            == 1
        )
    assert observed_get_uows and all(count == 0 for count in observed_get_uows)
    assert observed_upload_uows and all(count == 0 for count in observed_upload_uows)


def test_a_failed_record_step_after_upload_retries_and_records_once(world, monkeypatch):
    from core.application.coi_composition import CoiCompositionService
    from core.audit import AuditService
    from core.database import AuditEvent, DocumentIssuance, Job

    sleeps: list[float] = []

    async def fast_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    world["bot"].dispatcher.sleep = fast_sleep

    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    real_record_download = CoiCompositionService.record_download
    coi_failures = [1]

    def flaky_record_download(self, *args, **kwargs):
        if coi_failures[0]:
            coi_failures[0] -= 1
            raise RuntimeError("transient db error")
        return real_record_download(self, *args, **kwargs)

    monkeypatch.setattr(CoiCompositionService, "record_download", flaky_record_download)
    cycle(world, event(pressed))
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert len(world["fake"].uploads) == 1
    assert sleeps == [texts.RECORD_RETRY_DELAYS[0]]
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 1
        assert uow.session.query(DocumentIssuance).count() == 1
        assert uow.session.query(AuditEvent).filter_by(action="coi.downloaded").count() == 1

    # Same in-place retry when recording the report download audit fails transiently after upload.
    sleeps.clear()
    reports_on(world)
    _report_ready(world)
    cycle(world, event("/new Report of policies expiring in 60 days"))
    report_press = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    real_audit_record = AuditService.record
    report_failures = [1]

    def flaky_audit_record(self, action, *args, **kwargs):
        if action == "database.report_artifact_downloaded" and report_failures[0]:
            report_failures[0] -= 1
            raise RuntimeError("transient db error")
        return real_audit_record(self, action, *args, **kwargs)

    monkeypatch.setattr(AuditService, "record", flaky_audit_record)
    cycle(world, event(report_press))
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert len(world["fake"].uploads) == 2
    assert sleeps == [texts.RECORD_RETRY_DELAYS[0]]
    with UnitOfWork(world["engine"]) as uow:
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="database.report_artifact_downloaded")
            .count()
            == 1
        )


def test_a_persistently_failing_record_step_logs_and_uploads_only_once(world, monkeypatch, caplog):
    import logging

    from core.application.coi_composition import CoiCompositionService
    from core.application.errors import ResourceNotFoundError
    from core.audit import AuditService
    from core.database import AuditEvent, DocumentIssuance

    sleeps: list[float] = []

    async def fast_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    world["bot"].dispatcher.sleep = fast_sleep
    caplog.set_level(logging.ERROR, logger="core.application.bitrix_bot.dispatcher")

    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    coi_attempts = [0]

    def always_fail_coi(self, *args, **kwargs):
        coi_attempts[0] += 1
        raise RuntimeError("db down for 9300217157")

    monkeypatch.setattr(CoiCompositionService, "record_download", always_fail_coi)
    cycle(world, event(pressed))
    assert len(world["fake"].uploads) == 1
    assert coi_attempts[0] == 1 + len(texts.RECORD_RETRY_DELAYS)
    assert sleeps == list(texts.RECORD_RETRY_DELAYS)
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert "bitrix bot could not record COI delivery: RuntimeError" in caplog.text
    assert "9300217157" not in caplog.text
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(DocumentIssuance).count() == 0

    # Deterministic ApplicationError fails on the first attempt without sleeping or re-uploading.
    sleeps.clear()
    caplog.clear()
    cycle(world, event("/new COI for Rebber to HH Express"))
    pressed_app_err = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    app_err_attempts = [0]

    def app_error_coi(self, *args, **kwargs):
        app_err_attempts[0] += 1
        raise ResourceNotFoundError("missing 9300217157")

    monkeypatch.setattr(CoiCompositionService, "record_download", app_error_coi)
    cycle(world, event(pressed_app_err))
    assert len(world["fake"].uploads) == 2
    assert app_err_attempts[0] == 1
    assert sleeps == []
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert "bitrix bot could not record COI delivery: ResourceNotFoundError" in caplog.text
    assert "9300217157" not in caplog.text

    # Same single-upload + log behavior when recording the report download audit keeps failing.
    sleeps.clear()
    caplog.clear()
    reports_on(world)
    _report_ready(world)
    cycle(world, event("/new Report of policies expiring in 60 days"))
    report_press = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    real_audit_record = AuditService.record
    report_attempts = [0]

    def always_fail_report_audit(self, action, *args, **kwargs):
        if action == "database.report_artifact_downloaded":
            report_attempts[0] += 1
            raise RuntimeError("db down for 9300217157")
        return real_audit_record(self, action, *args, **kwargs)

    monkeypatch.setattr(AuditService, "record", always_fail_report_audit)
    cycle(world, event(report_press))
    assert len(world["fake"].uploads) == 3
    assert report_attempts[0] == 1 + len(texts.RECORD_RETRY_DELAYS)
    assert sleeps == list(texts.RECORD_RETRY_DELAYS)
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert "bitrix bot could not record report download: RuntimeError" in caplog.text
    assert "9300217157" not in caplog.text
    with UnitOfWork(world["engine"]) as uow:
        assert (
            uow.session.query(AuditEvent)
            .filter_by(action="database.report_artifact_downloaded")
            .count()
            == 0
        )


def test_a_coi_card_can_only_be_confirmed_from_its_originating_dialog(world):
    from core.database import Job

    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express", private=True))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    # Pressing a private COI card inside a group chat is refused and uploads nothing.
    cycle(world, event(f"{BOT_MENTION} {pressed}", private=False))
    assert world["fake"].sent[-1] == ("chat9", texts.BUTTON_GONE)
    assert not world["fake"].uploads
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 0
        assert uow.session.query(AgentAction).one().status == "pending"

    # Pressing it back in the originating private chat succeeds and uploads there.
    cycle(world, event(pressed, private=True))
    assert len(world["fake"].uploads) == 1
    assert world["fake"].uploads[-1][0] == PERSON


def test_each_card_button_confirms_its_own_certificate(world):
    from core.database import Job

    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    # The scripted model only prepares in a conversation without tool results yet.
    cycle(world, event("/new And one more for Rebber to HH Express"))
    first, second = (card[3][0]["ACTION_VALUE"] for card in world["fake"].cards[-2:])
    assert first != second
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(AgentAction).filter_by(status="pending").count() == 2
    cycle(world, event(first))
    with UnitOfWork(world["engine"]) as uow:
        assert uow.session.query(Job).count() == 1
        statuses = [
            row.status for row in uow.session.query(AgentAction).order_by(AgentAction.created_at)
        ]
    assert statuses == ["executed", "pending"]


def test_in_a_group_the_button_mentions_the_bot(world):
    link(world)
    _coi_ready(world)
    cycle(world, event(f"{BOT_MENTION} COI for Rebber to HH Express", private=False))
    dialog, _, _, keyboard = world["fake"].cards[-1]
    assert dialog == "chat9"
    pressed = keyboard[0]["ACTION_VALUE"]
    assert re.fullmatch(re.escape(BOT_MENTION) + r" Generate COI #\d{4}", pressed)
    cycle(world, event(pressed, private=False))
    assert world["fake"].uploads[-1][0] == "chat9"


def test_a_button_message_without_a_card_says_the_button_expired(world):
    link(world)
    cycle(world, event("Generate COI #1234"))
    assert world["fake"].texts()[-1] == texts.BUTTON_GONE
    assert world["model"].calls == 0
    # The button's words without a card number are a question.
    cycle(world, event("Generate COI"))
    assert world["model"].calls > 0


def test_skipped_events_are_logged_without_text(world, caplog):
    caplog.set_level("INFO", logger="core.application.bitrix_bot.bot")
    cycle(world, event("secret words", accepted=False))
    skipped = [r.getMessage() for r in caplog.records if "skipped" in r.getMessage()]
    assert skipped == ["bitrix bot skipped message: not an event the bot answers"]
    assert inbox_rows(world) == []


def test_only_the_deals_an_answer_names_get_links(world, monkeypatch):
    """A search reads many deals; the reply links only those its text mentions."""

    monkeypatch.setattr(texts, "bitrix_portal_url", lambda settings: "https://tni.bitrix24.com")
    sources = [
        {"kind": "crm_deal", "id": deal, "label": f"Bitrix deal #{deal}"}
        for deal in ("38660", "17254", "7800", "4")
    ]
    links = world["bot"].dispatcher._reply_links(
        sources, "Deal #17254 (policy 971318435) is canceled. See also #7800."
    )
    assert [link.label for link in links] == ["Bitrix deal #17254", "Bitrix deal #7800"]
    assert world["bot"].dispatcher._reply_links(sources, "No deal named here.") == []


def test_bitrix_answers_are_told_to_answer_first_then_group_the_details():
    """Plain sentences for a short answer; structured style with a 15-item cap aligned to output tokens."""

    for part in (
        "These format rules replace the Style lines on brevity and Markdown above",
        "the other Style rules still apply, such as replying in the person's language",
        "one or two plain sentences with no bold line, labels or bullets",
        "Anything more uses the structured format, however long it gets",
        "start with the answer in one bold line",
        "short bold labels",
        "a bullet for each item when there are three or more",
        "blank line between groups",
        "When unsure, use the structured format",
        "Show every item the tools returned up to 15 items",
        "say how many more there are in all",
        "offer the rest or the next page rather than reading every page",
        "cannot show tables",
    ):
        assert part in BITRIX_CONTEXT
    assert "never shorten a list" not in BITRIX_CONTEXT
    assert "15 lines" not in BITRIX_CONTEXT
    assert "a few short lines" not in BITRIX_CONTEXT


def test_bitrix_format_rules_come_after_the_general_style_they_replace():
    instructions = build_instructions("", channel="bitrix")

    assert instructions.index("Style\n") < instructions.index(BITRIX_CONTEXT)
    assert BITRIX_CONTEXT not in build_instructions("")


def test_bitrix_answers_are_told_to_write_deal_ids_the_way_links_find_them(world, monkeypatch):
    """A deal named only by its title gets no link, so the instructions ask for its id."""

    monkeypatch.setattr(texts, "bitrix_portal_url", lambda settings: "https://tni.bitrix24.com")
    example = re.search(r"like (#(\d+))", BITRIX_CONTEXT)
    assert example, "the Bitrix instructions show how to write a deal id"
    written, deal = example.groups()
    sources = [{"kind": "crm_deal", "id": deal, "label": f"Bitrix deal #{deal}"}]
    dispatcher = world["bot"].dispatcher
    links = dispatcher._reply_links(sources, f"The Rebber deal {written} is in Waiting for quote.")
    assert [link.url for link in links] == [f"https://tni.bitrix24.com/crm/deal/details/{deal}/"]
    assert dispatcher._reply_links(sources, "The Rebber deal is in Waiting for quote.") == []


def test_a_deal_comment_gets_a_confirmation_button(world):
    action = {
        "id": "5f3a9c10-0000-4000-8000-000000000000",
        "type": "crm.timeline_comment",
        "status": "pending",
        "summary": {
            "title": "Add this comment to the policy deal?",
            "confirm_label": "Add comment",
            "fields": [
                {"label": "Policy deal", "value": "Synthetic Fleet (#17254)"},
                {"label": "Linked policies", "value": "9300217157"},
                {"label": "Comment", "value": "Test", "long": True},
            ],
        },
    }
    asyncio.run(world["bot"].dispatcher._send_action_card(PERSON, action, group=False))
    dialog, text, attach, keyboard = world["fake"].cards[-1]
    assert dialog == PERSON
    grid = {row["NAME"]: row["VALUE"] for row in attach["BLOCKS"][0]["GRID"]}
    assert grid == {
        "Policy deal": "Synthetic Fleet (#17254)",
        "Linked policies": "9300217157",
        "Comment": "Test",
    }
    pressed = keyboard[0]["ACTION_VALUE"]
    assert (keyboard[0]["TEXT"], keyboard[0]["ACTION"]) == ("Add comment", "SEND")
    assert texts.pressed_button(pressed) == ("crm.timeline_comment", pressed[-4:])
    assert pressed[-4:] in text


# Live card clearing ---------------------------------------------------------


def test_a_pressed_card_clears_its_keyboard_and_marks_done_only_for_owner(world):
    link(world)
    _member(world, bitrix_user_id="77")
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    assert len(world["fake"].cards) == 1
    card_text = world["fake"].cards[-1][1]
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    with UnitOfWork(world["engine"]) as uow:
        card_row = uow.session.query(BitrixBotCard).one()
        assert (card_row.dialog_id, card_row.bitrix_message_id) == (PERSON, 1)

    # Another person pressing it must NOT clear the owner's card.
    cycle(world, event(pressed, author="77"))
    assert world["fake"].texts()[-1] == texts.NOT_YOURS
    assert world["fake"].updates == []

    # Owner pressing from another dialog must NOT clear the card either.
    cycle(world, event(f"{BOT_MENTION} {pressed}", private=False))
    assert world["fake"].updates == []

    # Owner pressing in the originating dialog executes and clears the card.
    cycle(world, event(pressed))
    assert len(world["fake"].uploads) == 1
    assert world["fake"].updates == [(1, {"message": f"{card_text}\nDone.", "keyboard": "N"})]


def test_a_refused_card_clears_its_keyboard_with_a_short_reason(world):
    from core.database import CoiHolder

    link(world)
    _coi_ready(world)
    world["model"].tool = "coi_holder_update"
    world["model"].args = {
        "name": "HH EXPRESS INC",
        "address": "100 New Dock Rd",
        "city": "Nashville",
        "state": "TN",
        "zip": "37201",
    }
    world["model"].answer = "The holder update card is below."
    cycle(world, event("Update HH Express address"))
    card_text = world["fake"].cards[-1][1]
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    # Mutate the holder before confirmation so confirm_action refuses with coi.holder_changed.
    with UnitOfWork(world["engine"]) as uow:
        holder = uow.session.query(CoiHolder).filter_by(name_key="hh express inc").one()
        holder.address = "999 Changed Ave"
        uow.commit()

    cycle(world, event(pressed))
    assert world["fake"].updates == [
        (1, {"message": f"{card_text}\nNot done: holder changed.", "keyboard": "N"})
    ]


def test_an_expired_card_clears_its_keyboard_on_live_and_pre_marked_expiry(world):
    link(world)
    _coi_ready(world)

    # 1. Pending row whose expires_at passed: claim_action raises agent.action_expired.
    cycle(world, event("COI for Rebber to HH Express"))
    card_one_text = world["fake"].cards[-1][1]
    press_one = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    with UnitOfWork(world["engine"]) as uow:
        action = uow.session.query(AgentAction).order_by(AgentAction.created_at.desc()).first()
        action.expires_at = datetime.utcnow() - timedelta(minutes=1)
        uow.commit()
    cycle(world, event(press_one))
    assert world["fake"].texts()[-1] == texts.BUTTON_GONE
    assert world["fake"].updates[-1] == (
        1,
        {"message": f"{card_one_text}\nExpired.", "keyboard": "N"},
    )

    # 2. Action already marked expired (e.g. by retention sweep): still clears its card.
    cycle(world, event("/new COI for Rebber to HH Express"))
    card_two_text = world["fake"].cards[-1][1]
    press_two = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    with UnitOfWork(world["engine"]) as uow:
        action = uow.session.query(AgentAction).order_by(AgentAction.created_at.desc()).first()
        action.status = "expired"
        action.payload = None
        uow.commit()
    cycle(world, event(press_two))
    assert world["fake"].texts()[-1] == texts.BUTTON_GONE
    assert world["fake"].updates[-1] == (
        2,
        {"message": f"{card_two_text}\nExpired.", "keyboard": "N"},
    )


def test_a_replaced_card_clears_its_keyboard_when_a_newer_card_replaces_it(world):
    link(world)
    _coi_ready(world)
    policy_id = _policy_id(world)
    turn_calls = [0]

    async def prepare_each_turn(messages, info):
        if any(part.part_kind == "tool-return" for part in messages[-1].parts):
            yield f"Prepared card #{turn_calls[0]}."
            return
        turn_calls[0] += 1
        args = {"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}
        if turn_calls[0] > 1:
            args["coi_type"] = "Certificate Holder"
        yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(args))}

    world["runtime"].agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=prepare_each_turn)
    )
    # Turn 1 sends card #1 (message id 1).
    cycle(world, event("COI for Rebber to HH Express"))
    assert len(world["fake"].cards) == 1
    first_text = world["fake"].cards[0][1]
    assert world["fake"].updates == []

    # Turn 2 in the same conversation stages card #2 for the same policy+holder, replacing card #1.
    cycle(world, event("Make it Certificate Holder instead"))
    assert len(world["fake"].cards) == 2
    assert world["fake"].updates == [
        (1, {"message": f"{first_text}\nReplaced by a newer card.", "keyboard": "N"})
    ]


def test_a_failing_card_update_does_not_fail_the_press_and_logs_without_pii(world, caplog):
    import logging

    caplog.set_level(logging.ERROR, logger="core.application.bitrix_bot.dispatcher")
    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]
    world["fake"].fail_updates = 1

    cycle(world, event(pressed))
    assert len(world["fake"].uploads) == 1
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()
    assert "bitrix bot could not update card message: BitrixApiError" in caplog.text
    assert "9300217157" not in caplog.text


def test_a_retried_press_edits_the_card_safely_on_resend(world):
    link(world)
    _coi_ready(world)
    cycle(world, event("COI for Rebber to HH Express"))
    card_text = world["fake"].cards[-1][1]
    pressed = world["fake"].cards[-1][3][0]["ACTION_VALUE"]

    # First press: card update runs, upload fails transiently -> retried via resend.
    world["fake"].fail_uploads = 1
    cycle(world, event(pressed))
    assert inbox_rows(world)[-1][0] == "processing"
    assert len(world["fake"].updates) == 1

    with UnitOfWork(world["engine"]) as uow:
        row = uow.session.query(BitrixBotInbox).order_by(BitrixBotInbox.id.desc()).first()
        row.lease_expires_at = datetime.utcnow() - timedelta(seconds=1)
        uow.commit()
    cycle(world)
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert len(world["fake"].uploads) == 1
    # Editing twice is idempotent and never breaks the resend path.
    assert world["fake"].updates == [
        (1, {"message": f"{card_text}\nDone.", "keyboard": "N"}),
        (1, {"message": f"{card_text}\nDone.", "keyboard": "N"}),
    ]


# Status per tool ------------------------------------------------------------


def test_tool_status_mapping_covers_registered_tools_and_defaults_to_thinking():
    from core.application.agent.registry import build_default_registry
    from core.application.bitrix_bot.status import (
        ANALYZING_STATUS,
        CALCULATING_STATUS,
        COMPOSING_STATUS,
        READING_DOCS_STATUS,
        SEARCHING_STATUS,
        status_for_tool,
    )

    registry = build_default_registry()
    valid = set(INPUT_ACTION_STATUS_CODES)
    for tool in registry._tools.values():
        feature = registry.feature_of(tool.name)
        code = status_for_tool(
            tool.name,
            feature=feature.name if feature is not None else None,
            effect=tool.effect,
        )
        assert code in valid, (tool.name, code)

    # Category checks required for Bitrix chat feedback.
    assert status_for_tool("policy_search") == SEARCHING_STATUS
    assert status_for_tool("crm_deal_get") == SEARCHING_STATUS
    assert status_for_tool("customer_search") == SEARCHING_STATUS
    assert status_for_tool("fmcsa_carrier") == SEARCHING_STATUS
    assert status_for_tool("policy_get") == READING_DOCS_STATUS
    assert status_for_tool("skill_load") == READING_DOCS_STATUS
    assert status_for_tool("policy_counts") == CALCULATING_STATUS
    assert status_for_tool("crm_deal_counts") == CALCULATING_STATUS
    assert status_for_tool("daily_summary") == ANALYZING_STATUS
    assert status_for_tool("coi_prepare") == COMPOSING_STATUS
    assert status_for_tool("report_prepare") == COMPOSING_STATUS
    assert status_for_tool("future_custom_prepare") == COMPOSING_STATUS
    # New or unknown tools need no mapping change and default to THINKING.
    assert status_for_tool("future_mystery_tool") == THINKING_STATUS
    assert status_for_tool(None) == THINKING_STATUS


def test_turn_updates_input_action_status_per_tool_and_on_answer_stream(world):
    from core.application.bitrix_bot.status import (
        CALCULATING_STATUS,
        COMPOSING_STATUS,
        READING_DOCS_STATUS,
        SEARCHING_STATUS,
    )

    link(world)
    clock = [100.0]
    world["bot"].dispatcher.monotonic = lambda: clock[0]
    policy_id = _policy_id(world)
    step = [0]

    async def multi_tool(messages, info):
        step[0] += 1
        clock[0] += 3.0  # past the 2-second per-dialog throttle
        if step[0] == 1:
            yield {0: DeltaToolCall(name="policy_search", json_args='{"query": "9300217157"}')}
            return
        if step[0] == 2:
            yield {
                0: DeltaToolCall(name="policy_get", json_args=json.dumps({"policy_id": policy_id}))
            }
            return
        if step[0] == 3:
            yield {0: DeltaToolCall(name="policy_counts", json_args="{}")}
            return
        # Streaming multiple chunks should emit COMPOSING only once.
        yield "Found "
        yield "9300217157."

    world["runtime"].agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=multi_tool)
    )
    cycle(world, event("Check policy 9300217157 and count policies"))

    codes = [code for dialog, code, _ in world["fake"].status_calls if dialog == PERSON]
    assert codes == [
        THINKING_STATUS,
        SEARCHING_STATUS,
        READING_DOCS_STATUS,
        CALCULATING_STATUS,
        COMPOSING_STATUS,
    ]


def test_status_notifies_are_throttled_per_dialog_and_renewed_after_interval(world, monkeypatch):
    from core.application.agent.service import AgentService
    from core.application.bitrix_bot.status import (
        COMPOSING_STATUS,
        READING_DOCS_STATUS,
        SEARCHING_STATUS,
    )

    link(world)
    clock = [10.0]
    dispatcher = world["bot"].dispatcher
    dispatcher.monotonic = lambda: clock[0]

    # Script an exact event stream so we can control timestamps down to 0.1 s.
    async def scripted_stream(self, admission, command, *, include_tool_name=False):
        yield {"type": "run.started", "run_id": admission.run_id, "version": 1, "page": None}
        # 0.5 s after initial THINKING -> SEARCHING is throttled (< 2 s).
        clock[0] = 10.5
        yield {"type": "tool.started", "label": "Searched policies", "tool": "policy_search"}
        # 1.2 s after initial THINKING -> still throttled (< 2 s).
        clock[0] = 11.2
        yield {"type": "heartbeat"}
        # 2.5 s after initial THINKING -> heartbeat flushes deferred SEARCHING.
        clock[0] = 12.5
        yield {"type": "heartbeat"}
        # 10 s later, same status -> no redundant notify (< 25 s renewal).
        clock[0] = 22.5
        yield {"type": "heartbeat"}
        # 26 s after SEARCHING -> renewal fires for SEARCHING.
        clock[0] = 38.5
        yield {"type": "heartbeat"}
        # Unknown future tool -> defaults to THINKING (status changed, >= 2 s elapsed).
        clock[0] = 41.0
        yield {"type": "tool.started", "label": "Mystery", "tool": "brand_new_unmapped_tool"}
        # Skill load -> READING_DOCS.
        clock[0] = 44.0
        yield {"type": "tool.started", "label": "Opened a skill", "tool": "skill_load"}
        # Answer streaming -> COMPOSING once even across multiple deltas.
        clock[0] = 47.0
        yield {"type": "assistant.delta", "text": "Part 1 "}
        clock[0] = 50.0
        yield {"type": "assistant.delta", "text": "Part 2"}
        yield {
            "type": "run.completed",
            "version": 2,
            "text": "Part 1 Part 2",
            "html": "<p>Part 1 Part 2</p>",
            "sources": [],
        }

    monkeypatch.setattr(AgentService, "stream", scripted_stream)
    cycle(world, event("Test throttling and renewal"))

    assert world["fake"].status_calls == [
        (PERSON, THINKING_STATUS, texts.THINKING_SECONDS),
        (PERSON, SEARCHING_STATUS, texts.THINKING_SECONDS),
        (PERSON, SEARCHING_STATUS, texts.THINKING_SECONDS),  # 25 s renewal
        (PERSON, THINKING_STATUS, texts.THINKING_SECONDS),  # unmapped tool default
        (PERSON, READING_DOCS_STATUS, texts.THINKING_SECONDS),
        (PERSON, COMPOSING_STATUS, texts.THINKING_SECONDS),
    ]

    # Throttle is per dialog: another dialog is not blocked by PERSON's recent notify.
    clock[0] = 47.5  # only 0.5 s after PERSON's last notify
    assert asyncio.run(dispatcher._notify_action(PERSON, status_code=SEARCHING_STATUS)) is False
    assert asyncio.run(dispatcher._notify_action("chat9", status_code=SEARCHING_STATUS)) is True


def test_notify_failures_are_swallowed_and_do_not_affect_the_turn(world):
    link(world)
    clock = [0.0]
    world["bot"].dispatcher.monotonic = lambda: clock[0]

    orig_before = world["model"].before

    def advance():
        clock[0] += 3.0
        if orig_before:
            orig_before()

    world["model"].before = advance
    world["fake"].fail_notifies = 10

    cycle(world, event("Which policy expires soonest?"))
    assert world["fake"].texts()[-1].startswith("Found [b]9300217157[/b].")
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    assert texts.SORRY not in world["fake"].texts()


def test_bitrix_turn_needing_ten_lookups_delivers_partial_answer_and_staged_card(world):
    """F07: a 10-lookup turn with a staged COI card finishes on request 8 and sends the card."""
    import json

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from core.agent_models import AgentAction
    from integrations.agent.pydantic_runtime import PydanticAIRuntime

    link(world)
    _coi_ready(world)
    coi_args = dict(world["model"].args)
    steps = [0]

    async def ten_lookups_with_card(messages, info):
        steps[0] += 1
        if (info.model_settings or {}).get("tool_choice") == "none":
            yield "Prepared the COI and checked 6 policies; ask for the remaining 3."
            return
        if steps[0] == 1:
            yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(coi_args))}
            return
        yield {
            0: DeltaToolCall(
                name="policy_search",
                json_args=json.dumps({"query": f"SYNTH-{steps[0]}"}),
            )
        }

    world["runtime"].agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=ten_lookups_with_card)
    )
    cycle(world, event("Prepare COI and check 9 policies"))
    assert steps[0] == 8
    assert "remaining 3" in world["fake"].texts()[-1]
    assert len(world["fake"].cards) == 1
    assert inbox_rows(world)[-1][:2] == ("answered", None)
    with UnitOfWork(world["engine"]) as uow:
        actions = uow.session.query(AgentAction).all()
        assert [(a.action_type, a.status) for a in actions] == [("coi.generate_single", "pending")]


def test_bitrix_failed_turn_never_leaves_staged_cards_pending(world):
    """F07: if a turn still hits a limit after staging a card, no card is sent and DB marks it expired."""
    import json

    from pydantic_ai.exceptions import UsageLimitExceeded
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from core.agent_models import AgentAction
    from integrations.agent.pydantic_runtime import PydanticAIRuntime

    link(world)
    _coi_ready(world)
    coi_args = dict(world["model"].args)
    steps = [0]

    async def stage_then_hit_limit(messages, info):
        steps[0] += 1
        if steps[0] == 1:
            yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(coi_args))}
            return
        raise UsageLimitExceeded("Input tokens exceeded")

    world["runtime"].agent.runtime_factory = lambda settings: PydanticAIRuntime(
        FunctionModel(stream_function=stage_then_hit_limit)
    )
    cycle(world, event("Prepare COI and read huge context"))
    assert world["fake"].texts()[-1] == texts.RUN_FAILURES["agent.budget_exceeded"]
    assert world["fake"].cards == []
    assert inbox_rows(world)[-1][:2] == ("answered", "agent.budget_exceeded")
    with UnitOfWork(world["engine"]) as uow:
        actions = uow.session.query(AgentAction).all()
        assert [(a.action_type, a.status, a.payload) for a in actions] == [
            ("coi.generate_single", "expired", None)
        ]


def test_bitrix_truncated_answer_preserves_text_with_note(world):
    """F05: length-truncated answer delivers produced text plus the truncation note in Bitrix."""
    from core.application.agent.contracts import AgentUsage
    from core.application.agent.service import OUTPUT_TRUNCATED_NOTE
    from integrations.agent.pydantic_runtime import CODEC

    class _TruncatedRuntime:
        codec = CODEC

        def __init__(self, text: str) -> None:
            self._text = text

        async def run(self, *, outcome, **kwargs):
            if self._text:
                yield {"type": "assistant.delta", "text": self._text}
            outcome.text = self._text
            outcome.truncated = True
            outcome.usage = AgentUsage(input_tokens=100, output_tokens=2048, requests=1)

    link(world)
    world["runtime"].agent.runtime_factory = lambda settings: _TruncatedRuntime(
        "**Expiring policies**\n- Policy A\n- Policy B — cut"
    )
    cycle(world, event("List all expiring policies"))
    reply = world["fake"].texts()[-1]
    assert "Policy B — cut" in reply
    assert OUTPUT_TRUNCATED_NOTE in reply
    assert inbox_rows(world)[-1][:2] == ("answered", None)

    world["runtime"].agent.runtime_factory = lambda settings: _TruncatedRuntime("")
    cycle(world, event("List even more"))
    assert world["fake"].texts()[-1] == texts.RUN_FAILURES["agent.output_truncated"]
    assert inbox_rows(world)[-1][:2] == ("answered", "agent.output_truncated")
