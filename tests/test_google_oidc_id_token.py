"""Google sign-in ID-token checks, run through the real authlib decoder.

The web auth tests replace ``exchange_google_callback`` as a whole, so they never
reach ``authlib.jose.jwt.decode`` or the ``CodeIDToken`` claims checks. These tests
sign real RS256 tokens and fake only the two HTTP calls (token endpoint and JWKS),
so an authlib upgrade that changes how ID tokens are validated shows up here.
"""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from authlib.jose import JsonWebKey, jwt
from authlib.jose.errors import JoseError
from joserfc.errors import JoseError as JoserfcError

from web.security import google_oidc
from web.settings import WebSettings

CLIENT_ID = "client-123.apps.googleusercontent.com"
NONCE = "nonce-abc"


@pytest.fixture(scope="module")
def signing_key():
    return JsonWebKey.generate_key("RSA", 2048, is_private=True, options={"kid": "k1"})


def _settings() -> WebSettings:
    return WebSettings(
        environment="test",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
        google_client_id=CLIENT_ID,
        google_client_secret="secret",
        google_redirect_uri="http://testserver/auth/google/callback",
    )


def _claims(**changes):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "1234567890",
        "email": "agent@example.com",
        "email_verified": True,
        "name": "Agent Example",
        "nonce": NONCE,
        "iat": now,
        "exp": now + 600,
        "auth_time": now - 5,
    }
    claims.update(changes)
    return {key: value for key, value in claims.items() if value is not None}


# What a rejected token raises: authlib's or joserfc's claim and signature errors
# (authlib.jose delegates to joserfc), or the adapter's own ValueError.
REJECTED = (JoseError, JoserfcError, ValueError)


def _exchange(monkeypatch, signing_key, claims, *, nonce=NONCE, signer=None):
    """Run the callback exchange; ``signer`` signs the token, ``signing_key`` is in JWKS."""
    id_token = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, signer or signing_key).decode(
        "ascii"
    )
    public_jwks = {"keys": [signing_key.as_dict(is_private=False)]}

    class FakeOAuthClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def fetch_token(self, *_args, **_kwargs):
            return {"id_token": id_token, "access_token": "access", "scope": "openid email"}

    class FakeHttpClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, url):
            request = httpx.Request("GET", url)
            return httpx.Response(200, json=public_jwks, request=request)

    monkeypatch.setattr(google_oidc, "AsyncOAuth2Client", FakeOAuthClient)
    monkeypatch.setattr(google_oidc.httpx, "AsyncClient", FakeHttpClient)
    return asyncio.run(
        google_oidc.exchange_google_callback(
            _settings(), code="code", code_verifier="verifier", nonce=nonce
        )
    )


def test_valid_id_token_signs_in(monkeypatch, signing_key):
    identity = _exchange(monkeypatch, signing_key, _claims())

    assert identity.email == "agent@example.com"
    assert identity.subject == "1234567890"
    assert identity.issuer == "https://accounts.google.com"
    assert identity.access_token == "access"
    assert identity.authenticated_at is not None


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "another-client.apps.googleusercontent.com"},
        {"iss": "https://evil.example.com"},
        {"email_verified": False},
        {"email": None},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
        {"nonce": "a-different-nonce"},
        {"nonce": None},
    ],
    ids=["audience", "issuer", "unverified-email", "no-email", "expired", "nonce", "no-nonce"],
)
def test_invalid_id_token_is_rejected(monkeypatch, signing_key, changes):
    with pytest.raises(REJECTED):
        _exchange(monkeypatch, signing_key, _claims(**changes))


def test_token_signed_by_another_key_is_rejected(monkeypatch, signing_key):
    other_key = JsonWebKey.generate_key("RSA", 2048, is_private=True, options={"kid": "k1"})

    with pytest.raises(REJECTED):
        _exchange(monkeypatch, signing_key, _claims(), signer=other_key)
