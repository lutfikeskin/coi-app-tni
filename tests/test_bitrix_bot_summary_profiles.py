"""Daily summary profiles per linked person: storage, the Bitrix chat page, the post list."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from core.application.authorization import UserRole
from core.application.bitrix_bot.links import (
    claim_summary_post,
    release_summary_post,
    set_summary_post,
    set_summary_profile,
    summary_people,
    summary_post_enabled,
    summary_recipients,
)
from core.application.bitrix_bot.settings import BitrixBotSettings
from core.application.errors import ForbiddenError
from core.bitrix_bot_models import BitrixBotLink
from core.database import AuditEvent
from core.platform.unit_of_work import UnitOfWork
from tests import test_bitrix_bot_links
from tests.agent_support import context_for
from tests.test_bitrix_bot_links import (
    _add_member,
    _code_for,
    _link,
    _session,
)
from tests.test_bitrix_bot_migration import _migration, _previous_head, _run

# The link tests' fixtures: a SQLite database, and the web app with a configured bot.
links_engine = test_bitrix_bot_links.engine
links_web = test_bitrix_bot_links.web

TUESDAY = date(2026, 10, 27)


def _admin_linked(engine, bitrix_user_id="1295"):
    from tests.agent_support import add_user

    admin = add_user(engine, email=f"admin{bitrix_user_id}@example.com")
    code, _ = _code_for(engine, admin)
    assert _link(engine, bitrix_user_id, code) == "linked"
    return admin


def _set(engine, admin, user_id, profile):
    with UnitOfWork(engine) as uow:
        saved = set_summary_profile(uow.session, context_for(admin), user_id, profile)
        uow.commit()
    return saved


def _member_id(engine, bitrix_user_id):
    with UnitOfWork(engine) as uow:
        return (
            uow.session.query(BitrixBotLink).filter_by(bitrix_user_id=bitrix_user_id).one().user_id
        )


def test_the_migration_adds_the_profile_and_post_day_and_reverses(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'profiles.db'}")
    _previous_head(engine)
    _run(engine, _migration(), "upgrade")
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    path = (
        Path(__file__).parents[1]
        / "alembic/versions/a8b9c0d1e2f3_bitrix_bot_daily_summary_profiles.py"
    )
    spec = spec_from_file_location("summary_profiles_migration", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "f7a8b9c0d1e2"

    _run(engine, module, "upgrade")
    columns = {c["name"] for c in inspect(engine).get_columns("bitrix_bot_links")}
    assert {"summary_profile", "summary_posted_on"} <= columns
    state = {c["name"]: c for c in inspect(engine).get_columns("bitrix_bot_state")}
    assert state["summary_post_enabled"]["nullable"] is False
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO app_users (id, email, role, status, created_at, updated_at) "
                "VALUES (1, 'a@example.com', 'admin', 'approved', '2026-10-25', '2026-10-25')"
            )
        )
    insert = (
        "INSERT INTO bitrix_bot_links (tenant_id, user_id, summary_profile, created_at, "
        "updated_at) VALUES (1, 1, :profile, '2026-10-25', '2026-10-25')"
    )
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(insert), {"profile": "boss"})
    with engine.begin() as connection:
        connection.execute(text(insert), {"profile": "agent_manager"})

    _run(engine, module, "downgrade")
    columns = {c["name"] for c in inspect(engine).get_columns("bitrix_bot_links")}
    assert not {"summary_profile", "summary_posted_on"} & columns
    columns = {c["name"] for c in inspect(engine).get_columns("bitrix_bot_state")}
    assert "summary_post_enabled" not in columns


def test_admins_set_a_profile_per_linked_person_and_it_is_audited(links_engine):
    engine = links_engine
    admin = _admin_linked(engine)
    assert _add_member(engine, admin, "42") == "added"
    member = _member_id(engine, "42")

    with UnitOfWork(engine) as uow:
        people = {p.bitrix_user_id: p for p in summary_people(uow.session, context_for(admin))}
    assert set(people) == {"1295", "42"}
    assert people["42"].name == "Ayse Agent" and people["42"].profile is None

    assert _set(engine, admin, member, "agent_manager")
    assert not _set(engine, admin, member, "boss")
    assert not _set(engine, admin, 999, "full")
    with UnitOfWork(engine) as uow:
        assert uow.session.query(BitrixBotLink).filter_by(user_id=member).one().summary_profile == (
            "agent_manager"
        )
        audit = uow.session.query(AuditEvent).filter_by(action="agent.bitrix_summary_profile_set")
        assert audit.count() == 1
    assert _set(engine, admin, member, None)
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(BitrixBotLink).filter_by(user_id=member).one().summary_profile is None
        )

    with pytest.raises(ForbiddenError), UnitOfWork(engine) as uow:
        set_summary_profile(uow.session, context_for(member, role=UserRole.CHAT), member, "full")


def test_the_morning_post_goes_once_a_day_to_people_with_a_profile_set(links_engine):
    engine = links_engine
    admin = _admin_linked(engine)
    for bitrix_id in ("42", "43", "44"):
        _add_member(engine, admin, bitrix_id, name=f"Person {bitrix_id}")
    _set(engine, admin, _member_id(engine, "42"), "agent_manager")
    _set(engine, admin, _member_id(engine, "43"), "none")
    _set(engine, admin, admin, "full")
    # 44 keeps the default, and so does nobody else: the default never gets the post.

    with UnitOfWork(engine) as uow:
        due = summary_recipients(uow.session, tenant_id=1, day=TUESDAY)
    assert sorted(p.bitrix_user_id for p in due) == ["1295", "42"]

    person = next(p for p in due if p.bitrix_user_id == "42")
    with UnitOfWork(engine) as uow:
        assert claim_summary_post(uow.session, link_id=person.link_id, day=TUESDAY)
        assert not claim_summary_post(uow.session, link_id=person.link_id, day=TUESDAY)
        uow.commit()
    with UnitOfWork(engine) as uow:
        due = summary_recipients(uow.session, tenant_id=1, day=TUESDAY)
    assert [p.bitrix_user_id for p in due] == ["1295"]

    # A post that could not be sent is freed for the next try.
    with UnitOfWork(engine) as uow:
        release_summary_post(uow.session, link_id=person.link_id, day=TUESDAY, previous=None)
        uow.commit()
    with UnitOfWork(engine) as uow:
        due = summary_recipients(uow.session, tenant_id=1, day=TUESDAY)
    assert sorted(p.bitrix_user_id for p in due) == ["1295", "42"]


def test_the_page_lets_admins_choose_each_persons_summary(links_web, monkeypatch):
    engine, client = links_web
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    monkeypatch.setattr("web.routes.bitrix_chat._bitrix_name", lambda request, uid: "Ayse Agent")
    client.post("/bitrix-chat/members", data={"_csrf": admin.csrf_token, "bitrix_user_id": "42"})
    member = _member_id(engine, "42")

    page = client.get("/bitrix-chat").text
    assert "Daily summary" in page and "Agent manager" in page
    # The admin gets a summary by default, so the page mentions /summary to them.
    assert "<code>/summary</code> for your daily summary" in page
    assert f'id="bitrix-chat-summary-{member}"' in page
    assert "every weekday at 8 AM ET" in page

    saved = client.post(
        f"/bitrix-chat/summary/{member}",
        data={"_csrf": admin.csrf_token, "profile": "agent_manager"},
    )
    # The notice shows in the section the redirect scrolls to.
    summary_section = saved.text.index('id="bitrix-chat-summary"')
    assert saved.text.index("Saved. The daily summary follows this choice") > summary_section
    assert '<option value="agent_manager" selected>' in saved.text
    wrong = client.post(
        f"/bitrix-chat/summary/{member}", data={"_csrf": admin.csrf_token, "profile": "boss"}
    )
    assert "Choose one of the listed daily summary options." in wrong.text
    with UnitOfWork(engine) as uow:
        assert uow.session.query(BitrixBotLink).filter_by(user_id=member).one().summary_profile == (
            "agent_manager"
        )
    assert (
        client.post(f"/bitrix-chat/summary/{member}", data={"profile": "full"}).status_code == 403
    )

    operator = _session(engine, role="operator")
    client.cookies.set("coi_session", operator.raw_token)
    # Nothing mentions the summary to someone who doesn't get one.
    page = client.get("/bitrix-chat").text
    assert "/summary" not in page and "Daily summary" not in page
    refused = client.post(
        f"/bitrix-chat/summary/{member}", data={"_csrf": operator.csrf_token, "profile": "full"}
    )
    assert refused.status_code == 403


def test_summary_profile_changes_need_a_recent_sign_in_while_removal_stays_easy(
    links_web, monkeypatch
):
    from datetime import datetime, timedelta

    from core.application.web_sessions import WebSessionService
    from core.database import AppUser

    engine, client = links_web
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    monkeypatch.setattr("web.routes.bitrix_chat._bitrix_name", lambda request, uid: "Ayse Agent")
    client.post("/bitrix-chat/members", data={"_csrf": admin.csrf_token, "bitrix_user_id": "42"})
    member = _member_id(engine, "42")

    with UnitOfWork(engine) as uow:
        admin_user = uow.session.query(AppUser).filter_by(role="admin").one()
        stale = WebSessionService(uow.session).create(
            int(admin_user.id), authenticated_at=datetime.utcnow() - timedelta(minutes=600)
        )
        uow.commit()
    client.cookies.set("coi_session", stale.raw_token)
    refused = client.post(
        f"/bitrix-chat/summary/{member}",
        data={"_csrf": stale.csrf_token, "profile": "full"},
        headers={"Accept": "application/json"},
    )
    assert refused.status_code == 403
    assert refused.json()["error_code"] == "auth.reauthentication_required"
    with UnitOfWork(engine) as uow:
        assert (
            uow.session.query(BitrixBotLink).filter_by(user_id=member).one().summary_profile is None
        )

    # Member removal is a revocation and does not require re-authentication.
    removed = client.post(f"/bitrix-chat/members/{member}/remove", data={"_csrf": stale.csrf_token})
    assert removed.status_code == 200
    assert "Removed. The bot no longer answers them." in removed.text


def test_the_morning_post_switch_is_on_until_an_admin_turns_it_off(links_engine):
    engine = links_engine
    admin = _admin_linked(engine)
    with UnitOfWork(engine) as uow:
        assert summary_post_enabled(uow.session, tenant_id=1)
    with UnitOfWork(engine) as uow:
        set_summary_post(uow.session, context_for(admin), False)
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert not summary_post_enabled(uow.session, tenant_id=1)
        audit = uow.session.query(AuditEvent).filter_by(action="agent.bitrix_summary_post_set")
        assert audit.count() == 1
    with pytest.raises(ForbiddenError), UnitOfWork(engine) as uow:
        set_summary_post(uow.session, context_for(admin, role=UserRole.OPERATOR), True)


def test_the_page_turns_the_morning_post_off_and_on(links_web):
    engine, client = links_web
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    assert "Morning post: <b>on</b>" in client.get("/bitrix-chat").text

    off = client.post(
        "/bitrix-chat/summary-post", data={"_csrf": admin.csrf_token, "enabled": "false"}
    )
    assert "The morning post is off. /summary still works." in off.text
    assert "Morning post: <b>off</b>" in off.text and "Turn on" in off.text
    with UnitOfWork(engine) as uow:
        assert not summary_post_enabled(uow.session, tenant_id=1)
    on = client.post(
        "/bitrix-chat/summary-post", data={"_csrf": admin.csrf_token, "enabled": "true"}
    )
    assert "The morning post is on." in on.text
    assert client.post("/bitrix-chat/summary-post", data={"enabled": "false"}).status_code == 403
    # The Settings menu leads here.
    assert 'href="/bitrix-chat#bitrix-chat-summary"' in client.get("/admin/settings").text


@pytest.mark.parametrize(("value", "hour"), [("", 8), ("7", 7), ("-1", -1), ("23", 23)])
def test_the_morning_post_hour_is_an_eastern_hour_or_off(value, hour):
    assert BitrixBotSettings.from_env({"BITRIX_BOT_SUMMARY_HOUR": value}).summary_hour == hour


@pytest.mark.parametrize("value", ["24", "-2", "eight"])
def test_a_wrong_morning_post_hour_is_refused(value):
    with pytest.raises(ValueError, match="BITRIX_BOT_SUMMARY_HOUR"):
        BitrixBotSettings.from_env({"BITRIX_BOT_SUMMARY_HOUR": value})
