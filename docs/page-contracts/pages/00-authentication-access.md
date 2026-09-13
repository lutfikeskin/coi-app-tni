# Authentication and access contract

| Field | Value |
|---|---|
| Contract ID | `PC-00` |
| Surface type | Sign-in and access-status pages |
| Route or entry point | `/`, `/auth/login`, `/auth/callback`, `/auth/local-login`, `/auth/logout` |
| Roles | Anonymous, pending, denied, operator, admin |
| Current state | Available in the web application |
| Backend sources | `web/routes/auth.py`, `web/security/google_oidc.py`, `web/security/return_to.py`, `core/application/auth_workflow.py`, `core/app_auth.py` |

## Goal and boundaries

Authenticate a user, resolve the application account and role, and route approved users to the product while keeping pending and denied users outside product data. Google OIDC is the configured identity path. Local password login exists only when enabled outside production. Gmail authorization is separate and documented by FC-05.

## Current behavior

- `GET /` renders sign-in when no session exists. It reports whether Google or local development login is configured and accepts a safe `next` target.
- `GET /auth/login` creates a short-lived, browser-bound authorization attempt with state, nonce, and PKCE data, then redirects to Google.
- `GET /auth/callback` consumes the one-time attempt, verifies the identity, resolves account status, records the outcome, and creates a session only for approved users. Pending and denied users receive dedicated status pages.
- `POST /auth/local-login` validates the login CSRF token and configured password, then creates a local session only outside production. `POST /auth/logout` clears the web session and returns to sign-in.

## States and failures

The sign-in surface covers unconfigured provider, loading/redirect, callback success, pending, denied, invalid/expired attempt, provider verification failure, invalid local credential, and logout. Errors use generic text and never reveal expected credentials, tokens, or provider details. Safe return targets prevent open redirects.

## Security, audit, and accessibility

Session cookies are HTTP-only with configured secure/SameSite behavior. OAuth state is expiring, one-time, browser-bound, and paired with nonce/PKCE verification. Local login is CSRF checked and disabled in production. Authentication workflow records success, failure, denial, logout, and auto-approval outcomes without secrets. Use one main landmark, one heading, labeled actions, visible focus, keyboard submit, and focus on the status/error heading after callback.

## Dependencies

PC-01 wraps approved sessions. FC-05 handles Gmail credentials and does not grant application access.
