"""Bell badge, inbox, open, and read-all; a web cancellation reaches the admin."""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import core.history_model  # noqa: F401
from core.application.notifications import NotificationService
from core.application.web_sessions import WebSessionService
from core.database import AppUser, Notification, Policy, WebSession, init_db
from core.platform.unit_of_work import UnitOfWork
from web.app import create_app
from web.routes.notifications import _safe_local_path
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _setup(monkeypatch, tmp_path):
    db_path = tmp_path / "notifications-web.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    engine = init_db(str(db_path))
    with UnitOfWork(engine) as uow:
        admin = AppUser(email="admin@example.com", role="admin", status="approved")
        operator = AppUser(email="op@example.com", role="user", status="approved")
        uow.session.add_all([admin, operator])
        uow.session.flush()
        policy = Policy(
            policy_number="NTF-9", insured_name="Fleet LLC", updated_at=datetime.utcnow()
        )
        uow.session.add(policy)
        uow.session.flush()
        sessions = {
            "admin": WebSessionService(uow.session).create(int(admin.id)),
            "operator": WebSessionService(uow.session).create(int(operator.id)),
        }
        ids = {"admin": int(admin.id), "operator": int(operator.id), "policy": int(policy.id)}
        uow.commit()
    return engine, sessions, ids


def test_badge_inbox_open_and_read_all(monkeypatch, tmp_path):
    engine, sessions, ids = _setup(monkeypatch, tmp_path)
    with UnitOfWork(engine) as uow:
        service = NotificationService(uow.session)
        for index in range(2):
            service.notify(
                recipients=[ids["admin"]],
                kind="policy.canceled",
                title=f"Policy NTF-{index} canceled",
                body="Fleet LLC.",
                link_path=f"/database/policies/{ids['policy']}",
                dedupe_key=f"k-{index}",
            )
        uow.commit()
        first_id = uow.session.query(Notification.id).order_by(Notification.id).first()[0]
        before = (
            uow.session.query(WebSession.idle_expires_at)
            .filter_by(app_user_id=ids["admin"])
            .scalar()
        )

    admin = sessions["admin"]
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        page = client.get("/dashboard")
        assert 'id="notification-bell"' in page.text
        assert 'hx-get="/notifications/badge"' in page.text
        assert "Notifications, 2 unread" in page.text  # rendered with the page
        # The bell opens a popover that loads its list only when opened.
        assert 'popovertarget="notification-panel"' in page.text
        assert 'id="notification-panel" class="notification-popover" popover' in page.text
        assert 'hx-trigger="notifications:open"' in page.text
        assert "Policy NTF-1 canceled" not in page.text

        badge = client.get("/notifications/badge", headers={"HX-Request": "true"})
        assert badge.status_code == 200
        assert "2 unread" in badge.text
        assert badge.headers["Cache-Control"] == "no-store"

        inbox = client.get("/notifications")
        assert "Policy NTF-1 canceled" in inbox.text
        assert "Unread (2)" in inbox.text

        opened = client.post(
            f"/notifications/{first_id}/open",
            data={"_csrf": admin.csrf_token},
            headers={"X-CSRF-Token": admin.csrf_token},
            follow_redirects=False,
        )
        assert opened.status_code == 303
        assert opened.headers["location"] == f"/database/policies/{ids['policy']}"
        assert "1 unread" in client.get("/notifications/badge").text

        client.cookies.set("coi_session", sessions["operator"].raw_token)
        not_theirs = client.post(
            f"/notifications/{first_id}/open",
            data={"_csrf": sessions["operator"].csrf_token},
            headers={"X-CSRF-Token": sessions["operator"].csrf_token},
            follow_redirects=False,
        )
        assert not_theirs.status_code == 404

        client.cookies.set("coi_session", admin.raw_token)
        client.post(
            "/notifications/read-all",
            data={"_csrf": admin.csrf_token},
            headers={"X-CSRF-Token": admin.csrf_token},
        )
        assert "unread" not in client.get("/notifications/badge").text

    with UnitOfWork(engine) as uow:
        after = (
            uow.session.query(WebSession.idle_expires_at)
            .filter_by(app_user_id=ids["admin"])
            .scalar()
        )
    # The dashboard and inbox visits may slide the timeout; the badge alone must not.
    assert after >= before


