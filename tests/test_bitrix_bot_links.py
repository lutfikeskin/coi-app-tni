"""Linking a Bitrix user to a TNI Ops user with a one-time code, and the Bitrix chat page."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from core.application.authorization import UserRole
from core.application.bitrix_bot.links import (
    CODE_ALPHABET,
    active_link,
    add_chat_member,
    chat_members,
    codes_in,
    create_link_code,
    link_by_code,
    link_status,
    normalize_code,
    remove_chat_member,
    unlink,
)
from core.application.errors import ForbiddenError
from core.application.web_sessions import WebSessionService
from core.bitrix_bot_models import BitrixBotLink
from core.database import AppUser, AuditEvent, init_db
from core.platform.unit_of_work import UnitOfWork
from tests.agent_support import add_user, context_for, make_engine
from web.app import create_app
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

NOW = datetime(2026, 10, 20, 15, 0, 0)


@pytest.fixture
def engine(tmp_path):
    return make_engine(tmp_path)


def _code_for(engine, user_id, now=NOW):
    with UnitOfWork(engine) as uow:
        code, expires = create_link_code(uow.session, context_for(user_id), now=now)
        uow.commit()
    return code, expires


def _link(engine, bitrix_user_id, code, now=NOW):
    with UnitOfWork(engine) as uow:
        result = link_by_code(
            uow.session, tenant_id=1, bitrix_user_id=bitrix_user_id, code_text=code, now=now
        )
        uow.commit()
    return result


def test_codes_are_readable_and_normalized():
    assert normalize_code("abcd-2345") == "ABCD2345"
    assert normalize_code(" ABCD 2345 ") == "ABCD2345"
    assert normalize_code("ABCD-234") is None
    assert normalize_code("ABCD-23O5") is None  # O is not in the alphabet
    assert not set("01ILOU") & set(CODE_ALPHABET)


def test_codes_are_found_however_they_are_written():
    assert codes_in("/link abcd-2345") == {"ABCD2345"}
    assert codes_in("is it ABCD 2345 or WXYZ9876?") == {"ABCD2345", "WXYZ9876"}
    assert codes_in("Generate COI #4821") <= {"GENERATE"}
    assert codes_in("ABCD-23456") == set()
    assert codes_in("XABCD-2345") == set()
    assert "ABCD2345" not in codes_in("ABCD-23456 and XABCD-2345")


def test_normalize_code_and_codes_in_agree_on_accepted_shapes(engine):
    spellings = (
        "abcd-2345",
        "ABCD 2345",
        "ABCD2345",
        " abcd-2345 ",
        "AB-CD-23-45",
        "ABCD  2345",
        "ABCD--2345",
        "A-B-C-D-2-3-4-5",
        "A B C D 2 3 4 5",
    )
    for spelling in spellings:
        normalized = normalize_code(spelling)
        assert normalized == "ABCD2345", spelling
        assert normalized in codes_in(f"here is {spelling} thanks"), spelling
    for rejected in ("ABCD-234", "ABCD-23456", "ABCD-23O5", "AB\tCD-2345", "AB_CD_23_45"):
        assert normalize_code(rejected) is None, rejected
        assert codes_in(rejected) == set(), rejected
    admin = add_user(engine)
    code, _ = _code_for(engine, admin)
    raw = code.replace("-", "")
    split_code = "-".join(raw[i : i + 2] for i in range(0, 8, 2))
    assert normalize_code(split_code) == raw
    assert raw in codes_in(f"is it {split_code}?")
    assert _link(engine, "1295", split_code) == "linked"


def test_a_code_links_once_and_is_stored_only_as_a_hash(engine):
    admin = add_user(engine)
    code, expires = _code_for(engine, admin)
    assert expires == NOW + timedelta(minutes=10)
    with UnitOfWork(engine) as uow:
        row = uow.session.query(BitrixBotLink).one()
        assert code.replace("-", "") not in (row.code_hash or "")
        assert row.bitrix_user_id is None
    assert _link(engine, "1295", code.lower()) == "linked"
    assert _link(engine, "1295", code) == "invalid"
    with UnitOfWork(engine) as uow:
        link = active_link(uow.session, tenant_id=1, bitrix_user_id="1295")
        assert link.user_id == admin
        assert link.code_hash is None and link.code_expires_at is None
        status = link_status(uow.session, context_for(admin), now=NOW)
        assert status.linked and status.linked_at == NOW
        actions = [event.action for event in uow.session.query(AuditEvent)]
        assert actions == ["agent.bitrix_link_code", "agent.bitrix_linked"]
        assert all(
            code.replace("-", "") not in str(e.metadata_json) for e in uow.session.query(AuditEvent)
        )


def test_expired_and_unknown_codes_do_not_link(engine):
    admin = add_user(engine)
    code, _ = _code_for(engine, admin)
    assert _link(engine, "1295", code, now=NOW + timedelta(minutes=11)) == "invalid"
    assert _link(engine, "1295", "ZZZZ-ZZZZ") == "invalid"
    assert _link(engine, "1295", "not a code") == "invalid"


def test_a_new_code_replaces_the_old_one(engine):
    admin = add_user(engine)
    first, _ = _code_for(engine, admin)
    second, _ = _code_for(engine, admin)
    assert _link(engine, "1295", first) == "invalid"
    assert _link(engine, "1295", second) == "linked"


def test_a_bitrix_account_links_to_one_user_only(engine):
    first = add_user(engine, email="first@example.com")
    second = add_user(engine, email="second@example.com")
    code, _ = _code_for(engine, first)
    assert _link(engine, "1295", code) == "linked"
    other, _ = _code_for(engine, second)
    assert _link(engine, "1295", other) == "taken"
    with UnitOfWork(engine) as uow:
        assert active_link(uow.session, tenant_id=1, bitrix_user_id="1295").user_id == first


def test_users_without_the_assistant_cannot_link(engine):
    operator = add_user(engine, email="op@example.com", role="operator")
    with UnitOfWork(engine) as uow, pytest.raises(ForbiddenError):
        create_link_code(uow.session, context_for(operator, role=UserRole.OPERATOR), now=NOW)
    admin = add_user(engine)
    code, _ = _code_for(engine, admin)
    with UnitOfWork(engine) as uow:
        uow.session.get(AppUser, admin).role = "operator"
        uow.commit()
    assert _link(engine, "1295", code) == "not_allowed"


def test_unlink_removes_the_link_and_the_conversation(engine):
    admin = add_user(engine)
    code, _ = _code_for(engine, admin)
    _link(engine, "1295", code)
    with UnitOfWork(engine) as uow:
        assert unlink(uow.session, context_for(admin), now=NOW) is True
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert active_link(uow.session, tenant_id=1, bitrix_user_id="1295") is None
        assert unlink(uow.session, context_for(admin), now=NOW) is False


# Web page ---------------------------------------------------------------------


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _session(engine, role="admin", *, signed_in_minutes_ago=0):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=f"{role}-web@example.com", role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        signed_in = datetime.utcnow() - timedelta(minutes=signed_in_minutes_ago)
        created = WebSessionService(uow.session).create(int(user.id), authenticated_at=signed_in)
        uow.commit()
        return created


@pytest.fixture
def web(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-chat.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake-model")
    monkeypatch.setenv("BITRIX_BOT_ID", "676")
    engine = init_db(str(db_path))
    client = TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter()))
    client.__enter__()
    yield engine, client
    client.__exit__(None, None, None)


def test_page_shows_a_code_once_and_unlinks(web):
    engine, client = web
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    assert 'href="/bitrix-chat"' in client.get("/dashboard").text
    page = client.get("/bitrix-chat")
    assert page.status_code == 200 and "Not linked" in page.text
    shown = client.post("/bitrix-chat/link-code", data={"_csrf": admin.csrf_token})
    assert shown.status_code == 200
    assert "link " in shown.text and shown.headers["cache-control"] == "no-store"
    code = shown.text.split("<code>/link ", 1)[1].split("</code>", 1)[0]
    assert normalize_code(code)
    assert code not in client.get("/bitrix-chat").text
    assert _link(engine, "1295", code, now=datetime.utcnow()) == "linked"
    assert "Linked" in client.get("/bitrix-chat").text
    gone = client.post(
        "/bitrix-chat/unlink", data={"_csrf": admin.csrf_token}, follow_redirects=False
    )
    assert gone.status_code == 303
    with UnitOfWork(engine) as uow:
        assert active_link(uow.session, tenant_id=1, bitrix_user_id="1295") is None


def test_codes_need_csrf_and_a_recent_sign_in(web):
    engine, client = web
    stale = _session(engine, signed_in_minutes_ago=600)
    client.cookies.set("coi_session", stale.raw_token)
    assert client.post("/bitrix-chat/link-code", data={}).status_code == 403
    refused = client.post(
        "/bitrix-chat/link-code",
        data={"_csrf": stale.csrf_token},
        headers={"Accept": "application/json"},
    )
    assert refused.status_code == 403
    assert refused.json()["error_code"] == "auth.reauthentication_required"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(BitrixBotLink).count() == 0


def test_operators_and_unconfigured_bots_get_no_page(web, monkeypatch):
    engine, client = web
    operator = _session(engine, role="operator")
    client.cookies.set("coi_session", operator.raw_token)
    assert client.get("/bitrix-chat").status_code == 403
    assert 'href="/bitrix-chat"' not in client.get("/dashboard").text
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    client.app.state.runtime.agent.bot_settings = type(
        client.app.state.runtime.agent.bot_settings
    )()
    assert client.get("/bitrix-chat").status_code == 404


def _add_member(engine, admin, bitrix_user_id, name="Ayse Agent"):
    with UnitOfWork(engine) as uow:
        outcome = add_chat_member(
            uow.session, context_for(admin), bitrix_user_id=bitrix_user_id, name=name, now=NOW
        )
        uow.commit()
    return outcome


def test_admins_add_bitrix_only_people_who_cannot_sign_in(engine):
    admin = add_user(engine)
    assert _add_member(engine, admin, "abc") == "invalid"
    assert _add_member(engine, admin, "0042") == "added"
    assert _add_member(engine, admin, "42") == "exists"
    with UnitOfWork(engine) as uow:
        link = active_link(uow.session, tenant_id=1, bitrix_user_id="42")
        user = uow.session.get(AppUser, link.user_id)
        assert (user.role, user.status, user.email) == (
            "chat",
            "approved",
            "bitrix-42@bitrix.invalid",
        )
        members = chat_members(uow.session, context_for(admin))
        assert [(m.bitrix_user_id, m.name) for m in members] == [("42", "Ayse Agent")]
        # No web session for the chat role, even with a valid session row.
        created = WebSessionService(uow.session).create(user.id, authenticated_at=datetime.utcnow())
        assert WebSessionService(uow.session).resolve(created.raw_token) is None


def test_a_bitrix_user_linked_to_a_tni_ops_account_is_not_added_twice(engine):
    admin = add_user(engine)
    code, _ = _code_for(engine, admin)
    assert _link(engine, "1295", code) == "linked"
    assert _add_member(engine, admin, "1295") == "taken"


def test_removing_a_person_stops_the_bot_and_adding_again_restores_them(engine):
    admin = add_user(engine)
    _add_member(engine, admin, "42")
    with UnitOfWork(engine) as uow:
        user_id = active_link(uow.session, tenant_id=1, bitrix_user_id="42").user_id
        assert remove_chat_member(uow.session, context_for(admin), user_id, now=NOW)
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert active_link(uow.session, tenant_id=1, bitrix_user_id="42") is None
        assert uow.session.get(AppUser, user_id).status == "denied"
        assert not remove_chat_member(uow.session, context_for(admin), admin, now=NOW)
    assert _add_member(engine, admin, "42") == "added"
    with UnitOfWork(engine) as uow:
        assert uow.session.query(AppUser).filter(AppUser.role == "chat").count() == 1


def test_linked_people_are_known_by_their_bitrix_id(engine):
    first = add_user(engine, email="first@example.com")
    matched = add_user(engine, email="matched@example.com")
    with UnitOfWork(engine) as uow:
        # The Bitrix sync already matched this one by email.
        uow.session.get(AppUser, matched).bitrix_user_id = "77"
        uow.commit()
    assert _link(engine, "1295", _code_for(engine, first)[0]) == "linked"
    assert _link(engine, "88", _code_for(engine, matched)[0]) == "linked"
    assert _add_member(engine, first, "42") == "added"
    with UnitOfWork(engine) as uow:
        assert uow.session.get(AppUser, first).bitrix_user_id == "1295"
        assert uow.session.get(AppUser, matched).bitrix_user_id == "77"
        chat = active_link(uow.session, tenant_id=1, bitrix_user_id="42").user_id
        assert uow.session.get(AppUser, chat).bitrix_user_id == "42"
        assert remove_chat_member(uow.session, context_for(first), chat, now=NOW)
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert uow.session.get(AppUser, chat).bitrix_user_id is None


def test_a_bitrix_id_follows_its_link_and_is_never_taken_from_another_user(engine):
    person = add_user(engine, email="person@example.com")
    synced = add_user(engine, email="synced@example.com")
    later = add_user(engine, email="later@example.com")
    with UnitOfWork(engine) as uow:
        uow.session.get(AppUser, synced).bitrix_user_id = "77"
        uow.commit()

    def bitrix_ids():
        with UnitOfWork(engine) as uow:
            return [uow.session.get(AppUser, uid).bitrix_user_id for uid in (person, synced, later)]

    # The Bitrix sync gave 77 to someone else; a link to 77 leaves it with them.
    assert _link(engine, "77", _code_for(engine, person)[0]) == "linked"
    assert bitrix_ids() == [None, "77", None]
    # Moving the link to another Bitrix account moves the recorded id too.
    assert _link(engine, "1295", _code_for(engine, person)[0]) == "linked"
    assert _link(engine, "1300", _code_for(engine, person)[0]) == "linked"
    assert bitrix_ids() == ["1300", "77", None]
    # The account left behind is free for whoever links it next.
    assert _link(engine, "1295", _code_for(engine, later)[0]) == "linked"
    assert bitrix_ids() == ["1300", "77", "1295"]
    with UnitOfWork(engine) as uow:
        assert unlink(uow.session, context_for(person), now=NOW) is True
        uow.commit()
    assert bitrix_ids() == [None, "77", "1295"]


def test_only_admins_manage_bitrix_only_people(engine):
    operator = add_user(engine, email="op@example.com", role="operator")
    with UnitOfWork(engine) as uow, pytest.raises(ForbiddenError):
        add_chat_member(
            uow.session,
            context_for(operator, role=UserRole.OPERATOR),
            bitrix_user_id="42",
            name="x",
        )


def test_the_page_adds_and_removes_bitrix_only_people(web, monkeypatch):
    engine, client = web
    admin = _session(engine)
    client.cookies.set("coi_session", admin.raw_token)
    names = {"42": "Ayse Agent", "43": ""}
    monkeypatch.setattr("web.routes.bitrix_chat._bitrix_name", lambda request, uid: names[uid])
    add = {"_csrf": admin.csrf_token}
    unknown = client.post("/bitrix-chat/members", data={**add, "bitrix_user_id": "43"})
    assert "Bitrix has no active user with that ID." in unknown.text
    added = client.post("/bitrix-chat/members", data={**add, "bitrix_user_id": "42"})
    assert "Added. They can message TNI Assistant" in added.text
    assert "Ayse Agent" in added.text and "ID 42" in added.text
    with UnitOfWork(engine) as uow:
        user_id = active_link(uow.session, tenant_id=1, bitrix_user_id="42").user_id
    removed = client.post(f"/bitrix-chat/members/{user_id}/remove", data=add)
    assert "Removed. The bot no longer answers them." in removed.text
    assert "Ayse Agent" not in removed.text
