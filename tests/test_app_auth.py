import pytest

from core.app_auth import (
    ROLE_ADMIN,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_PENDING,
    AuthConfig,
    IdentityRebindError,
    approve_user,
    deny_user,
    get_or_create_login_user,
    parse_csv_config,
)
from core.database import AppUser


def test_parse_csv_config_handles_commas_semicolons_and_lists():
    assert parse_csv_config("A.com, b.com; c.com") == {"a.com", "b.com", "c.com"}
    assert parse_csv_config(["ADMIN@example.com", "ops@example.com;"]) == {
        "admin@example.com",
        "ops@example.com",
    }


def test_admin_email_is_auto_approved_and_admin(mock_db_session):
    user = get_or_create_login_user(
        mock_db_session,
        email="Owner@Example.com",
        name="Owner",
        config=AuthConfig(
            admin_emails={"owner@example.com"},
            auto_approved_domains=set(),
        ),
    )

    assert user.email == "owner@example.com"
    assert user.status == STATUS_APPROVED
    assert user.role == ROLE_ADMIN


def test_allowed_domain_is_auto_approved(mock_db_session):
    user = get_or_create_login_user(
        mock_db_session,
        email="agent@trusted.com",
        name="Agent",
        config=AuthConfig(
            admin_emails=set(),
            auto_approved_domains={"trusted.com"},
        ),
    )

    assert user.status == STATUS_APPROVED
    assert user.role == "user"
    assert user.approved_by == "AUTO_APPROVED_DOMAINS"


def test_external_domain_stays_pending_until_admin_approval(mock_db_session):
    user = get_or_create_login_user(
        mock_db_session,
        email="guest@external.com",
        name="Guest",
        config=AuthConfig(
            admin_emails=set(),
            auto_approved_domains={"trusted.com"},
        ),
    )

    assert user.status == STATUS_PENDING

    approved = approve_user(mock_db_session, user_id=user.id, approved_by="owner@example.com")
    assert approved.status == STATUS_APPROVED
    assert approved.approved_by == "owner@example.com"


def test_denied_user_is_not_auto_approved_by_domain_later(mock_db_session):
    user = AppUser(email="blocked@trusted.com", domain="trusted.com", status=STATUS_PENDING)
    mock_db_session.add(user)
    mock_db_session.commit()

    deny_user(mock_db_session, user_id=user.id, denied_by="owner@example.com")
    user = get_or_create_login_user(
        mock_db_session,
        email="blocked@trusted.com",
        name="Blocked",
        config=AuthConfig(
            admin_emails=set(),
            auto_approved_domains={"trusted.com"},
        ),
    )

    assert user.status == STATUS_DENIED


def test_google_subject_links_existing_user_and_tracks_email_change(mock_db_session):
    config = AuthConfig(admin_emails=set(), auto_approved_domains={"trusted.com"})
    user = get_or_create_login_user(
        mock_db_session,
        email="old@trusted.com",
        name="Agent",
        google_subject="google-subject-1",
        google_issuer="https://accounts.google.com",
        config=config,
    )

    linked = get_or_create_login_user(
        mock_db_session,
        email="new@trusted.com",
        name="Agent",
        google_subject="google-subject-1",
        google_issuer="https://accounts.google.com",
        config=config,
    )

    assert linked.id == user.id
    assert linked.email == "new@trusted.com"
    assert linked.google_subject == "google-subject-1"


def test_email_match_cannot_rebind_an_account_to_a_new_google_subject(mock_db_session):
    config = AuthConfig(admin_emails={"owner@example.com"}, auto_approved_domains=set())
    original = get_or_create_login_user(
        mock_db_session,
        email="owner@example.com",
        name="Owner",
        google_subject="google-subject-original",
        google_issuer="https://accounts.google.com",
        config=config,
    )

    with pytest.raises(IdentityRebindError):
        get_or_create_login_user(
            mock_db_session,
            email="owner@example.com",
            name="Someone New",
            google_subject="google-subject-newcomer",
            google_issuer="https://accounts.google.com",
            config=config,
        )

    mock_db_session.rollback()
    stored = mock_db_session.get(AppUser, original.id)
    assert stored.google_subject == "google-subject-original"
    assert mock_db_session.query(AppUser).count() == 1


def test_email_match_still_binds_a_legacy_account_without_a_subject(mock_db_session):
    config = AuthConfig(admin_emails=set(), auto_approved_domains={"trusted.com"})
    legacy = get_or_create_login_user(
        mock_db_session, email="legacy@trusted.com", name="Legacy", config=config
    )
    assert legacy.google_subject is None

    bound = get_or_create_login_user(
        mock_db_session,
        email="legacy@trusted.com",
        name="Legacy",
        google_subject="google-subject-legacy",
        google_issuer="https://accounts.google.com",
        config=config,
    )

    assert bound.id == legacy.id
    assert bound.google_subject == "google-subject-legacy"
