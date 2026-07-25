# Web architecture

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Status and scope

This document defines the target architecture for the FastAPI, Jinja2, and HTMX migration approved on 2026-07-13. Development occurs on `feat/htmx-jinja-migration` (canonical migration line; reviewed child branches may land focused work and merge back). Production continues to deploy the Streamlit application from `main` until each workflow satisfies the page-contract cutover gates.

This is a fresh implementation against current `AppRuntime`, `core/application/`, database models, and page contracts. Do not merge or copy the retired June `webapp/` branches.

## Architectural goal

The new web application is a presentation and transport adapter around the existing application services. It owns HTTP concerns: authentication sessions, CSRF, route authorization, request parsing, response selection, templates, static assets, streaming, and browser-facing errors. It does not own insurance meaning or provider behavior.

The dependency direction is:

```text
Browser
  -> FastAPI routes and middleware
     -> request/form DTOs and presenters
        -> AppRuntime and core/application services
           -> domain utilities, integrations, audit, telemetry
              -> SQLAlchemy and external providers

Celery worker
  -> durable Job record
     -> AppRuntime and core/application services
        -> Artifact storage / external provider / SQLAlchemy
```

`core/application/` must not import FastAPI, Starlette, Jinja, HTMX, Celery, or Streamlit. Routes, presenters, and templates must not import ORM models to calculate product behavior.

## Package structure

Create the following packages incrementally as the related milestone begins:

```text
web/
  app.py
  settings.py
  dependencies.py
  middleware/
  security/
    authorization.py
    csrf.py
    rate_limit.py
    sessions.py
    headers.py
    redirects.py
  dto/
  presenters/
  routes/
    auth.py
    dashboard.py
    policies.py
    database.py
    extraction.py
    coi.py
    gmail.py
    bitrix.py
    telemetry.py
    audit.py
    admin.py
    jobs.py
    artifacts.py
  templates/
    layouts/
    pages/
    fragments/
    macros/
    errors/
  static/
    css/
    js/
      app.js
      pdf-viewer.js
    vendor/
      htmx/
      pdfjs/

worker/
  celery_app.py
  schedules.py
  tasks/
    extraction.py
    reports.py
    documents.py
    gmail.py
    bitrix.py
    backup.py
    retention.py
    outbox.py
    reconciliation.py
```

`web/app.py` exposes an application factory:

```python
def create_app() -> FastAPI:
    ...
```

Do not create a database engine, Redis connection, or provider client at import time. Construct process-wide resources in the application lifespan and open a unit of work per request or job.

## Request lifecycle

A normal HTML request follows this sequence:

1. Assign a request ID and correlation ID.
2. Validate the trusted host and forwarded proxy information.
3. Apply response security policy.
4. Resolve the opaque session token into a server-side principal.
5. Build a framework-neutral `RequestContext` with user ID, role, tenant, capabilities, request ID, correlation ID, and recent-auth time.
6. Authorize the requested capability.
7. For mutations, validate CSRF, Origin/Fetch Metadata, content type, idempotency key, and resource version.
8. Parse input through a typed Pydantic form/request DTO.
9. Open one unit of work and call a service through `AppRuntime`.
10. Commit or roll back at the route/use-case boundary.
11. Map the application result into a template view model.
12. Render a full page or the corresponding fragment.
13. Record safe request metrics and return a correlation ID on errors.

Application services may use `session.flush()` when they need generated identifiers. They must not independently commit after their service family has migrated to the unit-of-work boundary.

## Full-page and HTMX response model

HTML routes are canonical. Do not create separate business routes for full-page and fragment behavior.

For example:

```text
GET /database/policies?query=acme&page=2
```

A normal request renders the complete page layout. A request carrying `HX-Request: true` renders the target fragment using the same query DTO, authorization, service call, and presenter. The fragment must have a stable target ID and must not depend on client-only state.

Use Post/Redirect/Get after successful native form submissions. For HTMX submissions, return the canonical updated fragment or `HX-Redirect` when navigation is the correct result. Validation errors return the submitted values and field errors without committing. Stale-resource conflicts return HTTP 409 and a conflict view that preserves the server draft.

Do not make a page unusable without custom JavaScript. HTMX is progressive enhancement around ordinary links and forms.

## Route state and workflow state

Use the smallest durable state location that fits the behavior:

- URL query parameters: search, filters, sort, page, selected resource, active section, and date range.
- Server session: authenticated identity, CSRF state, safe return path, recent-auth state, and small shell preferences.
- Workflow draft: refresh-sensitive extraction review, policy edit conflict recovery, and COI composition.
- Job: long-running or retryable work independent of the browser request.
- Artifact: uploaded or generated binary content.
- Database domain records: committed business truth.

