# Page contracts

Canonical product and HTTP-trace contracts for migrating the TNI insurance document platform from its production Streamlit presentation to the in-repository FastAPI, Jinja2, and HTMX frontend.

**Baseline inspected:** `coi-app-tni` `main` at `4420caf` on 2026-07-12 and preserved in migration-branch commit `4f9c055`. On 2026-07-13, technology-specific wording was revised for FastAPI/Jinja/HTMX without changing the protected Streamlit behavior. The source application remains live; re-baseline affected contracts whenever its page behavior or application-service boundaries change.

## Contract policy

[`../ARCHITECTURE.md`](../ARCHITECTURE.md) owns technical boundaries, runtime composition, and route/presentation constraints. These page contracts own observable workflow behavior, parity expectations, and cutover evidence.

- `coi-app-tni` remains authoritative for business rules and current behavior. Source references in these contracts are snapshots, not copied implementation.
- A parity baseline protects user outcomes, validation, permissions, audit, and data integrity. Intentional server-rendered UX improvements are labeled separately.
- Backend entries describe required full-page routes, HTMX fragments, form actions, jobs, artifacts, and machine APIs by purpose. Exact request/response schemas are designed with each implementation slice, not invented here.
- Visual sections define hierarchy, information, states, and responsive behavior. Final visual language requires a later concept and design-system approval pass.
- Each contract was **Baselined** against the backend and approved as the migration baseline on 2026-07-13. A shipped, verified slice becomes **Implemented**.

## Roles

| Role | Access |
|---|---|
| Pending/denied user | Authentication and access-status surfaces only |
| Operator | Dashboard, Process Policies, Database, Create COI, Gmail connection, permitted policy/COI actions |
| Admin | All operator access plus Bitrix Premiums, Telemetry, Audit Log, user approvals, settings, retention, and backup/restore |

Server-side authorization is mandatory even when navigation hides an unavailable destination.

## Page contracts

| ID | Surface | Role | Wave | Status |
|---|---|---|---:|---|
| PC-00 | [Authentication and access](pages/00-authentication-access.md) | Public/pending/operator/admin | 0 | Approved |
| PC-01 | [Application shell and navigation](pages/01-app-shell-navigation.md) | Operator/admin | 0 | Approved |
| PC-02 | [Dashboard](pages/02-dashboard.md) | Operator/admin | 1 | Approved |
| PC-03 | [Process Policies](pages/03-process-policies.md) | Operator/admin + extraction API | 3 | Approved (multi-file queue/cancel/retry + PDF review/evidence/confidence + scalar/collection/limit edit + manual/endorsement + matching/diff/relationships + save/skip implemented; cutover evidence not Implemented) |
| PC-04 | [Database](pages/04-database.md) | Operator/admin | 1-2 | Approved |
| PC-05 | [Create COI](pages/05-create-coi.md) | Operator/admin | 4 | Approved (single + bulk ZIP + coverage/ops + Lienholder + Custom GL + Gmail prepare/confirm/reconcile + post-generation on compose progressed; cutover evidence not Implemented) |
| PC-06 | [Bitrix Premiums](pages/06-bitrix-premiums.md) | Admin | 2 | Approved |
| PC-07 | [Telemetry](pages/07-telemetry.md) | Admin | 1 | Approved |
| PC-08 | [Audit Log](pages/08-audit-log.md) | Admin | 1 | Approved |
| PC-09 | [Admin Settings](pages/09-admin-settings.md) | Admin | 5 | Approved |

## Shared-flow contracts

| ID | Flow | Used by | Wave | Status |
|---|---|---|---:|---|
| FC-01 | [Policy search and selection](flows/01-policy-search-selection.md) | Dashboard, Database, Create COI, Process Policies | 1 | Approved |
| FC-02 | [Policy edit, history, and deletion](flows/02-policy-edit-history-deletion.md) | Database, Dashboard | 2 | Approved |
| FC-03 | [Extraction upload, review, and save](flows/03-extraction-upload-review-save.md) | Process Policies | 3 | Approved (multi-file queue/cancel/retry + PDF review/evidence/confidence + scalar/collection/limit edit + manual/endorsement + matching/diff/relationships + save/skip implemented; cutover evidence not Implemented) |
| FC-04 | [COI compose, preview, and delivery](flows/04-coi-compose-preview-delivery.md) | Create COI | 4 | Approved (single + bulk ZIP + coverage/ops + Lienholder + Custom GL + Gmail + post-generation on compose progressed; cutover evidence not Implemented) |
| FC-05 | [Gmail connection](flows/05-gmail-connection.md) | Shell, Create COI | 0/4 | Approved |
| FC-06 | [Backup and restore](flows/06-backup-restore.md) | Admin Settings | 5 | Approved |

