# Architecture

This document records durable architectural decisions and boundaries for the Insurance Document Platform. It describes constraints and rationale, not a file inventory. Verify current behavior in runtime configuration, code, migrations, and tests before implementing.

The application on `main` uses FastAPI, Jinja2, and the vendored HTMX 4.0.0 runtime. It provides policy extraction and review, policy and customer management, COI / No Loss / Cancellation document creation, Bitrix premium import, and administrative workflows.

## System context

The runtime is one container image run as three roles (web, worker, scheduler) against PostgreSQL, Redis, and a private S3-compatible bucket. Railway hosts it today; the same image and settings run on a self-managed server (see `OPERATIONS.md`). Actual service configuration must be verified through the operations checks; this document is not a deployment attestation.

Immutable `PolicyRevision` records hold canonical policy history. Current `Policy` and child rows are the operational projection used by searches, forms, and document generation.

Workers handle long-running or retryable work outside browser requests. Local development supports SQLite, inline extraction/report jobs, and filesystem artifacts. PostgreSQL startup is Alembic-owned and revision-checked; application startup does not create its PostgreSQL schema. Streamlit is not part of the current application.

Data invariants in [`DATABASE.md`](DATABASE.md). Security policy in [`SECURITY.md`](SECURITY.md). Deployment and recovery in [`OPERATIONS.md`](OPERATIONS.md).

## Dependency direction

```text
Browser
  -> FastAPI routes and middleware
     -> request parsing and presenters
        -> AppRuntime and core/application services
           -> domain utilities, integrations, audit, telemetry
              -> SQLAlchemy and external providers

Celery worker
  -> durable Job record
     -> AppRuntime and core/application services
        -> artifact storage / external provider / SQLAlchemy
```

FastAPI is the presentation adapter. It calls application services through `AppRuntime` factories.

`core/application/` must not import FastAPI, Starlette, Jinja, HTMX, Celery, or Streamlit. Routes, presenters, and templates must not import ORM models to calculate product behavior or commit transactions independently.

The extraction library `policyextract/` (in progress) sits below the app. App code may import it; it never imports `core`, `modules`, `web`, `worker`, `integrations`, `utils`, `scripts`, `tests`, `reporting` or `alembic`, nor SQLAlchemy, FastAPI, Celery, loguru, Redis, boto3 or PyMuPDF, and outside `policyextract/providers/` it imports no network module. `tests/library/test_import_boundary.py` enforces this. The old module paths in `core/`, `modules/` and `utils/` re-export the moved objects until the library is complete.

## Layer boundaries

| Layer | Owns | Must not own |
|---|---|---|
| **Presentation** (FastAPI routes, Jinja templates, HTMX fragments) | HTTP/session transport, CSRF wiring, request parsing, response selection, formatting DTOs for display | Insurance rules, authorization truth, provider calls, artifact paths, secrets |
| **Application** (`core/application/`) | Use cases, unit-of-work boundaries, detached DTOs, capability checks at service entry, idempotency and conflict handling | Framework types, template concerns, direct ORM leakage to callers |
| **Domain & integrations** | Normalization, extraction contracts, audit events, provider adapters | UI state, cookie/session mechanics |
| **Persistence & providers** | SQLAlchemy models, migrations, external APIs, object storage | Presentation formatting, route-level authorization shortcuts |

Business logic belongs in application services, not in views, routes, presenters, templates, or browser JavaScript.

## AppRuntime and shared services

`AppRuntime` in `core/platform/runtime.py` holds the database engine, runtime settings, artifact store, and configured job/scanner dependencies. It exposes application service factories for request and job callers, keeping FastAPI and worker behavior on the same service boundary.

FastAPI/HTMX adapters sit over the same application modules: Policy Review (`PolicyReviewService.save`), Policy collections (`parse_named_collections`), Customer identity (`IdentityService`), and Certificate issuance (`CoiCompositionService`). Presentation code loads input, calls a service through `AppRuntime`, and renders or serializes the result. Do not construct migrated backend services directly in routes; architecture tests enforce this boundary.

Application services return detached DTOs. Presentation layers map HTTP/form syntax into commands and map results into view models—they do not decide normalization, recency, coverage structure, relationship type, or COI validity.

## Request and response model

HTML routes are canonical. Full-page and HTMX fragment responses use the same route, authorization, service call, and presenter; fragments must not depend on client-only state.

