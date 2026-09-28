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

- `GET /admin/settings` loads pending/recent users, Gemini configured status and model names, daily usage, and retention days.
- `POST /admin/settings/users/{user_id}/{approve|deny}` updates user status and refreshes the users fragment. Unknown actions, missing users, and conflicts produce an error notice.
- `POST /admin/settings/usage/reset` requires `confirm=reset`, updates the usage meter, invalidates the shell usage cache, and refreshes the usage fragment.
- `POST /admin/settings/retention/{telemetry|audit}` requires a matching confirmation value and purges the selected data through the admin service.

## States and failures

Each section reports current data or an error notice. User actions, usage reset, and retention cleanup return targeted fragments with status codes.

## Data, security, and accessibility

Each route enforces the corresponding admin capability and CSRF protects posts. User access changes, usage reset, and retention cleanup also require a sign-in within `WEB_RECENT_AUTH_MINUTES`; an older session is sent through sign-in again and returns to the page. When Google reports the sign-in time (`auth_time`), a re-sign-in older than the window is refused. API keys, OAuth credentials, and provider responses are not rendered in page context or logs. Use section headings, labeled confirmations, keyboard-operable buttons, announced notices, and responsive stacked sections.

## Dependencies

Uses PC-01 for the shell. Audit and telemetry services own the records affected by retention cleanup.
