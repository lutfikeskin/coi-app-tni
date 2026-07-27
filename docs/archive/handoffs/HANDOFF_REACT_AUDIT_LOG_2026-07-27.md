# React Audit Log handoff — 2026-07-27

> **Working handoff:** This record describes the exact stopping point for the next contributor. The living implementation plan is [`../../execplans/react_frontend_migration.md`](../../execplans/react_frontend_migration.md); keep its Progress, Surprises & Discoveries, Decision Log, Outcomes & Retrospective, and revision note current while finishing this work.

## Current state

- Worktree branch: `feat/react-audit-log`.
- Parent integration branch: `feat/react-migration`.
- Base: PR #12 (React Telemetry) merged into `feat/react-migration` before this branch was created.
- The Audit Log implementation is present locally and **uncommitted**. It must be reviewed, validated cleanly, committed, pushed, and opened as one focused PR from `feat/react-audit-log` into `feat/react-migration`.
- Production remains on `main`; do not merge this work into `main` or repoint deployment.

Run `git status --short` first. The expected working changes are the Audit API, schemas, React feature and CSS, generated OpenAPI/client types, focused tests, shell routing, `core/audit.py`, and the updated ExecPlan plus this handoff. Do not discard them.

## What is already implemented

The existing Jinja Audit Log at `/admin/audit-log` remains unchanged and is the rollback fallback. When the existing server-owned `audit-log` workflow flag is enabled, the React shell maps the Audit Log navigation item to `/app/audit-log`; disabling it restores the Jinja route with no database or backend rollback.

The new authenticated API is in `web/api/v1/audit.py` and uses the established capabilities:

- `GET /api/v1/audit/options` returns safe filter choices, retention days, and whether the actor can export.
- `GET /api/v1/audit/events` returns server-filtered, server-ordered, paginated audit rows. It accepts `start_date`, `end_date`, `actor_email`, `action`, `category`, `outcome`, `object_type`, and `page`; pages contain at most 100 rows.
- `GET /api/v1/audit/events/{event_uuid}` returns an authorized, sanitized detail record.
- `GET /api/v1/audit/export` produces the existing bounded synchronous CSV behavior and records a sanitized `react_audit_log` export event only for an explicit successful download.

The API returns standard `{data: ...}` envelopes and raw typed values. It re-runs `sanitize_audit_metadata` before serializing detail, so sensitive metadata must not cross the new presentation boundary. `core/audit.py` gained `get_event()` as the narrow lookup needed by the API. `web/api/v1/schemas/audit.py` defines the response contracts and is exported by `web/api/v1/schemas/__init__.py`. `web/api/v1/router.py` includes the new router.

`frontend/src/features/audit/AuditLogPage.tsx` provides independent options, event-list, and detail queries; loading, section/page errors, retry, refresh, empty state, URL-backed filters/page/selected-event state, keyboard-accessible detail dialog, CSV link, and responsive labeled table records. `frontend/src/styles/audit.css` supplies the page styling. It uses existing React, React Router, TanStack Query, native controls, and CSS only; no dependency was added.

`frontend/src/api/client.ts`, `frontend/openapi.json`, and `frontend/src/api/schema.generated.ts` contain the generated and handwritten client additions. `frontend/src/App.tsx`, `frontend/src/main.tsx`, and `web/api/v1/shell.py` wire feature-flagged routing. `tests/test_web_api_audit.py`, `tests/test_web_api_v1.py`, and `frontend/src/features/audit/AuditLogPage.test.tsx` cover the new behavior.

## Decisions that must remain intact

- Do not return document text, provider bodies, local paths, raw metadata, tokens, or secrets. The detail response must continue to sanitize metadata even if stored audit data changes later.
- Keep server ownership of capability checks, retention, filter validation, ordering, pagination, and CSV generation. React presents returned values; it does not recreate audit rules.
- Audit object links deliberately use `/database/policies/{id}`, not `/app/database/policies/{id}`. This stable Jinja route works even if the React Database workflow flag is disabled and still enforces backend authorization.
- Keep CSV export synchronous in this increment. It matches the working Jinja behavior. Do not invent an asynchronous export threshold or job endpoint without a separately approved contract.
- There is no schema migration and no new runtime dependency.

