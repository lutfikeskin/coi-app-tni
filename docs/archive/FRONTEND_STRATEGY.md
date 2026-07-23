# Frontend strategy — FastAPI + Jinja + HTMX

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

**Status (2026-07-20):** FastAPI, Jinja2, and HTMX permanently supersede the former React + TypeScript + Vite roadmap. The canonical migration line is `feat/htmx-jinja-migration`; focused child branches (currently `htmx-extraction-improvement`) may land reviewed work and merge back. The production Streamlit deployment continues to track `main` and must remain usable until each workflow passes its contract and cutover gates.

---

## One-repository model

| Layer | Repo / path | Role |
|-------|-------------|------|
| **Production during migration** | This repo, branch `main` | Existing Streamlit application used by CCM teams; no unfinished migration work is deployed here |
| **Migration line** | This repo, branch `feat/htmx-jinja-migration` (child branches merge back) | FastAPI HTTP application, Jinja templates, HTMX fragments, workers, tests, and deployment definitions |
| **Shared backend** | `core/application/*` + `core/platform/runtime.py` | Business rules, persistence, extraction, COI, integrations, audit, and telemetry used by both presentations |
| **New web presentation** | `web/` | Thin routes, authorization, request validation, presenters, templates, static assets, and secure document streaming |
| **Background execution** | `worker/` | Durable extraction, report, PDF/ZIP, Gmail, Bitrix, backup, retention, and reconciliation jobs |

**One-line strategy:** *Keep Streamlit stable on `main`; build FastAPI + Jinja + HTMX on an isolated branch; move one approved workflow at a time; retire Streamlit only after complete parity and operational proof.*

## Why this stack

The product is form-heavy, table-heavy, and server-owned. Most authoritative behavior already lives in Python application services. A server-rendered frontend keeps validation, authorization, state transitions, and insurance rules close to those services without introducing a second application state model.

FastAPI supplies the HTTP and dependency boundary. Jinja2 renders complete HTML. HTMX progressively replaces selected regions using the same canonical routes. Native navigation and form submission remain the baseline. The only substantial browser dependency beyond HTMX is a pinned PDF.js viewer for consistent memorandum and generated-COI preview.

This is not a revival or merge of the retired June HTMX branches. Those branches predate the current `AppRuntime`, service boundaries, page contracts, provenance guarantees, backup hardening, and security requirements. Reuse current backend services and contracts; do not copy old product routes or templates.

---

## What stays authoritative

- `app.py` and `views/*` remain the production parity reference until their workflows are cut over.
- `core/platform/runtime.py` remains the service composition boundary.
- `core/application/*` owns use cases and must not import FastAPI, Jinja, HTMX, or Streamlit.
- Coverage ontology, canonical limits, recency, duplicate/no-op behavior, identity, policy relationships, COI payload construction, extraction provenance, audit sanitization, and backup rules remain backend-owned.
- SQLAlchemy models and Alembic remain the persistence contract. Existing migrations are immutable.
- `docs/page-contracts/` remains the behavioral cutover authority.

## New application boundaries

Create the web application in this repository:

- `web/app.py` — application factory, middleware, route registration, lifespan, and health endpoints.
- `web/security/` — opaque server sessions, CSRF, capability authorization, safe redirects, rate limiting, trusted hosts/proxies, and security headers.
- `web/routes/` — thin full-page and HTMX handlers grouped by workflow.
- `web/dto/` — Pydantic request/form models and mappings into application commands.
- `web/presenters/` — conversion of application DTOs into template view models; formatting only, never insurance decisions.
- `web/templates/` — Jinja pages, fragments, errors, and macros with autoescape enabled.
- `web/static/css/` — semantic design tokens and accessible component/layout styles.
- `web/static/js/app.js` — HTMX CSRF, focus restoration, and live announcements only.
- `web/static/js/pdf-viewer.js` and `web/static/vendor/pdfjs/` — isolated PDF preview.
- `worker/` — Celery configuration, tasks, schedules, outbox dispatch, and reconciliation.

HTML is the primary product contract. Full-page and HTMX requests use the same stable route; `HX-Request` selects a full page or fragment response. Use `/api/v1` only for integrations, webhooks, or machine clients where HTML is inappropriate.

### Visual-system implementation

The authenticated interface uses a same-origin, no-build CSS layer that translates the production Streamlit visual language (TNI blue selection spine, compact white document surfaces) into the Jinja/HTMX application. Tokens live in `web/static/css/tokens.css`; shared macros in `web/templates/macros/ui.html`. See [`docs/execplans/streamlit_visual_parity_2026-07.md`](execplans/streamlit_visual_parity_2026-07.md).

