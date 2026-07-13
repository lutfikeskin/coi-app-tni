# Admin Settings contract

| Field | Value |
|---|---|
| Contract ID | `PC-09` |
| Surface type | Admin page (replaces Streamlit settings dialog) |
| Route or entry point | Conceptual `/admin/settings` |
| Roles | Admin |
| Migration wave | 5 |
| Status | Baselined |
| Backend sources | `app.py`, `views/admin_users.py`, `views/settings_backup.py`, `core/application/admin_service.py`, `core/application/backup_service.py` |

## Goal and boundaries

Manage pending users, extraction API configuration status, daily usage controls, retention operations, and portable backup/restore. The web presentation never stores backend secrets or performs database import logic.

## Parity baseline

- Admin guard and current admin identity.
- Pending-user approve/deny with results and approved/user listings.
- Gemini API-key update through backend-controlled configuration behavior; no secret echo after save.
- Reset daily usage meter; purge telemetry/audit older than configured retention periods.
- Prepare/download/cancel unified backup, import uploaded backup/database, preview/confirm where required, surface warnings, and preserve backup exclusions such as Gmail credentials.

## Server-rendered UX improvements

Use a dedicated settings route with sections and explicit high-risk action confirmation, recent operation status, and re-authentication where appropriate. Represent API key as configured/not configured rather than prefilled secret text. Treat backup preparation/import and purges as tracked operations.

## Information architecture and visual elements

Settings navigation/sections: Users; Extraction configuration; Usage; Retention; Backup & Restore. Dangerous operations are visually separated and never the default action. Reusable candidates: `SettingsSection`, `UserApprovalList`, `SecretStatus`, `DangerAction`, `RetentionControl`, `PreparedDownload`, `ImportWizard`, `OperationResult`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Approve/deny user | Pending user + admin | Refresh user status | Admin service mutation/audit | Conflict if already handled; show current state |
| Save API key | Non-empty value + confirmation | Configured status refresh | Secure server update/audit | Never return prior/new secret; allow retry |
| Reset usage | Strong confirmation | Zeroed/current meter | Admin service mutation/audit | Preserve prior displayed state until confirmed response |
| Purge telemetry/audit | Retention policy + confirmation | Counts/result | Retention mutation/audit | No optimistic success; partial failure explicit |
| Prepare/download/cancel backup | Admin | Short-lived prepared artifact | Backup service and export audit | Cleanup expired/cancelled files |
| Import backup | Valid file + preview/confirmation | Restore result/warnings | Transactional import and post-import tasks | Failure rolls back as backend supports and preserves report |

## User flows

Primary users: open Users → approve/deny pending account. Primary backup: prepare → inspect metadata/size → download → artifact clears/expires. Restore: choose file → validate/preview → confirm → import → display counts/warnings. Alternatives cover invalid file, oversized backup, missing local DB, concurrent operation, retention no-op, and expired prepared artifact.

## State model

Section loading/errors are independent. Mutations use confirming, running, success, warning/partial, failed, and stale-result states. Secret fields clear after submit. Backup artifact states: none, preparing, ready, downloading, cancelled, expired. Import states: selected, validating, preview, confirmation, importing, completed with warnings, failed.

## Data and validation

Display users/roles/status, configuration flags, usage summary, retention values, backup metadata, import preview/result counts. Collect new secret value only transiently and backup upload bytes through secure transport. Backend owns approval, encryption/config storage, retention rules, export sanitization, import validation, migrations, and post-import reconciliation.

## Backend and HTTP trace

- Services: `AppRuntime.admin()`, `AppRuntime.backup()`, auth workflow as needed.
- Capabilities: list/approve/deny users; configuration status/update; usage read/reset; retention operation; backup prepare/status/download/cancel; import validate/preview/confirm/status.
- Long operations require stable ids, server authorization, progress, and safe retry semantics.

## Security, audit, telemetry, and performance

Admin-only and CSRF-protected; consider recent-auth requirement for secret, purge, and restore actions. Never return or log API keys, credentials, OAuth tokens, or excluded backup content. Audit all mutations and completed downloads/imports. Limit upload size, prepared artifact lifetime, concurrency, and server memory.

## Accessibility and responsive behavior

Settings sections use headings and landmarks. Confirmation dialogs state action, scope, retention/restore impact, and irreversibility; focus starts at heading and returns to trigger. Progress/results are announced. File controls are keyboard accessible. Mobile stacks sections but preserves warnings and explicit confirmation controls.

## Acceptance criteria and parity checklist

- [ ] User approval, secret status/update, usage reset, retention, backup, and restore are covered.
- [ ] All actions are server-authorized and audited.
- [ ] Secrets are write-only and absent from browser persistence/responses.
- [ ] Backup exclusions and transactional import rules remain backend-owned.
- [ ] Long operations have status, retry, cancellation/expiry behavior.
- [ ] Dangerous actions require explicit accessible confirmation.

## Dependencies, sources, and decisions

Uses FC-06 and PC-01. Exact secret-storage API, recent-auth window, restore maintenance behavior, and job transport await security/API architecture.