`web/htmx.py` distinguishes targeted fragments from full navigation and history restoration. HTMX 4 attributes declare inheritance explicitly; native forms opt out of navigation boosting. External JavaScript uses `event.detail.ctx` and colon-separated lifecycle events. A response arriving does not mean its swap has finished: work that depends on the updated DOM runs after the swap. Unexpected errors preserve the current form; explicitly supported validation/conflict responses may update it.

Use Post/Redirect/Get after successful native form submissions. HTMX mutations return the updated fragment or redirect when navigation is correct. Validation errors preserve submitted values without committing. Stale optimistic-concurrency conflicts return HTTP 409 with a recoverable server draft.

First-party JavaScript is progressive enhancement only (CSRF header propagation, focus restoration, narrow dirty-leave warnings, PDF viewer startup). The server remains validation and state authority. Do not add a client state store, client-side insurance rules, or a mandatory frontend build pipeline.

## Durable state placement

Use the smallest durable location that fits:

- **URL query parameters:** search, filters, sort, pagination, selected resource.
- **Server session:** authenticated identity, CSRF state, safe return paths, small shell preferences.
- **Workflow drafts:** refresh-sensitive extraction review and conflict recovery (server-owned, not browser storage).
- **Jobs:** long-running or retryable work independent of the browser.
- **Artifacts:** uploaded or generated binary content with authorized access routes.
- **Database records:** committed business truth.

Do not store PDFs, provider tokens, complete policy drafts, or authoritative job state in cookies, local storage, or browser session storage.

## Dates and times

The business time zone is US Eastern (`America/New_York`: EST in winter, EDT in summer). Timestamps are stored as naive UTC. `core/business_time.py` is the one place that converts:

- "Today" for business decisions (policy status, expirations, reports, document dates, form defaults, daily budgets) is `business_time.today()`. Servers run in UTC, so `date.today()` and a bare `datetime.now()` are wrong after about 7 PM Eastern.
- Times shown to people go through `business_time.format_datetime()` (labelled "ET") or `to_eastern()` in presenters. A date shown for a stored timestamp uses `eastern_date()`.
- Queries by Eastern day use `start_of_day_utc()` for their bounds.
- Clock times in the worker schedule are Eastern (Celery `timezone`); intervals, leases, and retention stay in UTC.

## Transactions, jobs, and external work

The request or worker use case owns commit and rollback. Related mutations (policy, collections, history, provenance, audit) succeed or fail together. Do not hold a database transaction open while waiting on a provider call.

External operations follow explicit phases: validate and prepare local state, commit a durable operation or job record, perform the external call in a worker, reconcile ambiguous results when necessary, then commit the terminal outcome and audit record.

Redis and Celery dispatch work; PostgreSQL is the source of truth for job state. Workers must tolerate duplicate delivery. Job routes expose authorized status, cancel, and retry actions; cancellation is cooperative and unavailable after irreversible external effects begin.

Uploads and generated files use private object storage with PostgreSQL metadata. Authorized content routes verify actor and purpose before opening storage; unauthorized identifiers return 404. Details of scanning, retention, and storage configuration belong in [`OPERATIONS.md`](OPERATIONS.md) and [`SECURITY.md`](SECURITY.md).

## Authorization

Authorization is capability-based and server-owned. Routes enforce capabilities before loading protected objects; application services enforce equivalent checks for defense in depth. Object access additionally checks actor, tenant, linked resource, status, and purpose. An opaque UUID is never sufficient authorization.

The current web application uses a default tenant context and is operated as a single-tenant deployment. Tenant-aware domain constraints do not establish complete multi-tenant isolation across every legacy path; see [`SECURITY.md`](SECURITY.md).

Pending and denied users receive authentication and access-state routes only. Role-to-capability mapping and session mechanics are defined in [`SECURITY.md`](SECURITY.md)—not duplicated here.

## Canonical writes and policy history

`CanonicalPolicyDraft` and `CanonicalPolicySnapshot` in `core/canonical_policy/` define the source-neutral policy contract, content hashing, no-op comparison, and projection adapters. `PolicyDraftApplicationService` in `core/application/policy_drafts.py` applies drafts without depending on extraction or Gemini. The tenant-free content types (`CanonicalPolicyContent` and its parts) and `content_from_normalized_payload` live in `policyextract/model/`; drafts, snapshots, provenance, tenant checks, hashing and projection adapters stay in `core/canonical_policy/`.

Canonical scalar facts and child collections are authoritative. The reviewed extraction payload is an allowlisted operational sidecar for classification, confidence, provenance, review context, and the documented raw `policy_number` formatting exception. `CanonicalPolicyWriter` coordinates immutable revisions and the current projection in the caller's transaction without committing or rolling back.

