# Admin Settings contract

| Field | Value |
|---|---|
| Contract ID | `PC-09` |
| Surface type | Admin settings page |
| Route or entry point | `/admin/settings`, `/admin/settings/users/*`, `/admin/settings/usage/reset`, `/admin/settings/retention/*` |
| Roles | Admin with the relevant administrative capability |
| Current state | Available in the web application |
| Backend sources | `web/routes/settings.py`, `web/templates/pages/settings.html`, `web/templates/fragments/settings_*.html`, `core/application/admin_service.py` |

## Goal and boundaries

Manage pending user access, view extraction configuration and usage, and purge retained telemetry or audit events. The page does not expose secret editing, backups, or restore; database and object-storage backups belong to the hosting environment (see [Operations](../../OPERATIONS.md#backups-restore-and-incidents)).

## Current behavior

- `GET /admin/settings?section={users|extraction|usage|retention}` shows one section beside a side menu; an unknown or missing section shows Users. Users lists pending requests (with the request time in Eastern time) and recent app users; Extraction shows Gemini configured status and model names; Usage shows today's calls and estimated cost; Retention shows each retention period and how many older records a cleanup would delete, counted with the same filter the cleanup uses.
- `POST /admin/settings/users/{user_id}/{approve|deny}` updates user status and refreshes the users fragment and, out of band, the side menu's pending count. Deny asks for confirmation first because the page cannot undo it. Unknown actions, missing users, and conflicts produce an error notice.
- `POST /admin/settings/usage/reset` requires `confirm=reset`, deletes all recorded API usage (not only today's, which also empties the LLM usage history on Telemetry), invalidates the shell usage cache, and refreshes the usage fragment. The confirmation wording says this.
- `POST /admin/settings/retention/{telemetry|audit}` requires a matching confirmation value and purges the selected data through the admin service.

## States and failures

Each section reports current data or an error notice. User actions, usage reset, and retention cleanup return targeted fragments with status codes.

## Data, security, and accessibility

Each route enforces the corresponding admin capability and CSRF protects posts. User access changes, usage reset, and retention cleanup also require a sign-in within `WEB_RECENT_AUTH_MINUTES`; an older session is sent through sign-in again and returns to the page. When Google reports the sign-in time (`auth_time`), a re-sign-in older than the window is refused. API keys, OAuth credentials, and provider responses are not rendered in page context or logs. Use section headings, labeled confirmations, keyboard-operable buttons, announced notices, and responsive stacked sections.

## Dependencies

Uses PC-01 for the shell. Audit and telemetry services own the records affected by retention cleanup.
