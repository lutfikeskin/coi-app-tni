# Build a React frontend over the shared FastAPI application runtime

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agent/PLANS.md`. A contributor should be able to resume the migration using this file and the repository alone, without relying on chat history.

## Purpose / Big Picture

The application currently has two presentation adapters: the Streamlit production interface and an advanced FastAPI/Jinja/HTMX migration interface. The backend has already been separated into application services, database and provider adapters, and durable workers, but most FastAPI routes still accept HTML forms and return HTML fragments. This plan adds a third, temporary presentation adapter: a production-quality React application that consumes a typed JSON API while leaving business rules and runtime work in Python.

After this work, an authenticated operator can open `/app/dashboard`, navigate a responsive React shell, and complete every documented policy, extraction, COI, integration, and administration workflow through FastAPI. The React frontend is built with Node during development and container construction, but the deployed web process remains the existing Python FastAPI service. During migration, Jinja/HTMX continues to serve its existing URLs, React lives under `/app/*`, and both call the same `AppRuntime` services. Each workflow is cut over only after its page contract, automated tests, operator review, telemetry, and rollback gate pass.

## Progress

- [x] (2026-07-26T22:34Z) Audited the backend/runtime boundary and current HTTP surface.
- [x] (2026-07-26T22:34Z) Created the `feat/react-migration` integration branch and `docs/react-migration-execplan` child branch from `feat/htmx-jinja-migration`.
- [x] (2026-07-26T22:34Z) Approved a representative dashboard and application-shell visual baseline.
- [x] (2026-07-26T22:34Z) Saved the approved baseline at `docs/design/react/dashboard-shell-baseline.png` and registered this plan in `docs/execplans/README.md`.
- [x] (2026-07-26T22:40Z) Merged documentation PR #6 into `feat/react-migration` and created `feat/react-api-foundation` from the updated integration branch.
- [x] (2026-07-26T23:09Z) Completed Milestone 1 on `feat/react-api-foundation` and opened PR #7 into `feat/react-migration`. Local acceptance passed, and both GitHub Actions gates passed: `frontend` in 1m10s and `runtime-image` in 1m11s, including proof that Node and npm are absent from the final FastAPI image.
- [x] (2026-07-27T02:07Z) Completed Milestone 2 on `feat/react-app-shell-auth` and opened PR #8 into `feat/react-migration`: typed shell bootstrap, responsive capability-filtered navigation, working transitional links/search, Gmail and usage states, user menu, native CSRF logout, session-expiry/forbidden/error states, mobile focus handling, visual QA, and the deterministic suite. Both GitHub Actions gates passed: `frontend` in 1m15s and `runtime-image` in 1m08s.
- [x] (2026-07-27T06:54Z) Completed Milestone 3 on `feat/react-dashboard` and opened PR #9 into `feat/react-migration`: five typed, capability-protected portfolio regions; feature-flagged `/app/dashboard` routing; parallel section loading/retry/refresh; URL-backed policy lookup; safe transitions to policy detail and Create COI; populated, empty, partial, complete-error, and narrow states; and direct visual QA. Both GitHub Actions gates passed: `frontend` in 1m39s and `runtime-image` in 1m05s.
- [x] (2026-07-27T07:27Z) Completed Milestone 4 read workflows on `feat/react-database-read`: feature-flagged policy/customer search, filters, server pagination, stable detail routes, nested portfolio records, truthful report estimates, and authorized handoffs to the existing audited export/job workflow; Jinja Database routes remain unchanged.
- [x] (2026-07-27T07:31Z) Opened Milestone 4 read PR #10 into `feat/react-migration`; both React CI gates passed (`frontend` in 1m44s and `runtime-image` in 1m15s).
- [x] (2026-07-27T08:48Z) Completed Milestone 4 write workflows and opened PR #11 from `feat/react-database-write` into `feat/react-migration`: typed, CSRF/capability/idempotency-protected policy and customer commands; optimistic concurrency; scalar and collection review screens; history; deletion impact and exact confirmation; customer identity updates; dirty-leave protection; and the unchanged Jinja fallback. Real-browser acceptance passed at 1504x1046 and 390x844, the full deterministic suite passed with 990 tests and 8 environment-dependent skips, and both React CI gates passed (`frontend` in 1m33s and `runtime-image` in 1m07s).
- [x] (2026-07-27T12:50Z) Completed the Telemetry half of Milestone 5 and opened PR #12 from `feat/react-telemetry`: four typed, capability-protected and safely redacted API regions; URL-backed range and pagination state; independent loading/error/retry/refresh behavior; responsive operational summaries and raw ledgers; and feature-flagged navigation with the unchanged Jinja fallback. Browser acceptance passed at the approved desktop target and 390x844-equivalent narrow layout with no horizontal overflow. Both React CI gates passed on the implementation commit (`frontend` in 1m32s and `runtime-image` in 1m10s). Audit Log remains the next separate PR.
- [x] (2026-07-27T14:29Z) Completed the Audit Log half of Milestone 5 and opened PR #13 from `feat/react-audit-log`: typed options, paginated events, sanitized detail, synchronous CSV export, feature-flagged `/app/audit-log` routing with Jinja fallback, URL-backed filters, responsive labeled records, and stable Jinja policy object links. Clean local validation passed (31 frontend tests; 968 deterministic Python tests with 8 skips), and both React CI gates passed (`frontend` in 1m37s and `runtime-image` in 1m16s).
- [x] (2026-07-27T15:51Z) Completed the Process Policies jobs half of Milestone 6 and opened PR #14 from `feat/react-process-policies-jobs`: typed upload/queue/job/manual/runs APIs, feature-flagged `/app/policies/process` with polling queue rails, cancel/retry, as-is save-extracted, manual entry, extraction-run history, and Jinja review handoff. Local validation passed (32 frontend tests; 973 deterministic Python tests with 8 skips), and both React CI gates passed (`frontend` in 1m42s and `runtime-image` in 1m12s).
- [x] (2026-07-27T17:52Z) Completed the Process Policies review half of Milestone 6 and opened PR #15 from `feat/react-process-policies-review`: typed review/document/draft/save/skip APIs, PDF-left React workbench with scalar/collection editors, draft autosave, dirty-leave, Confirm & Save / Discard, and `review_href` remap to `/app/...` when the workflow flag is on. Local validation passed (34 frontend tests; 975 deterministic Python tests with 8 skips), and both React CI gates passed (`frontend` in 1m53s and `runtime-image` in 1m15s).
- [x] (2026-07-28T00:45Z) Completed the Create COI compose half of Milestone 7 on `feat/react-coi-compose`: typed `/api/v1/coi` workspace/holder/compose-refresh/validate APIs, feature-flagged `/app/coi/create` with URL-backed policy/mode/holder state, dirty-leave on policy/mode changes, server validation without PDF generation, and Dashboard/Database handoffs remapped when `create-coi` is enabled. Generation, preview, ZIP, and Gmail remain for `feat/react-coi-delivery`.
- [x] (2026-07-28T01:10Z) Completed the Create COI delivery half of Milestone 7 on `feat/react-coi-delivery`: typed preview/generate/job/artifact/Gmail endpoints under `/api/v1/coi`, React preview iframe + generate/download + Gmail prepare/confirm/reconcile/discard on `/app/coi/create`, URL-backed `job`/`batch` state, and unchanged Jinja `/coi/create` rollback.
- [ ] Milestone 8: implement Bitrix Premiums.
- [ ] Milestone 9: implement administration, backup, and restore in bounded PRs.
- [ ] Milestone 10: collect cutover evidence, promote canonical routes one workflow at a time, and retire obsolete presentation adapters safely.

## Surprises & Discoveries

- Observation: The backend runtime is substantially frontend-agnostic, but the HTTP adapter is not a reusable application API.
  Evidence: `core/platform/runtime.py` exposes application-service factories shared by Streamlit, FastAPI, and workers, while the current `web/routes` tree contains 87 route handlers, 54 explicitly HTML handlers, 64 `TemplateResponse` calls, 172 `Form(...)` bindings, and no route declaring a Pydantic `response_model`.

- Observation: The repository already contains a useful React-looking PolicyParse prototype, but it is not production scaffolding.
  Evidence: `assets/PolicyParse` contains JSX, screenshots, and CSS built around browser-loaded Babel and external assets. The existing migration plan records that it is desktop-only and conflicts with the production Content Security Policy. Treat it as a design reference only.

- Observation: The existing security middleware already supports the request shape React needs.
  Evidence: unsafe HTTP methods accept `X-CSRF-Token`, sessions are opaque and server-side, errors are safe JSON envelopes, and authorization is resolved into `RequestContext` before route execution. React can reuse these controls without introducing token storage or cross-origin authentication.

- Observation: The latest `openapi-typescript` and `@hey-api/openapi-ts` releases both pulled parser versions with high-severity denial-of-service advisories on 2026-07-26.
  Evidence: full `npm audit` reported vulnerable `js-yaml` and `brace-expansion` dependency paths; forcing patched major versions broke the generator at runtime. Replacing the package with the bounded repository-owned generator restored `npm audit` to zero vulnerabilities.

- Observation: The approved Node 24 toolchain remains compatible even though the implementation machine currently runs Node 26.3.0.
  Evidence: React Router 8 requires Node 22.22 or newer and Vite 8 supports Node 20.19 or newer; `frontend/.nvmrc` and the web image deliberately pin Node 24 for reproducible CI and builds.

- Observation: The foundation screen preserves the approved shell's visual language at both desktop and narrow widths without copying unfinished dashboard features into the foundation milestone.
  Evidence: a local Playwright Chromium pass captured 1440 by 1000 and 390 by 844 viewports with no console or page errors. Direct comparison confirmed the PolicyParse mark, policy-blue accent, cool-blue canvas, white bordered surfaces, typography hierarchy, compact geometry, focus treatment, and single-column mobile reflow. The dashboard sidebar, metrics, tables, and alerts are intentionally deferred to their contract-specific milestones.

- Observation: Docker is not installed on the implementation machine.
  Evidence: `docker --version` returned `command not found`. The CI workflow therefore builds `deploy/Dockerfile.web` and asserts that neither `node` nor `npm` exists in the final runtime stage; local verification covered the frontend production asset build but could not execute the container gate.

- Observation: Authentication is already frontend-independent and does not need to be reimplemented in React.
  Evidence: Google OIDC, PKCE/state/nonce handling, approval outcomes, local-development login, cookie rotation, pending/denied pages, logout revocation, and audit events are server-owned in the existing auth routes and application services. The React shell only bootstraps the resolved session, redirects expired sessions through the safe sign-in return path, and submits logout to the existing CSRF-protected endpoint.

- Observation: Transitional shell navigation can remain complete without placeholder React routes.
  Evidence: the typed shell endpoint returns only destinations allowed by resolved backend capabilities. Until each page milestone lands, every item and the global policy search submit to its existing Jinja/HTMX route; direct destination authorization remains server-side.

- Observation: Several attractive Dashboard values in the approved concept are not supported by the current portfolio contract.
  Evidence: the backend exposes current totals, active policies, upcoming expirations, carrier distribution, a six-month expiration timeline, and recently updated policies. It does not expose historical deltas, lapsed alerts, extraction-health claims, or recent-document confidence. Milestone 3 preserves the concept's layout and hierarchy while omitting those unsupported claims.

- Observation: Database read DTOs were already frontend-neutral and required no business-service rewrite.
  Evidence: `PortfolioService.list_policy_summaries`, `get_policy_detail_dto`, `list_customer_summaries`, and `get_customer_detail_dto` return detached paginated dataclasses. Milestone 4 added only typed `/api/v1/database/*` serialization and reused the existing report estimator services; no ORM object crosses the API boundary.

- Observation: The Jinja policy editor's scalar and collection behavior was already service-backed, but scalar parsing still lived in the HTML adapter.
  Evidence: Milestone 4 write work extracted scalar validation into `core/application/policy_edits.py` and now calls it from both Jinja and JSON adapters. Collection parsing continues to use `core/application/policy_collection_edits.py`; the React client receives server-owned coverage and interest options instead of duplicating domain constants.

- Observation: Telemetry aggregation was already application-owned, but its single snapshot shape coupled every section to one request and exposed more row detail than the React overview needed.
  Evidence: `TelemetryQueryService` now provides compatible section DTO methods for overview, usage, incidents, and events. The existing aggregate `snapshot()` still powers Jinja, while `/api/v1/telemetry/*` returns bounded raw typed values and omits metadata, provider bodies, and local paths.

- Observation: Native disclosure state must be owned above paginated query updates.
  Evidence: browser QA initially showed the raw usage ledger collapsing after Next replaced the query data. A controlled `open` state now preserves the operator's disclosure choice, with a regression test covering the transition.

- Observation: The Audit service already owns filtering, retention, ordering, sanitization, and CSV generation, so the React API can remain a thin typed adapter.
  Evidence: `core/application/audit_telemetry_support.py`, `core/audit.py`, and `web/routes/audit.py` provide the existing audited behavior. The new `web/api/v1/audit.py` reuses those service rules, bounds every page to 100 rows, and sanitizes metadata again before returning an event detail response.

- Observation: The in-app browser session was stale during Audit Log acceptance and could neither attach to the existing tab nor create a new one.
  Evidence: the browser control surface returned attachment failures. An isolated FastAPI plus temporary SQLite runtime was therefore exercised with Playwright directly, including populated, filter, detail, desktop, and narrow-screen assertions.

## Decision Log

- Decision: Create `feat/react-migration` from `feat/htmx-jinja-migration` and merge every bounded React child branch into it.
  Rationale: The HTMX migration branch contains the most complete shared-runtime and application-service extraction. A separate integration branch preserves clean page PRs without destabilizing the canonical migration line.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Add a parallel `/api/v1` JSON adapter and keep the existing HTMX routes unchanged until cutover.
  Rationale: Content negotiation would couple caching and response behavior, while converting existing routes would remove the current reference and rollback path. Parallel adapters can call identical application services and be tested independently.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Serve the React single-page application under `/app/*` from FastAPI during migration.
  Rationale: Same-origin serving reuses secure cookies, CSRF, CSP, provider callbacks, and deployment configuration. The prefix prevents collisions with current Jinja/HTMX URLs and gives rollback a simple routing boundary.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Use React, TypeScript, Vite, React Router, TanStack Query, and OpenAPI type generation as the initial dependency set.
  Rationale: These packages cover rendering, routing, server-state concurrency, and contract-safe API calls. Styling, forms, validation presentation, icons, and simple charts remain local to avoid framework lock-in and duplicate backend rules.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Generate TypeScript models from the private OpenAPI document with `scripts/export_openapi.py` rather than a third-party OpenAPI generator package.
  Rationale: Both evaluated generators introduced currently vulnerable YAML/parser dependency trees. The API exporter covers the bounded Pydantic schema constructs used by `/api/v1`, is deterministic and tested, and removes 42 development packages without weakening contract drift checks.
  Date/Author: 2026-07-26 / Codex.

- Decision: Use Node only for development, tests, and asset compilation; do not operate a Node production service.
  Rationale: Vite produces static hashed assets that FastAPI can serve. A multi-stage image build keeps Node and npm out of the final Python runtime.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Evolve, rather than duplicate or discard, the existing visual references.
  Rationale: Page contracts and existing pages preserve workflow knowledge, while the approved React concept establishes a clearer enterprise shell and design system. Every page still requires concept and state review before implementation.
  Date/Author: 2026-07-26 / project owner and Codex.

- Decision: Keep sign-in, OIDC callback, pending, denied, and callback-error presentation server-rendered during the React shell milestone.
  Rationale: These pages are tightly coupled to one-time server auth state and already meet the authentication contract. React integrates the approved-session, expiry, forbidden, and logout states without storing tokens or duplicating authentication decisions.
  Date/Author: 2026-07-27 / project owner and Codex.

- Decision: Link not-yet-migrated React destinations to their current Jinja/HTMX routes.
  Rationale: Every navigation and search control remains functional during incremental migration. A link changes to `/app/*` only in the bounded PR that implements and verifies that destination.
  Date/Author: 2026-07-27 / project owner and Codex.

- Decision: Load shell presentation state from a separate `GET /api/v1/shell` contract in parallel with `GET /api/v1/session`.
  Rationale: Identity/CSRF and operational shell state evolve independently. The shell response contains capability-filtered navigation plus safe Gmail, Gemini, and usage labels; integration failures degrade to explicit unavailable states without blocking navigation.
  Date/Author: 2026-07-27 / Codex.

- Decision: Split the React Dashboard into independently authorized metrics, expirations, analytics, activity, and lookup reads.
  Rationale: Parallel section contracts make partial failure, bounded results, and section-level retry real while keeping calculations, ordering, and authorization in `PortfolioService`. The existing aggregate `dashboard()` method continues to serve Jinja unchanged.
  Date/Author: 2026-07-27 / Codex.

- Decision: Keep Database report generation and tracked-job mutations on the established server-rendered routes during the read-only branch.
  Rationale: The React page can present typed server estimates and working authorized generation/download handoffs without duplicating audit, CSRF, idempotency, artifact, or retry behavior. Native JSON job commands belong with the mutation branch, where their complete state machine can be implemented and tested together.
  Date/Author: 2026-07-27 / Codex.

- Decision: Persist synchronous API mutation receipts in the application database and commit each receipt in the same transaction as its mutation.
  Rationale: A browser retry must not duplicate a save, customer identity change, or deletion. Receipts are scoped by actor, resource action, and key; store only a request fingerprint, stable resource id, safe result label, and replay metadata—not policy/customer payloads or other private values.
  Date/Author: 2026-07-27 / Codex.

- Decision: Split React Telemetry into overview, usage, incidents, and events queries while retaining the aggregate Jinja snapshot.
  Rationale: Independent queries provide real partial-failure and retry behavior, keep raw ledgers bounded, and let the server own time windows, ordering, health classification, and redaction. The `telemetry` workflow flag changes only React routing, so disabling it restores `/admin/telemetry` without backend or database rollback.
  Date/Author: 2026-07-27 / Codex.

- Decision: Keep Audit Log object links on the stable Jinja policy route, `/database/policies/{id}`, rather than linking to the feature-flagged React Database route.
  Rationale: An audited policy link must work when Audit Log is enabled but the React Database workflow is disabled. The existing Jinja route already checks the actor and policy access; using it preserves that durable fallback.
  Date/Author: 2026-07-27 / Codex.

- Decision: Preserve the current synchronous CSV export behavior for Audit Log in this bounded migration increment.
  Rationale: The existing Jinja page exports synchronously and has no specified size threshold or job contract for audit exports. The API retains its same bounded, capability-protected behavior and records one sanitized export event per explicit download; an asynchronous threshold should be introduced only with a separately approved API contract.
  Date/Author: 2026-07-27 / Codex.

- Decision: Keep Process Policies extraction mutations on job-native idempotency keys and disposition stamps rather than `MutationReceiptService`.
  Rationale: Upload, retry, and save already replay through durable `Job` rows and fingerprints. Mixing receipt scopes would duplicate conflict semantics without improving safety.
  Date/Author: 2026-07-27 / Cursor.

- Decision: Feature-flag React Process Policies at `/app/policies/process` while leaving full review workbench links on Jinja `/policies/process/jobs/{uuid}/review` until the review PR.
  Rationale: The jobs milestone can ship upload, queue polling, cancel/retry, manual entry, and as-is save without blocking on PDF/draft/editor parity.
  Date/Author: 2026-07-27 / Cursor.

- Decision: Serve the React review PDF through a same-origin iframe to `GET /api/v1/process-policies/jobs/{uuid}/document` rather than embedding PDF.js in React.
  Rationale: The authorized byte stream already exists for Jinja; iframe reuse keeps CSP posture and avoids a new frontend dependency for this milestone.
  Date/Author: 2026-07-27 / Cursor.

- Decision: When `process-policies` is enabled, remap API `review_href` values to `/app/policies/process/jobs/{uuid}/review`.
  Rationale: Queue and job pages should enter the React workbench under the same flag that already owns Process Policies navigation; disabling the flag restores Jinja review URLs.
  Date/Author: 2026-07-27 / Cursor.

- Decision: When `create-coi` is enabled, remap shell navigation and Dashboard/Database Create COI handoffs to `/app/coi/create` while leaving Jinja `/coi/create` unchanged for rollback.
  Rationale: Matches the Process Policies flag pattern and keeps generation/Gmail on the existing HTML routes until the delivery PR lands.
  Date/Author: 2026-07-28 / Cursor.

- Decision: Keep Create COI compose mutations free of PDF generation and Gmail side effects; expose `validate_compose` on `CoiCompositionService` for typed validation only.
  Rationale: Milestone 7 is intentionally split so operators can review React composition parity before the artifact/delivery state machine is migrated.
  Date/Author: 2026-07-28 / Cursor.

- Decision: Serve Create COI draft and generated PDFs through same-origin iframe/download links to `/api/v1/coi/preview/.../artifact` and `/api/v1/coi/jobs/.../{preview,artifact}`; never embed PDF/ZIP bytes in JSON.
  Rationale: Matches Process Policies document streaming and keeps authorized artifact bytes out of the typed API envelope.
  Date/Author: 2026-07-28 / Cursor.

- Decision: Reuse `present_coi_job_gmail` for typed Gmail panel DTOs so React and Jinja share the same draft-state labels and affordances while credentials stay server-side.
  Rationale: Avoids duplicating draft status rules in the browser; Gmail mutations still require `GMAIL_CONNECT` and resolve credentials in the API adapter.
  Date/Author: 2026-07-28 / Cursor.

## Outcomes & Retrospective

The planning and audit increment established a safe branch topology, confirmed that backend services and workers can remain shared, and identified the missing typed HTTP boundary as the first implementation milestone. Milestone 1 proved the intended composition and merged through PR #7. Milestone 2 added the responsive authenticated shell and merged through PR #8. Milestone 3 delivered the first complete React workflow as a feature-flagged Dashboard. Milestone 4 covers Database reads and writes with the same additive rollback shape. Milestone 5 is complete across Telemetry (PR #12) and Audit Log (PR #13). Milestone 6 is complete across jobs (PR #14) and review (PR #15), with typed upload/queue/review APIs and a feature-flagged React Process Policies workspace while Jinja routes remain the rollback path. Milestone 7 is complete across compose (PR #16) and delivery: React Create COI can compose, preview, generate, download, and drive Gmail draft flows under `/app/coi/create` while Jinja `/coi/create` remains the rollback path. Milestone 8 (Bitrix) is next.

## Context and Orientation

`core/platform/runtime.py` defines `AppRuntime`, the process-scoped factory that owns the SQLAlchemy engine, configuration, artifact store, malware scanner, job dispatcher, provider adapters, and constructors for application services. Presentation code obtains this object through `web/dependencies.py`. Long-running jobs execute through `worker/celery_app.py`, `worker/tasks.py`, and application job executors; the browser must only create, observe, cancel, or retry durable jobs.

`core/application/` owns use cases and returns detached data-transfer objects, meaning ordinary Python values that do not require a live database session. It must not import React, FastAPI, Jinja, HTMX, Streamlit, or Celery. `web/routes/` is currently the FastAPI presentation adapter. Most routes parse query parameters or forms, call `AppRuntime` services, send results through `web/presenters/`, and render `web/templates/`. The new JSON adapter belongs in `web/api/v1/`; it must share services and error/security middleware but must not call existing HTML route functions or parse rendered HTML.

The phrase “single-page application” means that FastAPI returns one React HTML entry document for `/app/*`, and React Router changes page content in the browser. It does not mean that application data or authorization lives in the browser. The phrase “server state” means data loaded from FastAPI, cached and invalidated by TanStack Query. Domain truth, validation, authorization, job state, transactions, and provider effects stay on the server.

The authoritative behavioral specifications live under `docs/page-contracts/`. Before implementing a page, inspect its page contract, any related flow contract, the Streamlit `views/` implementation, the Jinja route/template/presenter implementation, and the approved visual references. Page contracts describe observable behavior, not permission to copy presentation-layer business logic.

The current target deployment in `docs/OPERATIONS.md` consists of FastAPI/Uvicorn, Celery workers and scheduler, PostgreSQL, Redis, private object storage, malware scanning, and observability. Streamlit remains production on `main`. React work must not repoint production or permit a React write while Streamlit and FastAPI use divergent durable databases.

## API Readiness Baseline

The audit found the right backend separation but an incomplete frontend-neutral HTTP contract. `AppRuntime` already exposes factories for sessions, policy queries and persistence, policy review, extraction, portfolio, identity, reports, job operations, COI workflow/query/composition/delivery, Gmail credentials and drafts, admin, backup, audit, telemetry, usage, and Bitrix. These are the canonical entry points for `/api/v1`.

The current FastAPI routes fall into the following migration groups. Authentication and health routes mostly remain transport endpoints. Dashboard, Database, Telemetry, Audit, Process Policies, Create COI, Bitrix, Gmail, and administration require typed JSON resource or command endpoints. Report, PDF, ZIP, CSV, and backup endpoints remain authorized streams but gain JSON job/status resources when asynchronous. Form endpoints are not called from React.

Before adding an endpoint, confirm that the invoked application service returns a detached object, enforces capability and resource authorization at service entry, owns its transaction boundary through the unit of work, and does not require template state. If any condition fails, fix the application-service boundary in the same bounded PR before exposing the endpoint. Do not move the missing logic into the API route.

## Plan of Work

### Milestone 1: API and frontend foundation

Create `feat/react-api-foundation` after this documentation branch merges. Add `web/api/v1/router.py` with an `APIRouter(prefix="/api/v1")`, plus modules for session bootstrap and shared API metadata. Introduce Pydantic response models in `web/api/v1/schemas/`. `GET /api/v1/session` requires an authenticated session and returns only actor id, display-safe email/name, role, capabilities, CSRF token, and enabled React workflow flags. Keep the existing HTML/OIDC endpoints for sign-in and callbacks. A client receiving HTTP 401 navigates to `/` with a safe `/app/...` return target.

Use the existing JSON error envelope from `web/dto/errors.py` and `web/errors.py`. Unsafe requests send `X-CSRF-Token`; the existing security middleware validates it. Mutation inputs use explicit Pydantic models, include `expected_version` wherever the application service has optimistic concurrency, and require `Idempotency-Key` for job creation, destructive actions, saves, generation, provider application, delivery, and restore. Upload endpoints remain multipart. Job-creating responses include a durable UUID, status, status URL, and available actions; artifact content is never embedded in JSON.

Create `frontend/` with Node 24, npm, a committed `package-lock.json`, TypeScript, Vite, React, React DOM, React Router, TanStack Query, ESLint, Vitest, and Testing Library. Generate `frontend/src/api/schema.generated.ts` from FastAPI OpenAPI with the tested repository-owned exporter and add a check that regeneration leaves the worktree unchanged. Keep a small handwritten client around the generated types for credentials, CSRF, correlation id, safe errors, and cancellation. Do not add a component system, CSS framework, form package, runtime validation duplicate, global state framework, chart dependency, external font, or icon dependency.

Add `frontend/src/styles/tokens.css` and shared primitives derived from `docs/design/react/dashboard-shell-baseline.png`. Record exact true-white and cool-blue surfaces, policy-blue accent, semantic colors, border/radius scale, typography, focus treatment, sidebar/container geometry, and responsive breakpoints before page code. Keep icons as local, accessible SVG components using consistent stroke geometry.

Configure Vite to emit hashed assets into a build directory consumed by FastAPI. Add a dedicated `/app` entry and fallback that serves the React HTML only for `/app` and `/app/*`; it must never intercept `/api`, `/auth`, `/health`, artifacts, static assets, or current HTMX pages. In development, Vite proxies `/api` and `/auth` to FastAPI and the security settings permit only the documented localhost alias behavior. In production, FastAPI serves same-origin compiled files under a strict CSP without inline scripts, `unsafe-inline`, external fonts, or CDN assets.

Update the container build to compile the frontend in a Node build stage and copy only static output into the final Python image. Add frontend lint, typecheck, unit, build, OpenAPI drift, and dependency audit jobs to CI. The milestone is complete when `/app` renders the authenticated foundation screen, `/api/v1/session` returns typed JSON for a valid session, unauthenticated access follows the existing login flow, HTMX routes still pass, and the final runtime image contains no Node executable.

### Milestone 2: authentication integration and application shell

Create `feat/react-app-shell-auth`. Build the approved shell with sidebar, top search entry, capability-filtered navigation, user menu, Gmail boundary, shared notices, route-level loading/error/forbidden states, responsive sidebar, skip link, focus management, and logout. React does not implement OIDC or store session tokens; it navigates to existing server auth endpoints and bootstraps the resolved session from `/api/v1/session`. Complete approved, pending, denied, expired, forbidden, and logout states. Verify keyboard navigation, 200 percent zoom, narrow layout, safe return targets, and cookie rotation.

### Milestone 3: Dashboard

Create `feat/react-dashboard`. Before coding, review `docs/page-contracts/pages/02-dashboard.md`, `views/dashboard.py`, the Jinja dashboard route/template/presenter, current captures, the PolicyParse screenshots, and the approved baseline. Implement complete populated, loading, empty, partially unavailable, error, and narrow states in the accepted visual system. Add independent typed portfolio metrics, expirations, analytics, activity, and lookup endpoints backed by `AppRuntime.portfolio`; never invent metrics absent from backend data. Implement the approved metric hierarchy, truthful expiration alert, portfolio overview, expiring-policy table, recent policy activity, refresh, and every navigation action.

### Milestone 4: Database and policy workflows

Use `feat/react-database-read` for bounded search, filters, pagination, policy/customer detail, coverage/vehicle/driver/additional-interest views, reports, jobs, and authorized exports. Use `feat/react-database-write` for policy and customer edits, scalar and collection version conflicts, history, deletion, identity repair, alternate entities, confirmation, and idempotency. Preserve URL state across refresh and back navigation. Do not render unbounded result sets or duplicate normalization, coverage, VIN, NAIC, relationship, or lifecycle rules in React.

### Milestone 5: Telemetry and Audit Log

Use separate `feat/react-telemetry` and `feat/react-audit-log` branches. Each surface needs typed filters, pagination, empty/error states, capability checks, safe redaction, and authorized exports where the contract permits. Telemetry and audit data must not expose secret values, document text, provider bodies, or local paths.

### Milestone 6: Process Policies

Use `feat/react-process-policies-jobs` for upload, malware status, durable extraction submission, queue, status polling, cancel/retry, manual entry, and duplicate/relationship decisions. Use `feat/react-process-policies-review` for immutable source display, PDF view, durable drafts, scalar and collection corrections, dirty-leave protection, optimistic conflicts, confirm/save, discard, and extraction-quality deltas. Exact duplicates link the existing extraction run only. React must not execute extraction, create history directly, or treat model confidence as verified truth.

### Milestone 7: Create COI and Gmail delivery

Use `feat/react-coi-compose` for policy/holder selection, single/bulk modes, operations, coverage and vehicle controls, validation, and refresh-safe composition. Use `feat/react-coi-delivery` for PDF preview and generation, authorized artifacts, bulk ZIP, Gmail draft prepare/confirm/reconcile/discard, and ambiguous outcomes. All insurance decisions, ACORD mapping, PDF generation, recipient rules, Gmail operations, and artifact authorization remain in application services and workers.

### Milestone 8: Bitrix Premiums

Use `feat/react-bitrix-premiums`. Implement sync status, bounded preview, filters, export, hash-bound confirmation, apply, results, retries, and ambiguous states. Provider configuration remains server-only, repeated commands are idempotent, and application services own match and apply rules.

### Milestone 9: Administration, backup, and restore

Use separate branches for user access, settings/usage/retention, and backup/restore when a PR would otherwise mix security domains. Never return configured secret values. Require recent authentication and short-lived, request-bound confirmation tokens for dangerous operations. Backup downloads and restore flows retain quarantine, preview, maintenance mode, transaction, reconciliation, and recovery requirements.

### Milestone 10: cutover and retirement

Keep React under `/app/*` in staging. For each workflow, require an approved contract, API tests, React tests, operator parity evidence, active telemetry, a server-owned feature flag, and verified rollback. At cutover, route the workflow’s canonical path to React while preserving the HTMX adapter behind the rollback flag. Before the first React production write, complete the PostgreSQL, Redis/Celery, object-storage, malware-scanning, backup, and worker gates in `docs/OPERATIONS.md`. Remove HTMX and then Streamlit presentation code only after the soak period and explicit owner approval; never revert a post-write PostgreSQL deployment to stale SQLite.

## Concrete Steps

Work from the repository root. The branch sequence begins as follows:

    git switch feat/htmx-jinja-migration
    git switch -c feat/react-migration
    git switch -c docs/react-migration-execplan

After reviewing and merging this documentation branch into `feat/react-migration`, start the first implementation PR:

    git switch feat/react-migration
    git pull --ff-only
    git switch -c feat/react-api-foundation

Install and verify the frontend only after `frontend/package.json` exists:

    cd frontend
    npm ci
    npm run lint
    npm run typecheck
    npm test -- --run
    npm run build
    npm run api:check

Run backend checks from the repository root:

    pytest tests/test_web_app.py tests/test_web_sessions.py tests/test_architecture_boundaries.py -v
    pytest tests/ -v --ignore=tests/test_accuracy.py

For each later page branch, run its focused web/application tests, affected browser tests, all frontend checks, and the deterministic Python suite. Record exact results in `Progress` and concise proof in `Artifacts and Notes` before stopping.

## Validation and Acceptance

Milestone 1 is accepted when a developer can start FastAPI and the Vite development server, sign in through the existing flow, open `/app`, receive a typed session bootstrap, and see the React foundation screen. A request without a session receives the stable 401 JSON error. An unsafe request without a valid CSRF token receives 403 before service invocation. `/dashboard` still renders the Jinja page, `/api/v1/...` never returns the React HTML fallback, and refreshing a nested `/app/...` route returns the React entry document. The production frontend build contains hashed local assets, passes strict CSP, and the final Python image contains no Node runtime.

Every page milestone is accepted only when all controls perform real backend operations or have an explicit disabled explanation; loading, empty, populated, validation, forbidden, not-found, conflict, retry, success, and refresh states applicable to the contract are implemented; keyboard, focus, screen-reader, 200 percent zoom, narrow viewport, and reduced-motion behavior pass; and there are no unexpected browser console errors, failed requests, mixed content, CSP violations, sensitive-data leaks, or unbounded client rendering.

Before finalizing a visual PR, capture the implementation at the approved concept’s native size when practical and at a narrow viewport. Inspect the approved concept and latest browser screenshot directly. Compare at least copy, hierarchy, typography, palette, icon treatment, spacing/container geometry, responsive behavior, and interaction state. Record a fidelity ledger in the PR. Fix every material mismatch rather than accepting approximate parity.

## Idempotence and Recovery

All changes before cutover are additive. Re-running npm installation, type generation, builds, and tests is safe. Generated TypeScript API types are deterministic and committed; `npm run api:check` regenerates them and fails on drift. Local build output and screenshots remain ignored unless a file is an explicitly approved design artifact.

If the API foundation fails, remove or disable only the `/api/v1` router and `/app` mount; existing HTMX routes continue unchanged. If a React workflow fails after staging promotion, disable its server-owned feature flag and return the canonical path to HTMX. Do not delete shared application services, migrations, artifacts, or job records as part of UI rollback. After production PostgreSQL receives new writes, recovery uses PostgreSQL snapshot or point-in-time recovery and never the old SQLite file.

## Artifacts and Notes

The approved representative concept is stored at `docs/design/react/dashboard-shell-baseline.png`. It defines the shared shell and dashboard design language but does not replace the page-specific design approval required by later milestones.

Initial audit proof:

    current route handlers: 87
    explicitly HTML handlers: 54
    TemplateResponse calls: 64
    Form(...) bindings: 172
    declared response_model handlers: 0

The useful conclusion is not that the backend must be rewritten. `AppRuntime` already centralizes shared services and durable processes. The missing layer is a typed, frontend-neutral HTTP adapter over those services.

Documentation verification on the initial plan branch:

    .venv/bin/python -m pytest tests/test_documentation_contracts.py -q
    11 passed in 0.04s

Milestone 1 local verification:

    .venv/bin/python -m pytest tests/test_web_api_v1.py tests/test_export_openapi.py -q
    7 passed, 2 warnings in 1.70s

    .venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py
    971 passed, 8 skipped, 9 warnings in 74.24s

    npm run api:check; npm run lint; npm run typecheck; npm test; npm run build; npm audit
    all commands exited 0; 2 frontend tests passed; Vite built 123 modules; 0 vulnerabilities

    Playwright Chromium, mocked GET /api/v1/session
    1440x1000 and 390x844 captures; 0 console or page errors

    .venv/bin/python -c 'import pathlib, yaml; yaml.safe_load(pathlib.Path(".github/workflows/react-foundation.yml").read_text())'
    workflow YAML parsed successfully

Container verification is delegated to the PR's `runtime-image` CI job because Docker is unavailable locally. The job builds the multi-stage image and fails if `node` or `npm` is present in the final FastAPI stage.

Milestone 1 PR verification:

    PR #7: https://github.com/lutfikeskin/coi-app-tni/pull/7
    frontend: passed in 1m10s
    runtime-image: passed in 1m11s

Milestone 2 verification:

    .venv/bin/python -m pytest tests/test_web_api_v1.py tests/test_web_shell.py tests/test_web_auth.py tests/test_web_sessions.py tests/test_web_gmail.py tests/test_architecture_boundaries.py -q
    43 passed, 2 warnings in 5.28s

    npm run lint; npm run typecheck; npm test; npm run build; npm audit
    lint and typecheck exited 0; 6 tests passed; Vite built 130 modules; 0 vulnerabilities

    Playwright Chromium with mocked typed session and shell responses
    1536x1046, 390x844, mobile drawer, and 720px reflow passed; skip link, Gmail confirmation, Escape close, 0 console errors, and 0 unexpected failed requests

    .venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py
    974 passed, 8 skipped, 9 warnings in 75.25s

    PR #8: https://github.com/lutfikeskin/coi-app-tni/pull/8
    frontend: passed in 1m15s
    runtime-image: passed in 1m08s

Direct `view_image` comparison against `docs/design/react/dashboard-shell-baseline.png` confirmed the PolicyParse mark, rail/header geometry, policy-blue active/navigation treatment, true-white surfaces, cool-blue canvas, typography hierarchy, compact local SVG icon family, user identity placement, search treatment, mobile reflow, and drawer behavior. Dashboard data regions, notification/security icons, and migrated `/app/*` page links remain intentional omissions until their controls have real backend behavior.

Milestone 3 local verification:

    .venv/bin/python -m pytest tests/test_web_api_dashboard.py tests/test_web_api_v1.py tests/test_web_dashboard.py tests/test_application_services.py::test_portfolio_dashboard_data_includes_totals_usage_and_buckets tests/test_architecture_boundaries.py -q
    23 passed, 2 warnings in 5.54s

    npm run api:check; npm run lint; npm run typecheck; npm test -- --run; npm run build; npm audit --audit-level=high
    API contract stable; lint and typecheck exited 0; 12 tests passed; Vite built 139 modules; 0 vulnerabilities

    Playwright Chromium with mocked typed Dashboard responses
    1504x1046 and 390x844 passed; refresh, expiration switch, lookup selection, transition URLs, settled mobile drawer, Escape close, 0 console errors, and 0 unexpected failed requests

    .venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py
    979 passed, 8 skipped, 9 warnings in 103.68s

    PR #9: https://github.com/lutfikeskin/coi-app-tni/pull/9
    frontend: passed in 1m39s
    runtime-image: passed in 1m05s

Direct `view_image` comparison against `docs/design/react/dashboard-shell-baseline.png` confirmed the native-size shell geometry, first-viewport hierarchy, white/cool-blue palette, metric and control typography, warning treatment, analytics/table container model, compact row density, and responsive drawer. Intentional data-truth deviations are five current metrics instead of four trend cards, one supported expiration warning instead of invented lapsed/pipeline alerts, carrier and expiration magnitude displays instead of unsupported historical trends, and recent policy activity instead of recent document confidence.

Milestone 4 read verification:

    .venv/bin/pytest tests/test_web_api_database.py tests/test_web_api_v1.py tests/test_web_api_dashboard.py -q
    17 passed

    .venv/bin/pytest tests/test_web_database.py tests/test_architecture_boundaries.py tests/test_export_openapi.py -q
    51 passed

    npm test -- --run; npm run lint; npm run typecheck; npm run build; npm audit --audit-level=high
    18 tests passed; lint and typecheck exited 0; Vite built 149 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
    984 passed, 8 skipped in 78.52s

Playwright Chromium against the real local FastAPI build exercised sign-in, the populated policy table, policy detail, Customers, Reports, and the 390x844 responsive record view. The 1504x1046 and 390x844 captures had zero console errors, zero failed requests, and no horizontal overflow. Direct `view_image` comparison with `docs/design/react/dashboard-shell-baseline.png` confirmed true-white/cool-blue surfaces, shell and header geometry, policy-blue navigation/selection treatment, typography hierarchy, compact table density, status colors, and mobile labeled records. Intentional deviations are Database-specific tabs, filter controls, tables, and detail sections driven by the approved PC-04 contract; no unsupported metrics or decorative concepts were added.

    PR #10: https://github.com/lutfikeskin/coi-app-tni/pull/10
    frontend: passed in 1m44s
    runtime-image: passed in 1m15s

Milestone 4 write verification:

    .venv/bin/pytest tests/test_web_api_database_mutations.py tests/test_api_mutation_receipt_migration.py -q
    6 passed

    .venv/bin/pytest tests/test_web_api_database.py tests/test_web_database.py tests/test_customer_database.py tests/test_architecture_boundaries.py -q
    62 passed

    npm run typecheck; npm run lint; npm test -- --run; npm run build; npm audit --audit-level=high
    Typecheck and lint exited 0; 22 tests passed; Vite built 157 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
    990 passed, 8 skipped in 84.46s

The in-app Chromium browser exercised local sign-in, scalar review/save with persistent completion status, URL-backed section switching, collection rendering, readable policy history, and customer entity creation against a disposable real FastAPI/SQLite runtime. Captures at 1504x1046 and 390x844 had zero console warnings/errors and no page-level horizontal overflow. Direct `view_image` comparison with the approved baseline confirmed the established shell geometry, cool-blue canvas, white bordered panels, policy-blue selection/action hierarchy, compact record density, and narrow single-column editor. Database-specific editor tabs, field groups, change review, history records, and destructive-action treatment are intentional workflow-driven deviations; no unsupported business data is shown.

    PR #11: https://github.com/lutfikeskin/coi-app-tni/pull/11
    frontend: passed in 1m33s
    runtime-image: passed in 1m07s

Milestone 5 Telemetry local verification:

    .venv/bin/pytest tests/test_web_api_telemetry.py tests/test_web_telemetry.py tests/test_application_services.py tests/test_platform_runtime.py tests/test_web_api_v1.py tests/test_architecture_boundaries.py -q
    72 passed

    npm test -- --run; npm run lint; npm run typecheck; npm run build; npm audit --audit-level=high
    28 tests passed; lint and typecheck exited 0; Vite built 160 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
    995 passed, 8 skipped in 91.44s

The in-app Chromium browser exercised URL-backed 24-hour filtering, parallel Refresh, raw usage pagination, and disclosure-state retention against a disposable FastAPI/SQLite runtime. The 1504x1046 target and narrow 390x844 layout had no page-level horizontal overflow; mobile tables became labeled records and the checked console remained free of warnings/errors. Direct `view_image` comparison with `docs/design/react/dashboard-shell-baseline.png` confirmed the established rail/header geometry, cool-blue canvas, white bordered surfaces, policy-blue navigation and magnitude treatment, compact metric/table hierarchy, and single-column narrow reflow. Telemetry-specific health, extraction, COI, usage, incident, and event data replace the Dashboard concept content by design; all values come from the application ledger, and no trends, provider bodies, metadata payloads, secrets, document text, or local paths are invented or exposed.

    PR #12: https://github.com/lutfikeskin/coi-app-tni/pull/12
    frontend: passed in 1m32s
    runtime-image: passed in 1m10s

Milestone 5 Audit Log verification:

    npm --prefix frontend test -- --run
    31 tests passed

    .venv/bin/pytest tests/test_web_api_audit.py tests/test_web_audit.py tests/test_web_api_v1.py tests/test_architecture_boundaries.py -q
    29 passed, 107 warnings in 10.35s

    npm --prefix frontend run api:generate
    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run build
    npm --prefix frontend audit --audit-level=high
    all exited 0; Vite built 162 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
    968 passed, 8 skipped in 102.16s

Direct Playwright acceptance against an isolated FastAPI/SQLite runtime verified populated Audit Log data, URL-backed filtering, sanitized detail, desktop 1504x1046, and narrow 390x844 layouts with no horizontal overflow. Temporary captures under `/tmp` are not repository artifacts. Audit-specific compliance filters and event records replace Dashboard concept content by design; values come from the existing audit service, object links stay on Jinja `/database/policies/{id}`, and metadata is re-sanitized before detail serialization.

    PR #13: https://github.com/lutfikeskin/coi-app-tni/pull/13
    frontend: passed in 1m37s
    runtime-image: passed in 1m16s

Milestone 6 Process Policies jobs verification:

    npm --prefix frontend test -- --run
    32 tests passed

    .venv/bin/pytest tests/test_web_api_process_policies.py tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_architecture_boundaries.py tests/test_web_api_v1.py -q
    80 passed

    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run build
    npm --prefix frontend audit --audit-level=high
    all exited 0; Vite built 167 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
    973 passed, 8 skipped in 317.79s

    PR #14: https://github.com/lutfikeskin/coi-app-tni/pull/14
    frontend: passed in 1m42s
    runtime-image: passed in 1m12s

Milestone 6 Process Policies review verification:

    npm --prefix frontend test -- --run
    34 tests passed

    .venv/bin/pytest tests/test_web_api_process_policies.py tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_architecture_boundaries.py tests/test_web_api_v1.py -q
    82 passed

    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run build
    npm --prefix frontend audit --audit-level=high
    all exited 0; Vite built 169 modules; 0 vulnerabilities

    .venv/bin/pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
    975 passed, 8 skipped in 265.47s

    PR #15: https://github.com/lutfikeskin/coi-app-tni/pull/15
    frontend: passed in 1m53s
    runtime-image: passed in 1m15s

Milestone 7 Create COI compose verification:

    npm --prefix frontend run lint; npm --prefix frontend run typecheck; npm --prefix frontend test -- --run; npm --prefix frontend run build
    lint/typecheck exited 0; 43 frontend tests passed; Vite built 180 modules

    .venv/bin/pytest tests/test_web_api_coi.py tests/test_web_api_v1.py tests/test_web_coi.py tests/test_architecture_boundaries.py tests/test_export_openapi.py -q
    53 passed

    .venv/bin/pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
    982 passed, 8 skipped in 93.07s

Milestone 7 Create COI delivery verification:

    npm --prefix frontend run lint; npm --prefix frontend run typecheck; npm --prefix frontend test -- --run src/features/create-coi; npm --prefix frontend run build
    lint/typecheck exited 0; 2 Create COI frontend tests passed; Vite built 181 modules

    .venv/bin/pytest tests/test_web_api_coi.py tests/test_web_coi.py tests/test_web_api_v1.py tests/test_architecture_boundaries.py tests/test_export_openapi.py -q
    focused COI/API suite passed

    .venv/bin/pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
    983 passed, 8 skipped

## Interfaces and Dependencies

Create `web/api/v1/router.py` with an exported `router` whose prefix is `/api/v1`. Create Pydantic models in `web/api/v1/schemas/`; never return SQLAlchemy objects. Keep the existing error payload compatible with `web.dto.errors.ErrorResponse`. The first endpoint is:

    GET /api/v1/session

Its successful response contains a `data` object with display-safe actor identity, role, an ordered list of capability strings, a CSRF token, and workflow flags. It contains no session token, OAuth token, credential status secret, database model, or provider configuration. HTTP 401, 403, 404, 409, 422, 429, and 5xx responses use the stable safe error envelope.

Create `frontend/src/api/schema.generated.ts` from FastAPI OpenAPI and a handwritten `frontend/src/api/client.ts` that sends same-origin credentials, `Accept: application/json`, `X-CSRF-Token` for unsafe methods, optional `Idempotency-Key`, and `X-Correlation-ID`. It parses the safe error envelope, aborts cancelled requests, and never automatically retries mutations. The repository-owned generator in `scripts/export_openapi.py` supports references, objects, arrays, nullable unions, enums, maps, and primitive Pydantic schema types; expand its tests before using a new schema construct. TanStack Query owns server-state caching and invalidation. React Router owns `/app/*` navigation. Component-local React state owns transient display controls. No browser global store owns authorization or domain truth.

Use React, React DOM, React Router, and TanStack Query as runtime dependencies. Use TypeScript, Vite, ESLint, Vitest, Testing Library, and accessibility test support as development dependencies. Generate API types locally without a runtime or development generator dependency. Any additional dependency requires a dated Decision Log entry covering purpose, security and maintenance posture, license, bundle cost, alternatives considered, and removal strategy.

Revision note: created on 2026-07-26 to replace the HTMX frontend target with an incremental React target while preserving the shared Python runtime, current production safety, and page-by-page review discipline. Updated later that day after Milestone 1 implementation exposed unsafe third-party OpenAPI generator dependency trees; the plan now records the tested repository-owned generator and current verification state. Updated on 2026-07-27 after the Telemetry half of Milestone 5 completed browser and repository-wide acceptance, again at the Audit Log stopping point, after PR #13 closed Audit Log, after PR #14 closed the Milestone 6 Process Policies jobs half (`frontend` 1m42s, `runtime-image` 1m12s), and after PR #15 closed the Milestone 6 review half (`frontend` 1m53s, `runtime-image` 1m15s).
