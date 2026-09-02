# Architecture

This document records durable architectural decisions and boundaries for the Insurance Document Platform. It describes constraints and rationale, not a file inventory. Verify current behavior in runtime configuration, code, migrations, and tests before implementing.

The Streamlit and FastAPI/Jinja/HTMX material below is present-state and cutover context. The pipeline-migration target is labeled separately and is not implemented yet.

## System context

Two presentation surfaces share the same backend:

- **Production:** Streamlit on `main`, deployed for CCM operators today.
- **Migration:** FastAPI, Jinja2, and HTMX on `feat/htmx-jinja-migration` (reviewed child branches merge back there). Production continues on Streamlit until each workflow passes page-contract cutover gates.

The active architecture migration is `pipeline-migration`, started from `feat/htmx-jinja-migration`. Living detail is [`execplans/pipeline-migration-execplan.md`](execplans/pipeline-migration-execplan.md). Milestones 0–6 have landed through the bounded reviewed dual-write. Extraction runtime is unchanged; current `Policy` rows remain operational authority.

Workers handle long-running or retryable work outside the browser request. Managed PostgreSQL, Redis, and private object storage are required before web write cutover; SQLite remains acceptable for the current Streamlit deployment until then.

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

Streamlit and FastAPI are presentation adapters only. Both call the same application services through `AppRuntime` factories.

`core/application/` must not import FastAPI, Starlette, Jinja, HTMX, Celery, or Streamlit. Routes, presenters, and templates must not import ORM models to calculate product behavior or commit transactions independently.

## Layer boundaries

| Layer | Owns | Must not own |
|---|---|---|
| **Presentation** (Streamlit views, FastAPI routes, Jinja templates, HTMX fragments) | HTTP/session transport, CSRF wiring, request parsing, response selection, formatting DTOs for display | Insurance rules, authorization truth, provider calls, artifact paths, secrets |
| **Application** (`core/application/`) | Use cases, unit-of-work boundaries, detached DTOs, capability checks at service entry, idempotency and conflict handling | Framework types, template concerns, direct ORM leakage to callers |
| **Domain & integrations** | Normalization, extraction contracts, audit events, provider adapters | UI state, cookie/session mechanics |
| **Persistence & providers** | SQLAlchemy models, migrations, external APIs, object storage | Presentation formatting, route-level authorization shortcuts |

Business logic belongs in application services, not in views, routes, presenters, templates, or browser JavaScript.

## AppRuntime and shared services

`AppRuntime` constructs process-scoped resources once (database engine, settings, provider clients) and exposes application service factories per request or job. This keeps Streamlit pages, FastAPI routes, and workers on identical behavior without duplicating wiring or growing monolithic service modules.

Streamlit and FastAPI/HTMX are adapters over the same deepened application modules: Policy Review (`PolicyReviewService.save`), Policy collections (`parse_named_collections`), Customer identity (`IdentityService`), and Certificate issuance (`CoiCompositionService`). Presentation code loads input, calls a service through `AppRuntime`, and renders or serializes the result. Do not construct migrated backend services directly in views or routes; architecture tests enforce this boundary.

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

Follow [`page-contracts/README.md`](page-contracts/README.md) for observable workflow behavior and cutover evidence. Work proceeds in waves:

1. Auth, access, shell, Gmail boundary, shared feedback.
2. Read-only dashboard, database, telemetry, audit, policy search and detail.
3. Policy and customer mutations, Bitrix controls.
4. Extraction upload, jobs, review, and save.
5. COI composition, document generation, Gmail delivery.
6. Users, settings, retention, portable export, and restore.

Each workflow requires an approved contract, shared-service implementation, automated tests, operator parity evidence, active telemetry, a feature flag, and tested rollback before production cutover. At write cutover, retire or read-only the equivalent Streamlit mutation.

Before the first web write reaches production, both presentations must share managed PostgreSQL. Returning to the SQLite file after PostgreSQL receives new writes is prohibited.

The migration branch may deploy only to a separate staging service and hostname with non-production secrets and isolated storage. Production continues to track `main` until cutover gates pass. See [`OPERATIONS.md`](OPERATIONS.md) for deployment topology and recovery.

Frontend production-readiness and page-contract cutover remain unresolved. Implementation detail for that presentation migration lives in [`execplans/htmx_jinja_migration.md`](execplans/htmx_jinja_migration.md) and related living ExecPlans indexed in [`execplans/README.md`](execplans/README.md).

The active architecture migration is `pipeline-migration`. Later milestones require explicit authorization.

