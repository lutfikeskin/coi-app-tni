"""Google OpenID Connect authorization-code and ID-token adapter."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.jose import JsonWebKey, jwt
from authlib.oidc.core import CodeIDToken

from core.gmail_service import GMAIL_COMPOSE_SCOPE
from web.settings import WebSettings

_LOGIN_SCOPES = "openid email profile"
_GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_GOOGLE_JWKS_ENDPOINT = "https://www.googleapis.com/oauth2/v3/certs"
_GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}


@dataclass(frozen=True)
class GoogleIdentity:
    email: str
    name: str
    subject: str
    issuer: str
    # Present only when sign-in also asked for Gmail access and Google issued
    # a new grant. Handed to the credential store, never rendered or logged.
    access_token: str | None = None
    refresh_token: str | None = None
    granted_scopes: tuple[str, ...] = ()
    # Naive UTC time of the actual Google sign-in. Google sends ``auth_time``
    # only when it is requested and "Session age claims" is enabled for the
    # OAuth client in Google Auth Platform; otherwise this is None.
    authenticated_at: datetime | None = None


def gmail_scope_granted(scopes: tuple[str, ...]) -> bool:
    return GMAIL_COMPOSE_SCOPE in scopes


def build_google_authorization_url(
    settings: WebSettings,
    *,
    state: str,
    code_challenge: str,
    nonce: str,
    request_gmail: bool = False,
    request_auth_time: bool = False,
) -> str:
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": _LOGIN_SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    if request_gmail:
        # Ask for Gmail drafts during sign-in so one consent screen covers
        # both. Google shows consent only while the scope is not yet granted
        # and returns a refresh token only with that first grant.
        params["scope"] = f"{_LOGIN_SCOPES} {GMAIL_COMPOSE_SCOPE}"
        params["access_type"] = "offline"
        params["include_granted_scopes"] = "true"
    if request_auth_time:
        # Google cannot force a password prompt; the sign-in age lets the app
        # refuse a re-sign-in that reused an old Google session.
        params["claims"] = json.dumps({"id_token": {"auth_time": {"essential": True}}})
    return f"{_GOOGLE_AUTHORIZATION_ENDPOINT}?{urlencode(params)}"


def _auth_time(value: object) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return datetime.fromtimestamp(value, tz=UTC).replace(tzinfo=None)


async def exchange_google_callback(
    settings: WebSettings,
    *,
    code: str,
    code_verifier: str,
    nonce: str,
) -> GoogleIdentity:
    async with AsyncOAuth2Client(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.google_redirect_uri,
        scope="openid email profile",
    ) as client:
        token = await client.fetch_token(
            _GOOGLE_TOKEN_ENDPOINT,
            code=code,
            code_verifier=code_verifier,
        )
    id_token = token.get("id_token")
    if not id_token:
        raise ValueError("Google did not return an identity token.")

    async with httpx.AsyncClient(timeout=10.0) as client:
        jwks_response = await client.get(_GOOGLE_JWKS_ENDPOINT)
        jwks_response.raise_for_status()
    claims = jwt.decode(
        id_token,
        JsonWebKey.import_key_set(jwks_response.json()),
        claims_cls=CodeIDToken,
        claims_options={
            "iss": {"essential": True, "values": list(_GOOGLE_ISSUERS)},
            "aud": {"essential": True, "value": settings.google_client_id},
            "sub": {"essential": True},
            "email": {"essential": True},
            "email_verified": {"essential": True, "value": True},
        },
        claims_params={"client_id": settings.google_client_id, "nonce": nonce},
    )
    claims.validate(leeway=60)
    if claims.get("iss") not in _GOOGLE_ISSUERS:
        raise ValueError("Google identity issuer is invalid.")
    if claims.get("aud") != settings.google_client_id:
        raise ValueError("Google identity audience is invalid.")
    if claims.get("email_verified") is not True:
        raise ValueError("Google email is not verified.")
    return GoogleIdentity(
        email=str(claims["email"]),
        name=str(claims.get("name") or ""),
        subject=str(claims["sub"]),
        issuer=str(claims["iss"]),
        access_token=str(token.get("access_token") or "") or None,
        refresh_token=str(token.get("refresh_token") or "") or None,
        granted_scopes=tuple(str(token.get("scope") or "").split()),
        authenticated_at=_auth_time(claims.get("auth_time")),
    )