`PolicyRevision` is the canonical v1 history authority for content-changing writes. Legacy `PolicyHistory` / `PolicyTransaction` tables remain available for older data; history reads fall back to `PolicyHistory` only for terms with zero revisions.

- `CanonicalPolicyWriter.write()` accepts an explicit `change_kind` and forwards it to `PolicyRevisionService.create_revision()`. The writer, draft application service, and persistence callback now pass a canonical projection mapping derived from `snapshot_to_policy_projection`.
- All canonical v1 write paths route through `PolicyDraftApplicationService` and `CanonicalPolicyWriter`: reviewed extraction create/update (`issuance` / `re_extraction`), direct and batch extraction (`issuance` / `re_extraction`), manual create and scalar/collection updates (`issuance` / `manual_edit`), Bitrix premium synchronization (`premium_sync`), and COI-generated additional-interest persistence (`coi_interest_added`). The projection callback in `PolicyPersistenceService._persist_canonical_projection()` and `_apply_canonical_update()` persists the operational `Policy` / child rows without creating legacy `PolicyHistory` or canonical-state `PolicyTransaction` rows.
- `PolicyQueryService.list_policy_history()` is cut over: when a policy term has one or more revisions, it builds `PolicyHistoryEntry` rows from `PolicyRevision` / `PolicyRevisionChange` data; it falls back to legacy `PolicyHistory` only when a term has zero revisions. The same fallback is used for deletion-impact history counts.
- Immutable revision authority covers canonical v1 content: identity, term, named insured, premium, vehicles, drivers, coverages, additional interests, and product extensions. It does not claim authority over identity/account assignment, Bitrix cache metadata, extraction audit metadata, endorsement summaries that do not alter projection, policy relationships, replacement lifecycle flags, or tombstone state.
- Legacy tables remain in place. Endorsement summaries and policy-relationship linking remain revision-free; they are operational/lifecycle state, not canonical v1 content.

## Extraction runtime

Commercial Auto is the reference product module behind `ExtractionProductProfile`; Personal Auto uses the shared profile. Deterministic validation and system review disposition determine review authority. `ONE_SHOT` is the active extraction strategy; `TARGETED` remains inactive. The optional targeted verifier is a separate, bounded correction pass, not the `TARGETED` extraction strategy. See [`EXTRACTION.md`](EXTRACTION.md) for provider settings, routing, evaluation, and limitations.

Runtime flow:

```text
preflight → route → product module → AI provider → validate → optional verifier → canonicalize
```

- Small extraction runtime with full product-module ownership of schema, prompt/profile, validators, routing metadata, and ontology constraints.
- Thin Gemini adapter. Gemini-specific SDK types stay inside the adapter.
- Deterministic validation with `PASS` / `REVIEW` / `BLOCK` reason codes. Validators detect. They do not invent document facts.
- At most one targeted verifier pass per extraction run, then one revalidation.
- Source-neutral canonical policy draft and writer. The v1 contract lives in `core/canonical_policy/`, with its tenant-free content types in `policyextract/model/`, and `PolicyDraftApplicationService` routes canonical content-changing writes through `CanonicalPolicyWriter`. The writer coordinates the current `Policy` projection with `PolicyRevision` creation in the caller's transaction. It does not depend on Gemini or infer tenant; declared provenance, tenant identity, rollback, and canonical no-op behavior remain fail-closed.
- Immutable revisions retain source provenance and predecessor-change metadata. Existing datasets can receive baseline revisions through the explicit backfill procedure in [`DATABASE.md`](DATABASE.md). Revision corruption fails closed rather than falling back to legacy history.

### Explicit non-goals

The extraction runtime excludes full OCR infrastructure, document page/region graphs, generalized candidate-resolution engines, custom model training, a second provider merely for abstraction, and repeated verifier loops. Product expansion and identity/schema redesign require their own scoped work.

## In-app assistant

`core/application/agent/` owns the assistant: a static feature registry, the
mandatory `ToolExecutor`, the run coordinator and persistence. Features call the
same application services as the pages. Pydantic AI and Google types stay in
`integrations/agent/`. See [`IN_APP_AGENT.md`](IN_APP_AGENT.md).

## Behavior and verification

[`Page contracts`](page-contracts/README.md) describe current routes and observable behavior. [`Development`](DEVELOPMENT.md) covers deterministic tests and browser checks. [`Operations`](OPERATIONS.md) covers deployment and recovery. Runtime configuration and test results establish what is running and verified; documentation alone does not establish operator acceptance, production recovery readiness, or extraction accuracy.
