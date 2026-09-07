# Architecture

This document records durable architectural decisions and boundaries for the Insurance Document Platform. It describes constraints and rationale, not a file inventory. Verify current behavior in runtime configuration, code, migrations, and tests before implementing.

FastAPI / Jinja / HTMX on `main` is the production product. Pipeline-migration milestones 0–15 are implemented there. Streamlit presentation is removed from this branch. Streamlit Cloud remains a frozen CCM deploy on `legacy/streamlit`.

## System context

The production presentation on `main` is FastAPI, Jinja2, and HTMX, deployed on Railway.

- **Production:** FastAPI, Jinja2, and HTMX on `main`, deployed on Railway for operators today.
- **Frozen CCM tool:** Streamlit on `legacy/streamlit` (Streamlit Cloud). Hotfix only; do not add features.

Historical presentation baseline is `feat/htmx-jinja-migration`. Architecture milestones 0–15 landed through the former `pipeline-migration` integration branch, now `main`. Historical execution record is [`history/pipeline-migration-execplan.md`](history/pipeline-migration-execplan.md). Dual persistence authority: immutable `PolicyRevision` is canonical v1 history; current `Policy` / child rows remain the operational projection.

Workers handle long-running or retryable work outside the browser request. Railway production uses managed PostgreSQL, Redis, and private object storage. SQLite remains acceptable for local development and the frozen Streamlit Cloud app.

The local HTMX beta may use PostgreSQL with inline jobs and ignored filesystem artifacts. PostgreSQL startup is Alembic-owned and revision-checked; application runtime code never calls ORM `create_all`. This local profile proves application and conversion behavior but does not replace the managed worker, object-storage, recovery, rollback, and soak gates required for production.

Current sequencing and gates live in [`ROADMAP.md`](ROADMAP.md). Data invariants in [`DATABASE.md`](DATABASE.md). Security policy in [`SECURITY.md`](SECURITY.md). Deployment and recovery in [`OPERATIONS.md`](OPERATIONS.md).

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

## Layer boundaries

| Layer | Owns | Must not own |
|---|---|---|
| **Presentation** (FastAPI routes, Jinja templates, HTMX fragments) | HTTP/session transport, CSRF wiring, request parsing, response selection, formatting DTOs for display | Insurance rules, authorization truth, provider calls, artifact paths, secrets |
| **Application** (`core/application/`) | Use cases, unit-of-work boundaries, detached DTOs, capability checks at service entry, idempotency and conflict handling | Framework types, template concerns, direct ORM leakage to callers |
| **Domain & integrations** | Normalization, extraction contracts, audit events, provider adapters | UI state, cookie/session mechanics |
| **Persistence & providers** | SQLAlchemy models, migrations, external APIs, object storage | Presentation formatting, route-level authorization shortcuts |

Business logic belongs in application services, not in views, routes, presenters, templates, or browser JavaScript.

## AppRuntime and shared services

`AppRuntime` constructs process-scoped resources once (database engine, settings, provider clients) and exposes application service factories per request or job. This keeps FastAPI routes and workers on identical behavior without duplicating wiring or growing monolithic service modules.

FastAPI/HTMX adapters sit over the same application modules: Policy Review (`PolicyReviewService.save`), Policy collections (`parse_named_collections`), Customer identity (`IdentityService`), and Certificate issuance (`CoiCompositionService`). Presentation code loads input, calls a service through `AppRuntime`, and renders or serializes the result. Do not construct migrated backend services directly in routes; architecture tests enforce this boundary.

Application services return detached DTOs. Presentation layers map HTTP/form syntax into commands and map results into view models—they do not decide normalization, recency, coverage structure, relationship type, or COI validity.

## Request and response model

HTML routes are canonical. Full-page and HTMX fragment responses use the same route, authorization, service call, and presenter; fragments must not depend on client-only state.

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

## Transactions, jobs, and external work

The request or worker use case owns commit and rollback. Related mutations (policy, collections, history, provenance, audit) succeed or fail together. Do not hold a database transaction open while waiting on a provider call.

