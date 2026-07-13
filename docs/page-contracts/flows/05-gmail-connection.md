# Gmail connection flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-05` |
| Surface type | Cross-page provider authorization flow |
| Route or entry point | Shell or Create COI connect/disconnect action and OAuth callback |
| Roles | Operator, admin |
| Migration wave | 0 foundation, 4 delivery use |
| Status | Baselined |
| Backend sources | `views/coi/gmail_draft_ui.py`, `views/coi/page_context.py`, `core/application/auth_workflow.py`, `core/gmail_credentials.py` |

## Goal and boundaries

Connect the signed-in application user to a server-managed Gmail authorization for COI draft creation, report status, and safely disconnect or recover invalid credentials. Gmail authorization never signs the user into the application and OAuth credentials never reach frontend persistence.

## Parity baseline

Show configured/unconfigured and connected/disconnected/invalid state; build connect URL with protected state; process callback success/error; associate credential with current user; disconnect; surface invalid-grant recovery; keep Gmail credentials excluded from downloadable backups.

## Server-rendered UX improvements

Use a dedicated callback/status route with return-to context, explicit account identity where safe, reconnect guidance, and a durable status component shared by shell and COI. Do not render raw provider error details or tokens.

## Information architecture and visual elements

Compact shell status plus expanded connection panel: connection state, safe account label, connect/reconnect/disconnect action, purpose explanation, and error/retry guidance. Reusable candidates: `GmailStatus`, `ProviderConnectionPanel`, `OAuthCallbackStatus`, `DisconnectConfirmation`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Connect | App authenticated + OAuth configured | Redirect to Google | Protected state/PKCE/session context | Configuration failure stays in app with guidance |
| Callback | Valid current user/state/code | Connected status and return context | Encrypted credential stored/audited | Invalid/expired/replayed state is rejected |
| Reconnect | Invalid/disconnected | New authorization attempt | Replace/refresh credential safely | Existing state remains explicit until success |
| Disconnect | Connected + confirmation | Disconnected status | Credential invalidated/deleted and audited | UI refreshes authoritative status on failure |

## User flows

Primary: initiate from COI → provider consent → callback → return to COI with draft action enabled. Alternatives: initiate from shell; cancel consent; invalid/replayed callback; invalid grant detected during delivery; reconnect; disconnect.

## State model

Provider unconfigured, disconnected, connecting/redirecting, callback processing, connected, invalid, reconnecting, disconnect confirmation, disconnecting, and error. Preserve a safe return route, not unsaved secret/form payload. Callback is single-use and refresh-safe.

## Data and validation

Display connection status and safe account identity/last-updated metadata if available. Backend owns OAuth client configuration, state, redirect validation, code exchange, encryption, refresh, invalidation, credential association, and backup exclusion.

## Backend and HTTP trace

- Services: `AppRuntime.auth_workflow()`, Gmail credential service, COI draft operations for usage-time invalidation.
- Capabilities: connection status; begin authorization with safe return context; complete callback; disconnect; reconnect.
- OAuth tokens and client secrets are never API response fields.

## Security, audit, telemetry, and performance

Require authenticated user binding, exact redirect allowlist, signed/expiring one-time state, PKCE where supported, encrypted server storage, least Gmail scopes, CSRF protection, and sanitized errors. Audit connect/disconnect/invalidations without tokens. Callback and status endpoints remain lightweight.

## Accessibility and responsive behavior

Provider state and outcome are announced; connect/disconnect controls have explicit names; disconnect confirmation states impact; callback page has heading and safe next action. Status cannot rely on icon/color alone and fits shell/mobile layouts.

## Acceptance criteria and parity checklist

- [ ] Configured, disconnected, connecting, connected, invalid, reconnect, and disconnect states are covered.
- [ ] Application auth and Gmail auth are clearly distinct.
- [ ] Callback state is one-time, expiring, and return routes are safe.
- [ ] Tokens/secrets never reach browser persistence, logs, audit, or backups.
- [ ] Invalid-grant recovery returns to an actionable state.
- [ ] Shell and COI use one status contract.

## Dependencies, sources, and decisions

Used by PC-01, PC-05, and FC-04. Exact OAuth session/cookie implementation and return-context encoding await Wave 0 security architecture.
