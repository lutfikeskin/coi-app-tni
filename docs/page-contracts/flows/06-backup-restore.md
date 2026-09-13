# Backup export and restore boundary

| Field | Value |
|---|---|
| Contract ID | `FC-06` |
| Surface | Settings Backup section |
| Entry point | `/admin/settings` |
| Capability | `ADMIN_BACKUP` |
| Current state | Backup export is available; restore/import has no web route |
| Sources | `web/routes/settings.py`, `web/templates/fragments/settings_backup.html`, `core/application/backup_service.py`, `core/application/prepared_backup_store.py` |

## Current behavior

An administrator prepares a sanitized ZIP containing application data, the COI holder library, and telemetry tables. Gmail credentials are excluded. Preparation runs synchronously and enforces a 200 MiB output limit. The service writes the ZIP under `.cache/backups`; the browser receives only its filename, size, status, and download token.

The prepared-backup registry is process-local and keyed by the authenticated web-session ID. A session has one prepared backup; preparing another removes the previous file. Entries expire after 30 minutes. A different web session, another process, a process restart, a missing file, or an expired token makes the download unavailable. The current registry is not shared across Uvicorn workers.

## Routes and outcomes

| Action | Route | Result |
|---|---|---|
| Prepare | `POST /admin/settings/backup/prepare` | Returns the Backup fragment with filename, size, Download, and Discard controls; service errors return an error notice |
| Download | `GET /admin/settings/backup/{token}/download` | Returns an attachment ZIP, records the export audit event, and clears the prepared file |
| Discard | `POST /admin/settings/backup/discard` | Clears the matching session/token entry and file; an unavailable token returns a not-found notice |

Downloads use `Cache-Control: private, no-store`, `nosniff`, and a safe attachment filename. Missing, expired, or foreign-session tokens return 404. A successful download consumes the prepared backup; the operator prepares it again for another download. Backup export records the source and byte count without document or credential values.

## Restore and recovery

The current Settings page has no backup upload, import preview, or restore confirmation controls. Backend import services exist in `core/application/backup_service.py`, `core/backup_bundle.py`, and `core/db_import.py`; their existence does not make restore a browser workflow. PostgreSQL recovery and one-time legacy conversion follow the operator procedures in [Operations](../../OPERATIONS.md), with a reviewed source, explicit target, and isolated validation before a real restore.

## Security and interaction

Every backup route requires `ADMIN_BACKUP`; preparation and discard also require CSRF. The token is bound to the authenticated session rather than accepted as standalone authorization. The page uses a labelled Backup section, an announced preparation indicator and result notice, and native download navigation. HTMX updates only the Backup fragment. The browser does not retain backup bytes as application state.

Verification lives in `tests/test_web_settings.py` and `tests/test_backup_credentials.py`. Infrastructure backups, object-storage recovery, and PostgreSQL point-in-time recovery are separate from this application export.
