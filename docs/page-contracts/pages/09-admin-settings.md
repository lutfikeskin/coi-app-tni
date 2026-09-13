# Admin Settings contract

| Field | Value |
|---|---|
| Contract ID | `PC-09` |
| Surface type | Admin settings page |
| Route or entry point | `/admin/settings`, `/admin/settings/users/*`, `/admin/settings/usage/reset`, `/admin/settings/retention/*`, `/admin/settings/backup/*` |
| Roles | Admin with the relevant administrative capability |
| Current state | Available in the web application |
| Backend sources | `web/routes/settings.py`, `web/templates/pages/settings.html`, `web/templates/fragments/settings_*.html`, `core/application/admin_service.py`, `core/backup_bundle.py` |

## Goal and boundaries

Manage pending user access, view extraction configuration and usage, purge retained telemetry or audit events, and prepare a unified backup for download. The current web page does not expose secret editing or backup restore/import.

## Current behavior

- `GET /admin/settings` loads pending/recent users, Gemini configured status and model names, daily usage, retention days, and any prepared backup for the current web session.
- `POST /admin/settings/users/{user_id}/{approve|deny}` updates user status and refreshes the users fragment. Unknown actions, missing users, and conflicts produce an error notice.
- `POST /admin/settings/usage/reset` requires `confirm=reset`, updates the usage meter, invalidates the shell usage cache, and refreshes the usage fragment.
- `POST /admin/settings/retention/{telemetry|audit}` requires a matching confirmation value and purges the selected data through the admin service.
- `POST /admin/settings/backup/prepare` creates a unified backup file and stores its path/token server-side for the current session. `GET /admin/settings/backup/{token}/download` returns it once, records the export, and clears it. `POST .../discard` clears a prepared file.

## States and failures

Each section reports current data or an error notice. User actions, usage reset, retention cleanup, and backup prepare/discard return targeted fragments with status codes. A missing or expired backup token returns not found. The page never reports restore/import controls that are absent from the current routes.

## Data, security, and accessibility

Each route enforces the corresponding admin capability and CSRF protects posts. API keys, OAuth credentials, provider responses, and backup bytes are not rendered in page context or logs. Downloads are private, no-store, and `nosniff`; prepared backups are session scoped and cleared after download/discard. Use section headings, labeled confirmations, keyboard-operable buttons, announced notices, and responsive stacked sections.

## Dependencies

Uses PC-01 for the shell and FC-06 for backup preparation/download. Audit and telemetry services own the records affected by retention cleanup.
