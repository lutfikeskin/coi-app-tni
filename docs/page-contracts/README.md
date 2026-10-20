# Page contracts

Current user-facing contracts for the FastAPI, Jinja, and HTMX presentation of the TNI insurance document platform. These documents describe observable behavior, routes, roles, validation, security, and failure handling. The application code is authoritative when behavior changes.

## Contract policy

- Page contracts describe current product behavior and the user outcome each route supports.
- Route and fragment names below are taken from the registered FastAPI routes and templates.
- Business rules, authorization, canonical policy data, audit events, and provider boundaries remain server owned.
- Full-page responses and HTMX fragments are separate response modes. Native forms opt out of navigation boosting.
- Long-running extraction, report, and document operations expose server-authoritative status and safe retry or cancellation behavior.

## Roles

| Role | Access |
|---|---|
| Anonymous | Sign-in and access-status surfaces only |
| Pending or denied user | Access-status surfaces only |
| Operator | Dashboard, Process Policies, Database, document creation, and permitted policy actions |
| Admin | Operator access plus Bitrix Premiums, Telemetry, Evaluation Corpus, Audit Log, Settings, Inbox Triage, and the assistant when enabled |

Every route enforces its capability on the server. Hidden navigation is not an authorization boundary.

## Page contracts

| ID | Surface | Route |
|---|---|---|
| PC-00 | [Authentication and access](pages/00-authentication-access.md) | `/`, `/auth/*` |
| PC-01 | [Application shell and navigation](pages/01-app-shell-navigation.md) | Shared shell |
| PC-02 | [Dashboard](pages/02-dashboard.md) | `/dashboard` |
| PC-03 | [Process Policies](pages/03-process-policies.md) | `/policies/process*` |
| PC-04 | [Database](pages/04-database.md) | `/database*` |
| PC-05 | [Create COI](pages/05-create-coi.md) | `/coi/create*` |
| PC-06 | [Bitrix Premiums](pages/06-bitrix-premiums.md) | `/admin/bitrix-premiums*` |
| PC-07 | [Telemetry](pages/07-telemetry.md) | `/admin/telemetry` |
| PC-08 | [Audit Log](pages/08-audit-log.md) | `/admin/audit-log*` |
| PC-09 | [Admin Settings](pages/09-admin-settings.md) | `/admin/settings*` |
| PC-10 | [Create No Loss Statement](pages/10-create-no-loss.md) | `/no-loss/create*` |
| PC-11 | [Create Cancellation](pages/11-create-cancellation.md) | `/cancellation/create*` |
| PC-12 | [Evaluation Corpus](pages/12-evaluation-corpus.md) | `/admin/evaluation-corpus*` |
| PC-13 | [Bitrix Contacts](pages/13-bitrix-contacts.md) | `/admin/bitrix-contacts*` |
| PC-14 | [Notifications](pages/14-notifications.md) | `/notifications*` |
| PC-15 | [Bitrix Cancellations](pages/15-bitrix-cancellations.md) | `/admin/bitrix-cancellations*` |

The in-app assistant panel (`/agent/*`) and its admin page (`/admin/assistant*`) are documented in [`IN_APP_AGENT.md`](../IN_APP_AGENT.md) rather than a page contract; both are admin-only and off unless `AGENT_ENABLED=true`. The admin-only Inbox Triage page (`/admin/inbox-triage*`) is documented in [`INBOX_TRIAGE.md`](../INBOX_TRIAGE.md).

## Shared-flow contracts

| ID | Flow | Used by |
|---|---|---|
| FC-01 | [Policy search and selection](flows/01-policy-search-selection.md) | Dashboard, Database, document creation, Process Policies |
| FC-02 | [Policy edit, history, and deletion](flows/02-policy-edit-history-deletion.md) | Database, Dashboard |
| FC-03 | [Extraction upload, review, and save](flows/03-extraction-upload-review-save.md) | Process Policies |
| FC-04 | [COI compose, preview, and delivery](flows/04-coi-compose-preview-delivery.md) | Create COI |
| FC-05 | [Gmail connection](flows/05-gmail-connection.md) | Shell, Create COI |

## Registered route groups

The current application registers authentication and shell routes, policy extraction and review routes, database policy/customer/assignment/report routes, COI/Gmail routes, no-loss and cancellation routes, Bitrix routes, telemetry, evaluation corpus, audit, settings, and health checks. The route modules are listed in `web/app.py`; each contract links its relevant module and templates.

## Shared requirements

- Use stable IDs, CSRF protection, capability checks, and tenant-scoped reads and mutations.
- Keep user input on expected validation failures and recoverable provider or job failures.
- Use explicit confirmation for deletion, external delivery, retention cleanup, usage reset, and restore.
- Keep policy numbers, VINs, names, addresses, document bytes, provider responses, tokens, and secrets out of logs and audit metadata unless a dedicated secure diagnostic path says otherwise.
- Audit policy mutations, exports, document generation, external delivery, administrative actions, and authentication outcomes through their application services.
- Preserve keyboard access, visible focus, error association, status announcements, and usable narrow-screen layouts.