## Migration waves

1. **Wave 0 — foundation:** authentication, access status, shell, navigation, permissions, Gmail connection boundary, and shared feedback/error behavior.
2. **Wave 1 — read-only:** Database portfolio/detail/coverage views, Dashboard, Telemetry, and Audit Log.
3. **Wave 2 — controlled writes:** policy edits/history/deletion, customer identity actions (web forms live per [`customer_identity_web_writes.md`](../execplans/completed/customer_identity_web_writes.md)), and Bitrix sync/preview/export/confirm-apply on `/admin/bitrix-premiums` (durable preview ids and large-preview pagination deferred).
4. **Wave 3 — extraction:** bounded multi-file upload, durable queue/cancel/retry, duplicate/customer/relationship decisions, PDF/evidence/confidence review, manual/endorsement paths, diff, and save (code baseline complete; hardening and cutover evidence remain open).
5. **Wave 4 — COI:** single/bulk composition, preview, PDF generation, coverage/ops editors, Lienholder vehicles, and Gmail prepare/confirm/reconcile (code-complete; cutover evidence remains open).
6. **Wave 5 — administration:** users, API-key/usage controls, retention, and backup/restore.

Streamlit remains production until a workflow's approved contract, API slice, frontend implementation, automated tests, and operator parity validation are complete.

## Source coverage matrix

Every current Streamlit view module is assigned below. Package markers are mapped for completeness.

| Backend view module | Contract coverage |
|---|---|
| `views/admin_users.py` | PC-09 |
| `views/audit_log.py` | PC-08 |
| `views/bitrix_premiums.py`, `views/bitrix_premiums_support.py` | PC-06 |
| `views/create_coi.py` | PC-05, FC-04 |
| `views/dashboard.py` | PC-02, FC-01 |
| `views/database_page.py`, `views/database_reports_ui.py` | PC-04, FC-01, FC-02 |
| `views/edit_dialog.py` | FC-02 |
| `views/policy_search_ui.py` | FC-01 |
| `views/policy_update_diff_display.py` | FC-02, FC-03 |
| `views/process_policies.py` | PC-03, FC-03 |
| `views/process_policies_extraction.py` | FC-03 |
| `views/process_policies_review.py` | FC-03 |
| `views/process_policies_review_duplicate.py` | FC-03 |
| `views/process_policies_review_form.py` | FC-03 |
| `views/process_policies_review_relationships.py` | FC-03 |
| `views/process_policies_endorsement.py` | FC-03 |
| `views/process_policy_limit_fields.py` | FC-03 |
| `views/settings_backup.py` | PC-09, FC-06 |
| `views/telemetry.py` | PC-07 |
| `views/coi/__init__.py` | PC-05 package boundary |
| `views/coi/bulk_ui.py` | FC-04 |
| `views/coi/coi_draft_flow.py` | FC-04, FC-05 |
| `views/coi/form_state.py` | PC-05, FC-04 |
| `views/coi/gmail_draft_ui.py` | FC-05 |
| `views/coi/holder_ui.py` | FC-04 |
| `views/coi/page_context.py` | PC-05, FC-04, FC-05 |
| `views/coi/policy_picker.py` | FC-01, PC-05 |
| `views/coi/preview_ui.py` | FC-04 |

`app.py` is covered by PC-00, PC-01, PC-09, FC-05, and FC-06.

## Cross-contract decisions

- Route names are conceptual until the FastAPI route inventory is approved. Product HTML uses stable canonical routes for full-page and HTMX responses; `/api/v1` is reserved for integrations and machine clients where HTML is inappropriate.
- Desktop data tables remain tables. Mobile may use a constrained record detail/summary pattern, but must not hide required fields or actions.
- Long-running extraction, backup, provider sync, and document generation must expose explicit progress/status and safe retry semantics rather than blocking the browser request.
- Destructive and externally visible actions require explicit confirmation, idempotency where applicable, and an auditable result.

## Open decisions before implementation

These could not be derived safely from current Streamlit behavior and are intentionally deferred:

- Approved visual concepts, design tokens, typography, icon system, density, and exact responsive breakpoints.
- Final FastAPI route inventory and whether complex detail/edit surfaces use pages, dialogs, or both.
- FastAPI session/cookie and CSRF design details, OAuth return-context encoding, and recent-auth requirements.
- Long-running job polling and cancellation semantics, plus server-draft retention duration.
- PDF/backup artifact storage, expiration, encryption, object-storage provider, and production restore guarantees.
- The supported mobile editing depth for dense extraction, policy, and COI workspaces; mobile read/status access is required.