External operations follow explicit phases: validate and prepare local state, commit a durable operation or job record, perform the external call in a worker, reconcile ambiguous results when necessary, then commit the terminal outcome and audit record.

Redis and Celery dispatch work; PostgreSQL is the source of truth for job state. Workers must tolerate duplicate delivery. Job routes expose authorized status, cancel, and retry actions; cancellation is cooperative and unavailable after irreversible external effects begin.

Uploads and generated files use private object storage with PostgreSQL metadata. Authorized content routes verify actor and purpose before opening storage; unauthorized identifiers return 404. Details of scanning, retention, and storage configuration belong in [`OPERATIONS.md`](OPERATIONS.md) and [`SECURITY.md`](SECURITY.md).

## Authorization

Authorization is capability-based and server-owned. Routes enforce capabilities before loading protected objects; application services enforce equivalent checks for defense in depth. Object access additionally checks actor, tenant, linked resource, status, and purpose. An opaque UUID is never sufficient authorization.

Pending and denied users receive authentication and access-state routes only. Role-to-capability mapping and session mechanics are defined in [`SECURITY.md`](SECURITY.md)—not duplicated here.

## Migration and cutover

Follow [`page-contracts/README.md`](page-contracts/README.md) for observable workflow behavior and remaining cutover evidence. Presentation waves 0–5 are implemented on `main` (auth through admin settings). Page-contract status remains `Approved` until operator parity, recorded cutover evidence, and Streamlit retirement are complete. Per-workflow production feature flags are not implemented; do not document them as if they exist.

Railway FastAPI already writes to managed PostgreSQL. Returning the Railway dataset to the Streamlit SQLite file is prohibited. The frozen Streamlit Cloud app is a separate SQLite-era deploy, not a rollback target for Railway writes.

See [`OPERATIONS.md`](OPERATIONS.md) for deployment topology and recovery. Remaining presentation evidence lives in [`history/htmx_jinja_migration.md`](history/htmx_jinja_migration.md). Product expansion after M15 still requires explicit authorization.

Milestone 2 added the source-neutral `CanonicalPolicyDraft` / `CanonicalPolicySnapshot` contract in `core/canonical_policy.py` (in-memory write shape plus hash/no-op and Policy-projection adapters). Milestone 6 consumed it on the reviewed save path. Milestone 15 expanded canonical v1 writes onto `CanonicalPolicyWriter` as described below. Do not treat the M6 dual-write sentence as current.

Milestone 14 introduced `PolicyDraftApplicationService` (`core/application/policy_drafts.py`) as the source-neutral `ApplyPolicyDraft` use case. It is provider-free and does not import extraction, Gemini, or provider modules. Canonical draft scalar facts and child collections are authoritative; the reviewed extraction payload is an allowlisted operational sidecar (classification, confidence, provenance, review context, and the documented raw `policy_number` formatting exception). `CanonicalPolicyWriter` coordinates `PolicyRevision` and the current `Policy` projection in the caller's transaction without committing or rolling back. Endorsement summaries and policy-relationship linking remain revision-free operational state. Tenant constraints and legacy `DEFAULT_TENANT_ID` identity defaults are guarded and explicitly deferred.


## Milestone 15: History Cutover

Milestone 15 makes `PolicyRevision` the sole canonical v1 history authority for all content-changing writes, while retaining legacy `PolicyHistory` / `PolicyTransaction` tables as a read fallback for policies with zero revisions.

