from __future__ import annotations

from datetime import datetime, timedelta

from core.application.web_sessions import WebSessionService
from core.database import AppUser, WebSession, init_db
from core.platform.unit_of_work import UnitOfWork


def _approved_user(engine, email: str = "operator@example.com") -> int:
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role="operator", status="approved")
        uow.session.add(user)
        uow.commit()
        return int(user.id)


def test_session_persists_only_bearer_hash_and_resolves_user(tmp_path):
    engine = init_db(str(tmp_path / "sessions.db"))
    user_id = _approved_user(engine)
    now = datetime(2026, 7, 13, 12, 0, 0)

    with UnitOfWork(engine) as uow:
        created = WebSessionService(uow.session).create(user_id, now=now)
        raw_token = created.raw_token
        csrf_token = created.csrf_token
        uow.commit()

    with UnitOfWork(engine) as uow:
        row = uow.session.query(WebSession).one()
        assert row.token_hash == WebSessionService.hash_token(raw_token)
        assert raw_token not in row.token_hash
        assert row.csrf_token == csrf_token
        resolved = WebSessionService(uow.session).resolve(raw_token, now=now)
        assert resolved is not None
        assert resolved.app_user_id == user_id
        assert resolved.email == "operator@example.com"
        assert WebSessionService.validate_csrf(resolved, csrf_token)
        assert not WebSessionService.validate_csrf(resolved, csrf_token + "x")


def test_revoked_expired_and_unapproved_sessions_do_not_resolve(tmp_path):
    engine = init_db(str(tmp_path / "session-invalid.db"))
    approved_id = _approved_user(engine)
    pending_id = _approved_user(engine, "pending@example.com")
    now = datetime(2026, 7, 13, 12, 0, 0)

    with UnitOfWork(engine) as uow:
        pending = uow.session.get(AppUser, pending_id)
        pending.status = "pending"
        service = WebSessionService(uow.session, absolute_hours=1, idle_minutes=10)
        revoked = service.create(approved_id, now=now)
        expired = service.create(approved_id, now=now - timedelta(hours=2))
        unapproved = service.create(pending_id, now=now)
        revoked_row = uow.session.get(WebSession, revoked.id)
        service.revoke(revoked_row, "logout", now=now)
        uow.commit()

    with UnitOfWork(engine) as uow:
        service = WebSessionService(uow.session, absolute_hours=1, idle_minutes=10)
        assert service.resolve(revoked.raw_token, now=now) is None
        assert service.resolve(expired.raw_token, now=now) is None
        assert service.resolve(unapproved.raw_token, now=now) is None
        assert service.resolve("unknown", now=now) is None


def test_revoke_all_invalidates_every_user_session(tmp_path):
    engine = init_db(str(tmp_path / "session-revoke-all.db"))
    user_id = _approved_user(engine)

    with UnitOfWork(engine) as uow:
        service = WebSessionService(uow.session)
        first = service.create(user_id)
        second = service.create(user_id)
        assert first.raw_token != second.raw_token
        assert service.revoke_all_for_user(user_id, "role_changed") == 2
        uow.commit()

    with UnitOfWork(engine) as uow:
        service = WebSessionService(uow.session)
        assert service.resolve(first.raw_token) is None
        assert service.resolve(second.raw_token) is None
