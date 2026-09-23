# Gmail connection flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-05` |
| Surface type | Cross-page Gmail authorization |
| Route or entry point | `/gmail/status`, `/gmail/connect`, `/gmail/callback`, `/gmail/disconnect` |
| Roles | Operator and admin with `GMAIL_CONNECT` |
| Current state | Shared web authorization flow |
| Backend sources | `web/routes/gmail.py`, `web/presenters/gmail.py`, `core/application/auth_workflow.py`, `core/gmail_credentials.py` |

## Goal and boundaries

Connect the authenticated application user to Gmail for COI draft creation. The usual entry is Google sign-in (PC-00), which requests the Gmail scope alongside identity and hands a new grant to this flow's credential store. The routes below remain for reconnecting after a declined scope, a revoked or invalid grant, or a disconnect. Gmail authorization does not grant application access, and OAuth credentials remain server-side.

## Current behavior

- `GET /gmail/status` returns the Gmail status fragment for the current user.
- `POST /gmail/connect` accepts only `/dashboard` or `/coi/create` as a return route, records the start event, and redirects to Google when OAuth configuration and the user Google identity are available.
- `GET /gmail/callback` validates the provider response and server-bound state, stores encrypted authorization for the current user, invalidates the shell status cache, records the outcome, and redirects to the safe return route.
- `POST /gmail/disconnect` requires `confirm=disconnect`, removes/invalidate credentials through the auth workflow, invalidates cached status, and redirects with a result indicator.

## States and failures

Configured/unconfigured, disconnected, connected, connecting, cancelled, identity unavailable, callback error, and disconnect error are represented by status/result indicators. Missing configuration, missing Google identity, provider cancellation, invalid state, and provider failure do not leak raw provider details or tokens.

## Data, security, and accessibility

The auth workflow owns redirect configuration, state, code exchange, encryption, credential association, invalidation, and audit. `GMAIL_CONNECT` protects every route; POSTs are CSRF protected. Return routes are allowlisted. Credentials, tokens, and client secrets never enter HTML, logs, audit metadata, or backup content. Status fragments provide text labels, announced outcomes, explicit connect/disconnect controls, and safe retry guidance.

## Dependencies

Used by PC-00 (stores the sign-in grant), PC-01, PC-05, and FC-04. Application sign-in remains PC-00.