Milestone 2 adds a source-neutral `CanonicalPolicyDraft` / `CanonicalPolicySnapshot` contract in `core/canonical_policy.py`. That module is a pure in-memory write shape plus hash/no-op and Policy-projection adapters. The adapters perform no explicit database query, but callers must provide loaded or detached child relationships to avoid implicit SQLAlchemy lazy loads. It remains the in-memory write shape. Milestone 6 consumes it on the reviewed content-changing save path only; other persistence paths still write mutable `Policy` plus `PolicyHistory` without a revision.

Milestone 14 introduces `PolicyDraftApplicationService` (`core/application/policy_drafts.py`) as the source-neutral `ApplyPolicyDraft` use case. It is provider-free and does not import extraction, Gemini, or provider modules; Gemini independence pre-existed and M14 moves input authority to the canonical draft rather than only removing imports. The reviewed content-changing create/update path in `PolicyReviewService.save_reviewed` now routes through this boundary: canonical draft scalar facts and child collections are authoritative, while the reviewed extraction payload is an explicitly allowlisted operational sidecar (classification, confidence, provenance, review context, and the documented raw `policy_number` formatting exception). Arbitrary raw fields cannot override canonical facts, and product extensions remain namespaced canonical content. `CanonicalPolicyWriter` still coordinates `PolicyRevision` and the current `Policy` projection transactionally in the caller's transaction, without itself committing or rolling back. Manual, bulk, endorsement, relationship, direct, and other excluded paths remain outside the M14 cutover. Tenant constraints and legacy `DEFAULT_TENANT_ID` identity defaults are guarded and explicitly deferred; no schema or Alembic change was needed.

## Target architecture (not implemented)

This is the accepted future architecture and is not yet implemented as an integrated design. Commercial Auto now lives as the reference product module behind the existing `ExtractionProductProfile` seam, as described in [`EXTRACTION.md`](EXTRACTION.md). Personal Auto still uses the thin shared profile. M9 deterministic validation and M10 system review disposition are implemented at the extraction/review seam; the targeted verifier remains unimplemented. Current extraction and persistence behavior in [`EXTRACTION.md`](EXTRACTION.md) and [`DATABASE.md`](DATABASE.md) remain authoritative until later milestones land. An authorized M7 live-comparison gate completed against the refreshed schema-4 Commercial Auto baseline and its five sanitized fixtures. It preserved quality parity, stayed within its approved cost cap, and recorded separate cold and warm latency decisions below the baseline. This finite corpus remains bounded, not a universal accuracy claim, and does not establish release readiness; private holdouts remain required.

Target extraction runtime:

```text
preflight → route → product module → AI provider → validate → optional verifier → canonicalize
```

- Small extraction runtime with full product-module ownership of schema, prompt/profile, validators, routing metadata, and ontology constraints.
- Thin Gemini adapter. Gemini-specific SDK types stay inside the adapter.
- Deterministic validation with `PASS` / `REVIEW` / `BLOCK` reason codes. Validators detect. They do not invent document facts.
- At most one targeted verifier pass per extraction run, then one revalidation.
- Source-neutral canonical policy draft and writer. The v1 contract lives in `core/canonical_policy.py`. Milestone 6 adds `CanonicalPolicyWriter` for one reviewed persistence path only: `PolicyReviewService.save_reviewed` content-changing create/update. The writer coordinates existing extraction projection persistence with `PolicyRevision` creation in the caller's transaction. The projection seam returns the exact persisted or reused document; declared run/hash provenance is fail-closed; issuance is always revision `#1` on an empty term; and every linked account tenant is checked. It does not depend on Gemini, does not infer tenant, and does not write the operational projection from `snapshot_to_policy_projection`. Exact no-op and identity-only reviewed saves stay outside the writer. A failed reviewed write rolls back every database mutation, including AppEvent and AuditEvent; process logs may record only the error class. Direct, bulk, relationship, manual, and endorsement writes stay revision-free.
- Immutable `PolicyRevision` as historical authority: the `policy_revisions` table and its minimal tenant-scoped create/read/canonical-no-op service landed in Milestone 3, and Milestone 4 added tenant-safe source document/extraction-run provenance plus bounded predecessor-change metadata (`policy_revision_changes`, revision-only `document_links`) for newly created revisions. Milestone 5 added an explicitly invoked, all-or-nothing baseline backfill from the current `Policy` projection into `PolicyRevision #1` (dry-run default; aggregate-count output only). Milestone 6 dual-writes a matching revision on the reviewed content-changing path only. Current `Policy` / child tables remain operational authority. History reads are not cut over.

### Explicit non-goals

Do not introduce during this migration: full OCR infrastructure, document page/region graphs, extraction candidate graphs, evidence graphs, several PDF parsing frameworks, custom extraction model training, a second AI provider merely for abstraction, or repeated AI verifier loops. Do not launch a broad Customer/Account/Party identity redesign, carrier/AMS/CRM integration tables, or a wholesale greenfield schema unless a later approved milestone requires it.