## Verification already recorded

Focused Python tests passed after the final direct-link change:

    .venv/bin/pytest tests/test_web_api_audit.py tests/test_web_audit.py tests/test_web_api_v1.py tests/test_architecture_boundaries.py -q
    29 passed, 107 warnings in 70.70s

After the final change, these frontend checks passed:

    npm --prefix frontend run api:generate
    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run build
    npm --prefix frontend audit --audit-level=high

The build compiled 162 modules and the audit reported zero vulnerabilities. An earlier isolated full frontend run passed all 31 tests. A later combined run was performed while a disposable local FastAPI/SQLite browser-QA server was consuming resources; four pre-existing tests in Database, Dashboard, and Telemetry timed out. The new Audit Log tests passed. This is not enough to claim final green status: rerun the whole frontend suite with no browser-QA server running.

The in-app browser was unavailable because its old session could not attach or open a new tab. A local Playwright fallback against an isolated FastAPI and disposable SQLite database verified sign-in, populated Audit Log data, selecting `policy.saved`, URL state, event detail, safe metadata rendering, desktop 1504x1046, and narrow 390x844 behavior. The narrow page had no horizontal overflow and table cells had responsive labels. The temporary screenshots are under `/tmp/react-audit-desktop.png`, `/tmp/react-audit-detail.png`, and `/tmp/react-audit-mobile.png`; they are transient and must not be committed.

## Exact continuation steps

From the repository root, first ensure no local QA server is running, then perform clean validation:

    git status --short
    npm --prefix frontend test -- --run
    .venv/bin/pytest tests/test_web_api_audit.py tests/test_web_audit.py tests/test_web_api_v1.py tests/test_architecture_boundaries.py -q
    npm --prefix frontend run api:generate
    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run build
    npm --prefix frontend audit --audit-level=high
    .venv/bin/pytest tests/ -v --ignore=tests/test_accuracy.py
    git diff --check

If the full frontend suite fails only while another local server/browser workload is active, stop that workload and rerun it. If a failure reproduces in a clean run, investigate and fix it before the PR. Do not dismiss a deterministic failure as timing.

After reviewing the diff, stage the intended files. Run API drift checking only after staging generated files because `npm --prefix frontend run api:check` compares generated files with the Git index and otherwise reports expected uncommitted generated changes:

    git add core/audit.py web/api/v1 frontend/src tests docs/execplans/react_frontend_migration.md docs/archive/handoffs/HANDOFF_REACT_AUDIT_LOG_2026-07-27.md
    npm --prefix frontend run api:check
    git diff --cached --check
    git diff --cached --stat

Use the repository's commit procedure, create one focused commit, push `feat/react-audit-log`, open a PR into `feat/react-migration`, and wait for both React CI jobs (`frontend` and `runtime-image`) to pass. Update the ExecPlan with exact final results, PR link, and CI durations before declaring Milestone 5 Audit Log complete. The next planned work after that PR is Milestone 6, Process Policies, on its own branch.

## Useful orientation

- Page contract: `docs/page-contracts/pages/08-audit-log.md`.
- Existing Jinja behavior: `web/routes/audit.py`, `web/presenters/audit.py`, `web/templates/pages/audit_log.html`, and `views/audit_log.py`.
- Application-owned audit/telemetry support: `core/application/audit_telemetry_support.py` and `core/audit.py`.
- React design reference: `docs/design/react/dashboard-shell-baseline.png`. It sets the shared shell language; Audit Log intentionally uses truthful compliance filters and audit records instead of dashboard metrics or charts.
- The active ExecPlan records the branch topology, rollback model, prior milestones, decisions, and evidence required for this migration.

Revision note: created at the Audit Log stopping point on 2026-07-27 so a new contributor can finish the uncommitted child branch without chat history.
