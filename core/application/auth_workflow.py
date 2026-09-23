"""Framework-neutral auth and Gmail OAuth persistence workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.app_auth import AuthConfig, get_or_create_login_user
from core.audit import AuditActor, AuditService
from core.database import AppUser
from core.gmail_credentials import GmailAuthorizationRequired, GmailCredentialService
from core.gmail_service import (
    GMAIL_COMPOSE_SCOPE,
    GMAIL_CONNECT_SCOPES,
    GMAIL_OAUTH_PURPOSE,
    GmailOAuthConfig,
    build_authorization_url,
    consume_oauth_state,
    create_oauth_state,
    exchange_code_for_credentials,
    invalidate_gmail_service_cache,
    verify_google_identity,
)


@dataclass(frozen=True)
class LoginResolution:
    user: AppUser
    prior_status: str | None


@dataclass(frozen=True)
class GmailAuthorizationResult:
    credentials: dict[str, Any]
    identity: dict[str, Any]
    redirect_after: str | None


class AuthWorkflowService:
    """Application service for login persistence and auth audit events."""

    def __init__(self, session) -> None:
        self.session = session
        self.audit = AuditService(session)

    def current_user(self, app_user_id: int) -> AppUser | None:
        return self.session.get(AppUser, app_user_id)

    def record_auth_event(
        self,
        action: str,
        outcome: str,
        *,
        actor: AuditActor | None = None,
        object_id: int | None = None,
        metadata: dict | None = None,
    ) -> None:
        self.audit.record(
            action,
            category="authentication",
            outcome=outcome,
            actor=actor,
            object_type="app_user" if object_id is not None else None,
            object_id=object_id,
            metadata=metadata,
        )

    def resolve_google_login(
        self,
        *,
        email: str,
        name: str,
        google_subject: str,
        google_issuer: str,
        config: AuthConfig,
    ) -> LoginResolution:
        prior_user = None
        if google_subject:
            prior_user = (
                self.session.query(AppUser)
                .filter(AppUser.google_subject == google_subject)
                .one_or_none()
            )
        if prior_user is None:
            prior_user = self.session.query(AppUser).filter(AppUser.email == email).one_or_none()
        prior_status = prior_user.status if prior_user is not None else None
        user = get_or_create_login_user(
            self.session,
            email=email,
            name=name,
            google_subject=google_subject,
            google_issuer=google_issuer,
            config=config,
        )
        return LoginResolution(user=user, prior_status=prior_status)

    def build_gmail_connect_url(
        self,
        *,
        gmail_config: GmailOAuthConfig,
        app_user_email: str = "",
        force_consent: bool = True,
        redirect_after: str | None = "Create COI",
        app_user_id: int | None = None,
        web_session_id: int | None = None,
    ) -> str:
        authorization_url, generated_state, code_verifier = build_authorization_url(
            config=gmail_config,
            scopes=GMAIL_CONNECT_SCOPES,
            force_consent=force_consent,
        )
        create_oauth_state(
            self.session,
            state=generated_state,
            email=app_user_email,
            purpose=GMAIL_OAUTH_PURPOSE,
            redirect_after=redirect_after,
            code_verifier=code_verifier,
            app_user_id=app_user_id,
            web_session_id=web_session_id,
            ttl_minutes=15,
        )
        return authorization_url

    def disconnect_gmail(
        self,
        *,
        app_user_id: int,
        encryption_key: str,
        oauth_config: GmailOAuthConfig,
        actor: AuditActor | None = None,
    ) -> bool:
        revoked = GmailCredentialService(
            self.session,
            encryption_key=encryption_key,
            oauth_config=oauth_config,
        ).disconnect(app_user_id)
        self.audit.record(
            "gmail.disconnect",
            category="authentication",
            outcome="success" if revoked else "partial_success",
            actor=actor,
            object_type="app_user",
            object_id=app_user_id,
            metadata={"provider": "google", "revoked_google_token": revoked},
        )
        return revoked

    def store_gmail_authorization(
        self,
        *,
        code: str,
        state: str,
        gmail_config: GmailOAuthConfig,
        app_user_id: int,
        expected_email: str,
        expected_subject: str,
        encryption_key: str,
        web_session_id: int | None = None,
    ) -> GmailAuthorizationResult:
        oauth_state = consume_oauth_state(
            self.session,
            state=state,
            purpose=GMAIL_OAUTH_PURPOSE,
            app_user_id=app_user_id,
            web_session_id=web_session_id,
        )
        credentials = exchange_code_for_credentials(
            config=gmail_config,
            code=code,
            state=state,
            code_verifier=oauth_state.code_verifier,
            scopes=GMAIL_CONNECT_SCOPES,
        )
        identity = verify_google_identity(credentials, client_id=gmail_config.client_id)
        GmailCredentialService(
            self.session,
            encryption_key=encryption_key,
            oauth_config=gmail_config,
        ).store_authorization(
            app_user_id=app_user_id,
            expected_email=expected_email,
            expected_subject=expected_subject,
            credentials_info=credentials,
            identity=identity,
        )
        return GmailAuthorizationResult(
            credentials=credentials,
            identity=identity,
            redirect_after=oauth_state.redirect_after,
        )

    def store_login_gmail_authorization(
        self,
        *,
        app_user_id: int,
        expected_email: str,
        expected_subject: str,
        gmail_config: GmailOAuthConfig,
        encryption_key: str,
        identity: dict[str, str],
        access_token: str | None,
        refresh_token: str,
        granted_scopes: tuple[str, ...],
    ) -> None:
        """Persist a Gmail grant obtained during Google sign-in.

        The identity token was already verified by the OIDC login path, so
        only the scope set and the refresh token are checked here.
        """
        if GMAIL_COMPOSE_SCOPE not in granted_scopes:
            raise GmailAuthorizationRequired("Google did not grant Gmail draft access.")
        credentials_info = {
            "token": access_token,
            "refresh_token": refresh_token,
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": gmail_config.client_id,
            "client_secret": gmail_config.client_secret,
            "scopes": sorted(set(granted_scopes)),
        }
        GmailCredentialService(
            self.session,
            encryption_key=encryption_key,
            oauth_config=gmail_config,
        ).store_authorization(
            app_user_id=app_user_id,
            expected_email=expected_email,
            expected_subject=expected_subject,
            credentials_info=credentials_info,
            identity=identity,
        )

    @staticmethod
    def invalidate_gmail_cache(session_state) -> None:
        invalidate_gmail_service_cache(session_state)