Do not store PDFs, provider tokens, complete policy drafts, or authoritative job state in cookies, local storage, or browser session storage.

## Application DTO boundary

New routes consume and return detached application DTOs. They do not serialize SQLAlchemy entities after the session closes.

Create `core/application/dto/` with explicit read models and commands. Initial types include:

- `PageResult[T]`
- `PolicySummary`
- `PolicyDetail`
- `CustomerSummary`
- `DashboardData`
- `AuditEventSummary`
- `TelemetryDashboard`
- `JobSnapshot`
- `ArtifactDescriptor`
- validation, conflict, deletion-impact, and provider-preview outcomes

`web/dto/` owns HTTP/form syntax only. It maps strings, repeated form values, files, and headers into application commands. It must not decide normalization, recency, coverage structure, relationship type, or COI validity.

## Authorization model

Authorization is capability-based and server-owned. The minimum capabilities are:

- `policy.read`
- `policy.write`
- `policy.delete`
- `coi.compose`
- `gmail.connect`
- `bitrix.manage`
- `telemetry.read`
- `audit.read`
- `audit.export`
- `admin.users`
- `admin.secrets`
- `admin.usage`
- `admin.retention`
- `admin.backup`
- `admin.restore`

Routes enforce capabilities before loading protected objects. Application services enforce the same capability or an equivalent explicit system context for defense in depth. Object access additionally checks actor, tenant, linked resource, status, and purpose. An opaque UUID is never sufficient authorization.

Pending and denied users receive authentication/access-state routes only. Operators receive contract-approved policy, extraction, COI, and Gmail capabilities. Administrators receive those plus integration and administrative capabilities.

## Sessions and CSRF

The browser receives a random opaque session token in a `__Host-coi_session` cookie. Store only its SHA-256 hash in PostgreSQL. Rotate the token after login, privilege changes, and recent reauthentication. Revoke it on logout, denial, and administrative session revocation.

Use a synchronizer CSRF token associated with the server session. Native forms include `_csrf`; `web/static/js/app.js` copies the same value into `X-CSRF-Token` for HTMX requests. Validate every state-changing method. Origin and Fetch Metadata checks are additional defenses, not replacements for a token.

Production login uses Google OIDC through Authlib with authorization code flow, PKCE, exact redirect URIs, one-time expiring state, verified issuer/audience/email, and safe internal return paths. Local password login is unavailable in production.

Detailed controls belong in `docs/SECURITY.md`.

## Transaction ownership and conflicts

The request or worker use case owns commit and rollback. A policy mutation, collections, history, provenance, and audit must succeed or fail together. Do not hold a database transaction open while waiting on a provider call.

External operations use explicit phases:

1. validate and prepare local state;
2. commit a durable operation/job record;
3. perform the external call in a worker;
4. reconcile an ambiguous result when necessary;
5. commit the terminal outcome and audit record.

Mutable resources expose an integer version. A form submits the version it read. A stale version returns HTTP 409 and does not overwrite. Store the submitted draft so the user can compare, retry against the current version, or discard.

Idempotency records bind actor, operation scope, idempotency key, and request hash. Repeating the same request returns the original operation. Reusing a key with different content returns an idempotency conflict.

## Durable jobs

Redis and Celery dispatch work; PostgreSQL is the source of truth.

A route creates a `Job` and `OutboxMessage` in the same transaction. An outbox dispatcher publishes only the job UUID. A worker atomically claims the job, checks its state and lease, loads sanitized input or related resources, calls `AppRuntime`, records bounded progress, and writes one terminal result.

Workers must tolerate duplicate delivery. Crashed workers leave expiring leases. Reconciliation republishes unsent outbox messages and makes stale jobs retryable or terminal according to job type.

Job routes include a full status page, a small HTMX status fragment, and authorized cancel/retry actions. Poll every two seconds only while queued or running. Cancellation is cooperative and unavailable after an irreversible external call or committed mutation begins.

Use jobs for extraction, report generation, PDF/ZIP generation, Gmail batches, Bitrix sync/apply, backup preparation, restore, retention, artifact cleanup, and provider reconciliation.

## Artifacts and PDF handling

Uploads and generated files live in private S3-compatible storage. PostgreSQL `Artifact` records contain opaque ID, owner/access scope, tenant, kind, generated storage key, MIME type, sanitized display filename, byte size, SHA-256, linked resource/job, status, expiry, and deletion time.

Authorized content routes verify the current user and purpose before opening storage. Return 404 for unauthorized identifiers. Support byte ranges for PDF.js and use `Cache-Control: private, no-store`. Never expose object-store keys or local paths.