def test_badge_polling_alone_never_extends_the_session(monkeypatch, tmp_path):
    engine, sessions, ids = _setup(monkeypatch, tmp_path)
    with UnitOfWork(engine) as uow:
        row = uow.session.query(WebSession).filter_by(app_user_id=ids["admin"]).one()
        row.last_seen_at = datetime(2026, 1, 1)  # long ago: any real request would slide it
        stale_expiry = datetime(2099, 1, 1)
        row.idle_expires_at = stale_expiry
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", sessions["admin"].raw_token)
        assert client.get("/notifications/badge").status_code == 200

    with UnitOfWork(engine) as uow:
        row = uow.session.query(WebSession).filter_by(app_user_id=ids["admin"]).one()
        assert row.last_seen_at == datetime(2026, 1, 1)
        assert row.idle_expires_at == stale_expiry


def test_open_redirects_only_to_local_paths():
    assert _safe_local_path("/database/policies/1") == "/database/policies/1"
    for hostile in ("//evil.example", "https://evil.example", "", None, "/\\evil.example"):
        assert _safe_local_path(hostile) == "/notifications"


def test_cancelling_on_the_web_notifies_the_admin_not_the_actor(monkeypatch, tmp_path):
    engine, sessions, ids = _setup(monkeypatch, tmp_path)
    operator = sessions["operator"]
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", operator.raw_token)
        response = client.post(
            f"/database/policies/{ids['policy']}/cancel",
            data={
                "_csrf": operator.csrf_token,
                "version": "1",
                "idempotency_key": "web-ntf-1",
                "reason_code": "insured_request",
                "effective_date": "2026-09-01",
                "comment": "Insured asked to cancel.",
            },
            headers={"X-CSRF-Token": operator.csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303

    with UnitOfWork(engine) as uow:
        rows = [(row.recipient_user_id, row.kind) for row in uow.session.query(Notification)]
    assert rows == [(ids["admin"], "policy.canceled")]


def test_poll_interval_setting_defaults_and_bounds():
    base = {"WEB_ENVIRONMENT": "development"}
    assert WebSettings.from_env(base).notification_poll_seconds == 120
    assert (
        WebSettings.from_env(
            {**base, "WEB_NOTIFICATION_POLL_SECONDS": "300"}
        ).notification_poll_seconds
        == 300
    )
    for invalid in ("10", "3601", "0", "soon"):
        with pytest.raises(ValueError, match="WEB_NOTIFICATION_POLL_SECONDS"):
            WebSettings.from_env({**base, "WEB_NOTIFICATION_POLL_SECONDS": invalid})


def test_bell_is_driven_by_the_visibility_script_with_the_configured_interval(
    monkeypatch, tmp_path
):
    _, sessions, _ = _setup(monkeypatch, tmp_path)
    slow = WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        notification_poll_seconds=300,
    )
    with TestClient(create_app(slow, rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", sessions["admin"].raw_token)
        page = client.get("/dashboard")
    assert 'data-poll-seconds="300"' in page.text
    assert 'hx-trigger="notifications:refresh"' in page.text
    assert "every 60s" not in page.text
    assert "/static/js/notification-bell.js" in page.text


def test_popover_panel_groups_filters_and_marks_all_read(monkeypatch, tmp_path):
    engine, sessions, ids = _setup(monkeypatch, tmp_path)
    with UnitOfWork(engine) as uow:
        service = NotificationService(uow.session)
        for index, kind in enumerate(("policy.canceled", "policy.reinstated")):
            service.notify(
                recipients=[ids["admin"]],
                kind=kind,
                title=f"Popover item {index}",
                body="Fleet LLC.",
                link_path=f"/database/policies/{ids['policy']}",
                dedupe_key=f"p-{index}",
            )
        uow.session.flush()
        older = uow.session.query(Notification).filter_by(title="Popover item 1").one()
        older.created_at = datetime(2026, 1, 15, 17, 0)
        older.read_at = datetime(2026, 1, 15, 18, 0)
        uow.commit()

    admin = sessions["admin"]
    htmx = {"HX-Request": "true"}
    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", admin.raw_token)
        panel = client.get("/notifications/panel", headers=htmx)
        assert panel.status_code == 200
        assert "<html" not in panel.text.lower()
        assert panel.headers["Cache-Control"] == "no-store"
        assert "Popover item 0" in panel.text and "Popover item 1" in panel.text
        assert ">Today<" in panel.text and ">Earlier<" in panel.text
        assert "notification-tone-danger" in panel.text
        assert "notification-tone-success" in panel.text
        assert "Jan 15, 2026" in panel.text
        assert 'title="Jan 15, 2026 · 12:00 PM ET"' in panel.text
        assert 'hx-post="/notifications/read-all"' in panel.text
        assert "View all notifications" in panel.text

        unread = client.get("/notifications/panel?unread=1", headers=htmx)
        assert "Popover item 0" in unread.text
        assert "Popover item 1" not in unread.text

        cleared = client.post(
            "/notifications/read-all",
            data={"_csrf": admin.csrf_token, "unread": "1"},
            headers={"X-CSRF-Token": admin.csrf_token, **htmx},
        )
        assert cleared.status_code == 200
        assert (
            "You&#39;re all caught up." in cleared.text or "You're all caught up." in cleared.text
        )
        assert 'id="notification-bell"' in cleared.text
        assert 'hx-swap-oob="outerHTML"' in cleared.text
        assert (
            "unread"
            not in cleared.text.split('id="notification-bell"', 1)[1].split("</span>", 1)[0]
        )
        assert 'hx-post="/notifications/read-all"' not in cleared.text

        inbox = client.get("/notifications")
        assert "notification-group-label" in inbox.text
        assert "Popover item 0" in inbox.text


def test_when_labels_and_groups_use_eastern_days():
    from core.application.notifications import NotificationView
    from web.presenters.notifications import present_notification_groups, when_label

    # 9:30 PM Eastern on Sep 29 is 01:30 UTC on Sep 30.
    now = datetime(2026, 9, 30, 1, 30)
    assert when_label(datetime(2026, 9, 30, 1, 29, 40), now) == "Just now"
    assert when_label(datetime(2026, 9, 30, 1, 5), now) == "25 min ago"
    assert when_label(datetime(2026, 9, 29, 13, 0), now) == "12 h ago"
    assert when_label(datetime(2026, 9, 29, 3, 15), now) == "Yesterday, 11:15 PM"
    assert when_label(datetime(2026, 9, 1, 16, 0), now) == "Sep 1, 12:00 PM"
    assert when_label(datetime(2025, 12, 1, 16, 0), now) == "Dec 1, 2025"

    def view(i, created_at, kind="policy.canceled"):
        return NotificationView(
            id=i,
            kind=kind,
            title=f"t{i}",
            body="",
            link_path="/",
            created_at=created_at,
            read=False,
        )

    groups = present_notification_groups(
        [
            view(1, datetime(2026, 9, 30, 1, 0)),
            view(2, datetime(2026, 9, 29, 3, 15), kind="policy.bitrix_canceled"),
            view(3, datetime(2026, 9, 1, 16, 0), kind="something.new"),
        ],
        now=now,
    )
    assert [(g.label, [r.title for r in g.rows]) for g in groups] == [
        ("Today", ["t1"]),
        ("Yesterday", ["t2"]),
        ("Earlier", ["t3"]),
    ]
    assert (groups[1].rows[0].icon, groups[1].rows[0].tone) == ("alert", "warning")
    assert (groups[2].rows[0].icon, groups[2].rows[0].tone) == ("bell", "neutral")
    assert groups[0].rows[0].open_action == "/notifications/1/open"