1. `web/static/css/tokens.css` defines semantic colors, typography, density, spacing, elevation, focus, and compatibility aliases for legacy selectors.
2. `web/static/css/shell.css` preserves the existing layout and feature CSS.
3. `web/static/css/components.css` styles shared server-rendered primitives and interaction states.
4. `web/static/css/pages.css` composes the shell, Dashboard, Database, Process Policies, Create COI, and administration surfaces.

Load the layers in that order from the shared shell. Authentication loads `tokens.css` before `auth.css`. The palette uses cool document surfaces and a policy-blue selection spine; status colors remain reserved for status, and numeric identifiers/amounts use the existing system monospace stack with tabular numerals. Use only system fonts, local static files, and audited inline Jinja SVG when an icon is necessary. Do not add remote fonts, CDNs, React/Babel, a CSS framework, a bundler, a chart library, or a client-side state store for styling.

Styling changes must retain semantic HTML, canonical full-page/HTMX responses, stable fragment IDs, native fallbacks, CSRF and authorization behavior, visible focus, `prefers-reduced-motion`, and the responsive shell drawer. Use existing server-rendered text alongside status color or icons; no status or data outcome may be color-only.

---

## Production security baseline

No workflow is production-ready until the HTTP layer includes:

- Google OIDC application login with exact redirect allowlists, PKCE, one-time expiring state, safe internal returns, and verified identity.
- PostgreSQL-backed opaque sessions with secure `__Host-` cookies, rotation, revocation, idle/absolute expiry, and recent-auth state.
- Synchronizer-token CSRF protection for every state-changing request, including HTMX requests.
- Server-side capability checks at both route and application-service boundaries. Hidden navigation is never authorization.
- Optimistic concurrency and idempotency for writes, destructive actions, provider operations, generation, and delivery.
- Strict Jinja autoescaping, no dynamic user/provider content marked safe, and a CSP without `unsafe-inline` or `unsafe-eval`.
- Rate limits for authentication and sensitive operations.
- Authorized opaque job and artifact identifiers; UUID secrecy alone is not access control.
- Bounded, streamed, quarantined, validated, and malware-scanned uploads.
- Redacted structured errors and logs with correlation IDs.
- Recent authentication for privilege, secret, retention, backup, and restore operations.

See `docs/SECURITY.md` after Milestone 0 creates it.

---

## Durable state and document handling

Do not replace `st.session_state` with large browser state or hidden form blobs.

- Read filters, sorting, pagination, selected resources, and active sections belong in stable URLs.
- Editable, refresh-sensitive workflows use owner-scoped, versioned server drafts with expiry.
- Extraction, reports, PDF/ZIP generation, Gmail batches, Bitrix sync, backup, restore, and reconciliation use durable PostgreSQL job records.
- Celery and Redis dispatch work, but PostgreSQL remains the source of truth through a transactional outbox.
- Uploads and generated documents live in private S3-compatible storage and are referenced by authorized expiring artifact records.
- PDF.js requests same-origin range-capable artifact routes. Object-store keys and filesystem paths never enter HTML.
- Job progress uses small HTMX polling fragments and stops polling at terminal status.

---

## Migration waves

The page-contract waves remain the implementation and cutover order:

1. **Wave 0 — foundation:** authentication, pending/denied access, secure sessions, shell, navigation, permissions, Gmail connection, shared errors, and accessible design-system primitives.
2. **Wave 1 — read-only:** Dashboard, policy search/detail, Database policy/customer/report views, Telemetry, and Audit Log.
3. **Wave 2 — controlled writes:** policy edit/history/deletion, customer identity actions, and Bitrix preview/apply/sync. Customer identity web forms are live per [`docs/execplans/customer_identity_web_writes.md`](execplans/customer_identity_web_writes.md); Bitrix Increments 1–2 (sync, preview, export, confirm-apply) are live on `/admin/bitrix-premiums`; durable preview ids and large-preview pagination remain deferred.
4. **Wave 3 — extraction:** secure upload, durable jobs, review drafts, duplicate and relationship decisions, save, skip, retry, and recovery. ExtractionRun history, secure upload / durable `extraction.process_pdf` jobs, review with scalar/collection editors, Confirm & Save / Discard, and owner-scoped durable review drafts are live on `/policies/process` (Wave 3 Increments 1–7). The 2026-07-17 UX remediation (`70cb851`) hardens failed-job status, replay-safe retry, constrained policy-type routing, and FastAPI Gemini-key composition. The 2026-07-20 Process Policies UX overhaul adds focused upload, actionable/settled queue, shared completion fragment, and a PDF-left review workbench with same-origin PDF iframe CSP. Relationships/endorsement and multi-file batch remain open.
5. **Wave 4 — COI:** single/bulk composition, PDF/ZIP jobs, authorized preview/download, Gmail preparation, confirmation, reconciliation, and results. Wave 4 is code-complete on `/coi/create` as of 2026-07-16: policy/holder selection, editable insured/holder fields, coverage toggles / GL presets including Custom / operations description, Lienholder vehicle multiselect, live PDF preview (optional locally vendored PDF.js), single-PDF and bulk-ZIP Job artifacts with authorized preview/download, and Gmail single/bulk prepare-confirm-reconcile. The 2026-07-17 UX remediation adds the selected-policy rail inset, bounded holder HTMX search, and authoritative driver presentation. The 2026-07-20 Streamlit visual-parity pass reorders Create COI composition and surfaces post-generation download / auto-download / Gmail draft actions on `/coi/create`. Cutover gates (feature flag, browser/accessibility evidence, operator parity, rollback) remain open.
6. **Wave 5 — administration:** users, write-only secret controls, usage, retention, portable application export/import, and restore safeguards.