PDF.js is vendored and pinned. `pdf-viewer.js` is limited to initializing the viewer against the authorized same-origin content route. Provide a normal download link as a fallback. Do not persist PDF bytes in browser storage.

Default artifact retention is purpose-specific: short preview lifetime, longer ordinary download lifetime, and enough Gmail-attachment retention to reconcile ambiguous provider outcomes. Cleanup is idempotent.

## Secure uploads

Stream request bodies instead of reading a batch into memory. Defaults are configurable but begin at 20 files per batch, 25 MiB per PDF, 100 MiB per request, and 500 pages per PDF.

While streaming, compute SHA-256 and store the original filename only as sanitized display metadata. Validate magic bytes, MIME type, parseability, encryption policy, page count, and decompression behavior. Store new files in quarantine. Require malware scanning before preview or processing; production fails closed if required scanning is unavailable.

Content identity is the server artifact ID and hash, never filename. Same-name files remain distinct. Malformed documents must leave extraction runs in an explicit terminal state.

## Templates, design system, and JavaScript

Jinja autoescape remains enabled. Do not use `safe`, `Markup`, or string-built HTML for policy, customer, provider, error, or document content.

Create semantic CSS tokens and accessible Jinja macros for fields, buttons, links, alerts, error summaries, tabs, pagination, tables, badges, breadcrumbs, progress, and confirmation panels. The existing Streamlit stylesheet may inform colors but not DOM selectors.

First-party JavaScript is limited to:

- adding the CSRF header to HTMX requests;
- restoring focus after swaps;
- announcing updated status through live regions;
- a narrow dirty-leave warning where browser edits are newer than the last server draft;
- PDF.js startup.

Do not add a JavaScript state store, client-side insurance rules, runtime CDN assets, or a mandatory frontend build pipeline.

## Error responses

Map application errors centrally. HTML requests receive a complete error page, HTMX requests receive an appropriate error fragment, and machine endpoints receive an RFC 9457-style problem document.

Errors include a safe code and correlation ID. They never include stack traces, SQL, provider bodies, filesystem paths, object-store keys, cookies, OAuth values, CSRF tokens, Bitrix webhook paths, or document text.

Expected status mapping includes 400 for malformed input, 401 for no valid session, 403 for authenticated but forbidden requests and CSRF failure, 404 for absent or unauthorized objects, 409 for stale versions and idempotency conflicts, 413 for size limits, 415 for unsupported media, 422 for field validation, 429 for rate limits, and 503 for unavailable dependencies.

## Migration waves and cutover

Follow `docs/page-contracts/README.md`:

1. Wave 0: auth, access, shell, Gmail, and shared feedback.
2. Wave 1: read-only Dashboard, Database, Telemetry, Audit, and policy search/detail.
3. Wave 2: policy/customer mutations and Bitrix controls.
4. Wave 3: extraction upload, jobs, review, and save.
5. Wave 4: COI composition, document generation, and Gmail delivery.
6. Wave 5: users, settings, retention, portable export, and restore.

Each workflow requires an approved contract, complete service/DTO/route/template implementation, automated tests, operator parity evidence, active telemetry, a feature flag, and tested rollback. At write cutover, make the equivalent Streamlit mutation read-only or unavailable.

Before the first web write reaches production, both presentations must share managed PostgreSQL. Returning to the old SQLite file after PostgreSQL receives new writes is prohibited.

## Testing boundaries

Every slice includes:

- unit tests for DTOs, presenters, authorization, and application behavior;
- HTTP tests for sessions, CSRF, capabilities, validation, errors, idempotency, conflicts, and headers;
- PostgreSQL integration tests for mutations and transaction rollback;
- Redis/job/outbox/artifact integration tests where applicable;
- Playwright browser tests for full-page and HTMX behavior;
- automated and manual WCAG 2.2 AA checks;
- operator parity walkthroughs against the Streamlit reference.

Architecture tests must prevent web imports in `core/application/`, ORM leakage into templates/routes, direct service construction in routes, direct commits in migrated services, and business-rule implementation in browser JavaScript.

## Deployment boundary

The production service continues to track `main`. The migration branch may deploy only to a separate staging service and hostname. Staging uses non-production secrets and isolated storage; production data requires an explicitly approved sanitized copy or managed environment.

The target production topology is FastAPI web, Celery workers, singleton scheduler, managed PostgreSQL, managed Redis, private object storage, malware scanning, structured logs, and OpenTelemetry export. See `docs/RUNBOOK_WEB.md` for deployment and recovery procedures.