- `CanonicalPolicyWriter.write()` accepts an explicit `change_kind` and forwards it to `PolicyRevisionService.create_revision()`. The writer, draft application service, and persistence callback now pass a canonical projection mapping derived from `snapshot_to_policy_projection`.
- All canonical v1 write paths route through `PolicyDraftApplicationService` and `CanonicalPolicyWriter`: reviewed extraction create/update (`issuance` / `re_extraction`), direct and batch extraction (`issuance` / `re_extraction`), manual create and scalar/collection updates (`issuance` / `manual_edit`), Bitrix premium synchronization (`premium_sync`), and COI-generated additional-interest persistence (`coi_interest_added`). The projection callback in `PolicyPersistenceService._persist_canonical_projection()` and `_apply_canonical_update()` persists the operational `Policy` / child rows without creating legacy `PolicyHistory` or canonical-state `PolicyTransaction` rows.
- `PolicyQueryService.list_policy_history()` is cut over: when a policy term has one or more revisions, it builds `PolicyHistoryEntry` rows from `PolicyRevision` / `PolicyRevisionChange` data; it falls back to legacy `PolicyHistory` only when a term has zero revisions. The same fallback is used for deletion-impact history counts.
- Immutable revision authority covers canonical v1 content: identity, term, named insured, premium, vehicles, drivers, coverages, additional interests, and product extensions. It does not claim authority over identity/account assignment, Bitrix cache metadata, extraction audit metadata, endorsement summaries that do not alter projection, policy relationships, replacement lifecycle flags, or tombstone state.
- Legacy tables remain in place. Endorsement summaries and policy-relationship linking remain revision-free; they are operational/lifecycle state, not canonical v1 content.

## Target architecture status

The core migration architecture through Milestone 15 is implemented. Commercial Auto is the reference product module behind the `ExtractionProductProfile` seam, as described in [`EXTRACTION.md`](EXTRACTION.md); Personal Auto still uses the thin shared profile. M9 deterministic validation, M10 system review disposition, and the bounded M11 targeted verifier are implemented at the extraction/review seam. The verifier's empirical value gate remains deferred because the current cohort has no eligible `INVALID_VIN` / `INVALID_NAIC` cases, and the M12 `TARGETED` extraction strategy remains inactive. Current extraction and persistence behavior in [`EXTRACTION.md`](EXTRACTION.md) and [`DATABASE.md`](DATABASE.md) is authoritative. An authorized M7 live-comparison gate completed against the refreshed schema-4 Commercial Auto baseline and its five sanitized fixtures. It preserved quality parity, stayed within its approved cost cap, and recorded separate cold and warm latency decisions below the baseline. This finite corpus remains bounded, not a universal accuracy claim, and does not establish release readiness; private holdouts remain required.

Target extraction runtime:

```text
preflight → route → product module → AI provider → validate → optional verifier → canonicalize
```

- Small extraction runtime with full product-module ownership of schema, prompt/profile, validators, routing metadata, and ontology constraints.
- Thin Gemini adapter. Gemini-specific SDK types stay inside the adapter.
- Deterministic validation with `PASS` / `REVIEW` / `BLOCK` reason codes. Validators detect. They do not invent document facts.
- At most one targeted verifier pass per extraction run, then one revalidation.
- Source-neutral canonical policy draft and writer. The v1 contract lives in `core/canonical_policy.py`, and `PolicyDraftApplicationService` routes canonical content-changing writes through `CanonicalPolicyWriter`. The writer coordinates the current `Policy` projection with `PolicyRevision` creation in the caller's transaction. It does not depend on Gemini or infer tenant; declared provenance, tenant identity, rollback, and canonical no-op behavior remain fail-closed.
- Immutable `PolicyRevision` as historical authority: the `policy_revisions` table and tenant-scoped service landed in Milestone 3, Milestone 4 added source provenance and predecessor-change metadata, and Milestone 5 added the explicit all-or-nothing baseline backfill. Milestone 15 cuts canonical v1 writes and revision-backed history reads over to `PolicyRevision` / `PolicyRevisionChange`. The current `Policy` / child tables remain the operational projection. Legacy `PolicyHistory` is read only for terms with zero revisions; revision corruption fails closed rather than falling back.

### Explicit non-goals

Do not introduce during this migration: full OCR infrastructure, document page/region graphs, extraction candidate graphs, evidence graphs, several PDF parsing frameworks, custom extraction model training, a second AI provider merely for abstraction, or repeated AI verifier loops. Do not launch a broad Customer/Account/Party identity redesign, carrier/AMS/CRM integration tables, or a wholesale greenfield schema unless a later approved milestone requires it.