A workflow may move only when all of the following are true:

1. Its page and flow contracts are `Approved`.
2. Backend DTOs, authorization, transaction ownership, and error behavior are complete.
3. Full-page and HTMX behavior are complete.
4. Unit, integration, browser, accessibility, authorization, CSRF, IDOR, conflict, and rollback tests pass.
5. Metrics, logs, alerts, and an operations runbook exist.
6. Operator parity validation is recorded.
7. A per-workflow feature flag and rollback path are tested.
8. The equivalent Streamlit mutation becomes read-only or unavailable at cutover.
9. The production soak has no unresolved severity-one or severity-two defects.
10. The contract is marked `Implemented` with evidence.

---

## PostgreSQL and hosting

Development may begin before production cutover, but the first production write workflow cannot move until both Streamlit and FastAPI use the same managed PostgreSQL database. The required sequence is:

1. Reconcile and back up SQLite.
2. Migrate to managed PostgreSQL.
3. Run Streamlit against PostgreSQL.
4. Pass deterministic tests and production smoke tests.
5. Soak for at least one business week.
6. Complete database and object-storage recovery drills.
7. Enable web mutations one workflow at a time.

The default hosted topology is Railway Pro for the FastAPI web service, Celery workers, singleton scheduler, managed PostgreSQL, and managed Redis, plus a private S3-compatible object store and malware-scanning service. Production continues to track `main`. Any migration preview uses a separate staging service and hostname bound to `feat/htmx-jinja-migration`; do not repoint the production service.

See `docs/POSTGRES.md` and `docs/RUNBOOK_WEB.md`.

---

## Minimal JavaScript policy

Allowed first-party JavaScript is narrowly scoped:

- HTMX itself, vendored and pinned.
- CSRF-header injection for HTMX requests.
- Focus restoration and accessible live-region announcements after swaps.
- A dirty-leave warning for the small gap between browser edits and the last server draft.
- Debounced HTMX review-draft autosave (blur/input → `POST .../review/draft`) that retargets the review fragment; no client validation store.
- Progressive-enhancement add/remove row cloning for server-rendered collection editors (template clone + index rename only; no client-side insurance validation or state store).
- Multipart upload submit helpers that attach CSRF headers and surface non-OK responses without navigating to POST-only URLs.
- PDF.js bootstrap for document preview.

Do not introduce React, Vue, Svelte, a JavaScript state store, client-side insurance validation, browser-persisted PDFs, runtime CDN dependencies, or a mandatory frontend build pipeline. Prefer native HTML controls, CSS, URL state, server drafts, and backend validation.

---

## Branch and deployment guardrails

- Perform migration work on `feat/htmx-jinja-migration` or reviewed child branches that merge into it.
- Never push migration commits directly to `main`.
- Keep `main` production-stable and continue accepting unrelated production fixes.
- Integrate current `main` changes into the migration branch regularly and rerun the full deterministic suite.
- Do not alter the production deployment branch, hostname, database, or secrets for a staging preview.
- Do not merge retired HTMX branches. Historical code may be inspected only to understand past attempts.
- Do not retire or delete Streamlit code in the same change that launches a replacement workflow.

---

## Verification expectations

Every migrated slice must include service tests, HTTP tests, PostgreSQL integration tests for writes, Playwright browser tests, automated accessibility checks, and an operator walkthrough. Before cutover, run the complete deterministic suite and the affected end-to-end workflow. Run the protected extraction accuracy suite only when extraction behavior changes rather than transport or presentation.

The migration is complete only when all page and flow contracts are `Implemented`, no production-only Streamlit path remains, final data and audit reconciliation passes, recovery has been exercised by someone other than the implementer, and Streamlit retirement is performed as a separate cleanup phase.
