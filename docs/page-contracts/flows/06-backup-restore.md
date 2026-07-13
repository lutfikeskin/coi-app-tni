# Backup and restore flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-06` |
| Surface type | High-risk administrative operation |
| Route or entry point | PC-09 Backup & Restore section |
| Roles | Admin |
| Migration wave | 5 |
| Status | Baselined |
| Backend sources | `views/settings_backup.py`, `core/application/backup_service.py`, `core/backup_bundle.py`, `core/db_import.py` |

## Goal and boundaries

Create a sanitized, downloadable backup and validate/restore an approved backup with clear impact, warnings, and audit outcomes. The browser never assembles database bundles, performs migrations, or retains database bytes longer than upload/download requires.

## Parity baseline

Prepare file-backed unified backup, enforce size ceiling, expose metadata, download once/explicitly, clear/cancel prepared artifact, report missing database, upload supported backup/database, validate/import, show counts and up to bounded warnings, and audit export/import outcomes. Gmail credentials remain excluded.

## Server-rendered UX improvements

Use tracked operations with preparation/import progress, artifact expiration, import preview, explicit restore confirmation, maintenance guidance, downloadable result report, and safe recovery instructions. Separate backup and restore visually.

## Information architecture and visual elements

Backup panel: scope/exclusions, Prepare, status/size/expiry, Download, Cancel. Restore panel: impact warning, file picker, validation/preview, confirmation, progress, result counts/warnings. Reusable candidates: `BackupPreparation`, `PreparedArtifact`, `RestoreUploader`, `ImportPreview`, `HighRiskConfirmation`, `OperationProgress`, `ResultReport`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Prepare backup | Admin + source available | Tracked ready artifact | Server bundle/file creation | Cleanup partial file; actionable size/source error |
| Download | Ready/unexpired artifact | Browser download | Record export audit and clear per policy | Expired artifact requires prepare again |
| Cancel/expire | Prepared artifact | No artifact available | Secure server cleanup | Idempotent cleanup |
| Upload restore file | Supported bounded file | Validation/preview | Temporary secure upload/read | Reject invalid/oversized content without mutation |
| Confirm restore | Valid preview + high-risk confirmation | Tracked import result | Transactional import/post-import work/audit | Rollback/report failure; no false success |

## User flows

Backup: review exclusions → prepare → wait → inspect metadata → download → cleanup. Restore: select file → upload/validate → review source/counts/warnings/impact → confirm → import → review result and required follow-up. Alternatives: missing DB, oversized bundle, expired artifact, invalid format/schema, concurrent job, import warnings, fatal rollback.

## State model

Backup: idle, preparing, ready, downloading, cancelled, expired, failed. Restore: idle, uploading, validating, invalid, preview ready, confirmation, importing, completed, completed-with-warnings, failed/rolled-back. Operation status is server-authoritative and refresh-safe. Temporary files have bounded retention.

## Data and validation

Display artifact name/type/size/time/expiry/exclusions and import source/schema/count/warning/result metadata. Collect one bounded file. Backend owns bundle construction, sanitization, schema/version checks, deduplication, migration compatibility, transactions, post-import backfills/reconciliation, and filesystem cleanup.

## Backend and HTTP trace

- Services: `AppRuntime.backup()`, backup bundle and database import modules, admin operations.
- Capabilities: prepare/status/download/cancel backup; upload/validate/preview/confirm/status import; result report.
- Use stable operation/artifact ids, short-lived authenticated download/upload handles, concurrency locks, and idempotent cleanup.

## Security, audit, telemetry, and performance

Admin-only, CSRF-protected, preferably recent-auth for restore. Validate archive paths/content to prevent traversal or executable content, cap decompression/upload, encrypt transport, and never include Gmail credentials/secrets. Audit successful download and import outcomes/failures with sanitized counts. Stream large files without retaining bytes in session/client memory.

## Accessibility and responsive behavior

File control, progress, warnings, and confirmation are keyboard/screen-reader usable. Confirmation names environment/source and impact; focus follows errors and result headings. Warning lists are structured and downloadable when long. Mobile supports administration but does not hide exclusions or risk information.

## Acceptance criteria and parity checklist

- [ ] Prepare, ready, download, cancel, expiry, missing-source, and size-failure states are covered.
- [ ] Upload, validation, preview, confirmation, import, warnings, rollback, and result states are covered.
- [ ] Gmail credentials and secrets are excluded.
- [ ] Large files stream with bounded memory and temporary retention.
- [ ] Restore is server-authorized, transactional where supported, and auditable.
- [ ] Operation status survives refresh and cleanup is idempotent.

## Dependencies, sources, and decisions

Implements PC-09. Exact object storage, encryption-at-rest, maintenance window, and rollback guarantees depend on the database/hosting architecture and must be fixed before implementation.
