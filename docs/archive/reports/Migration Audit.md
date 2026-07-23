All three workers have reported. I've cross-checked their evidence against my own review of the ExecPlan, the durable-job core, and the extraction review slice. Here is the audit.

---

# Migration audit — Streamlit → FastAPI/Jinja/HTMX (`feat/htmx-jinja-migration`)

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Verdict up front

This is one of the healthiest incremental migrations I've reviewed. The branch is 37 commits ahead of `main` (235 files, +29,662 lines), the full deterministic suite is green (**790 passed, 8 skipped, 0 failed**), production Streamlit is untouched, and the living ExecPlan (`docs/execplans/htmx_jinja_migration.md`) is a genuinely truthful execution record — every increment lists what shipped, what was deliberately *not* shipped, and the test evidence. The governance chain (strategy → architecture → page contracts → ExecPlan) is real and being followed, not decorative.

That said, the audit found one clear architecture-boundary breach, a handful of security gaps, and several deferred gates that are now the actual critical path. Findings below, ordered by severity.

## Findings (code-review, by severity)

### High

**H1. Insurance domain logic has leaked into `web/routes/database.py`** — found by the [web-layer survey](765f07e1-b61f-445e-ba44-14f7994328c1). The route module (1,247 lines, the only file over the 1k-line rule) imports `COVERAGE_REGISTRY`, `validate_coverage`, `coerce_limit_int`, `normalize_vin`, `parse_gvw_pounds` and implements coverage/vehicle row parsing and edit-blocker rules inline (e.g. `_parse_coverage_rows`, `_coverage_edit_blocker` around lines 568–647). This directly violates the "web adapters must not own insurance rules" hard constraint in `AGENTS.md`. When Streamlit's edit dialog and the web editor drift, they will validate differently. The parsing/validation belongs in a `core/application` command (as was done correctly for customer identity writes). `web/presenters/database.py` (1,011 lines) has the same coupling for dropdown options.

**H2. Exception text is rendered into HTML in `web/routes/bitrix.py`** (lines ~220–224, 313–318, 440–447): broad `except Exception as exc` blocks embed `{exc}` in the response. Provider exceptions can carry URLs, hostnames, or payload fragments. Everything else in the web layer uses safe typed errors; Bitrix is the one outlier and is an easy fix (map to a generic "sync failed" message, log the detail server-side).

**H3. Extraction review snapshots expire after 1 hour** (`DEFAULT_RESULT_ARTIFACT_TTL` in `core/application/extraction_jobs.py`), and the beat cleanup task deletes expired artifacts. An operator who uploads a PDF and reviews it after lunch gets "re-upload the PDF" — which re-runs Gemini extraction (token cost, new ExtractionRun). This is my own finding from reading the slice. For a human-review workflow, the snapshot TTL should be closer to the 24-hour source-PDF TTL, or reviews should be blocked from expiry until disposed.

### Medium

**M1. Security gaps** — from the [security/coverage audit](639de9ac-4856-4d6e-96e4-82f9652dbbd7). The good news first: every authenticated mutation route has both middleware CSRF and a capability check, report-job artifact downloads re-verify actor ownership, expiry, SHA-256, and set `private, no-store` + `nosniff`, and no template renders provider secrets. The gaps:
- `GET /admin/audit-log/export` (`audit.py:166–169`) is missing `Cache-Control: private, no-store`, contrary to `docs/SECURITY.md`.
- No login-scoped brute-force limiter — local login sits under the shared 60/min mutation limit only.
- Production settings don't fail closed when Google OIDC is unconfigured (`web/settings.py` validates origin/HTTPS/password but boots without OAuth credentials).
- No HTTP-level test that user B cannot download user A's artifact (ownership is enforced and service-tested, but the IDOR test the strategy doc requires is missing at the route level).

**M2. Uploads are JavaScript-dependent.** The CSRF middleware only extracts `_csrf` from urlencoded bodies; multipart uploads rely on the `X-CSRF-Token` header injected by the `fetch` handler in `app.js`. This fails closed (safe), but it means the upload form does not work without JavaScript — against the strategy's "native form submission remains the baseline" principle. Either parse `_csrf` from multipart bodies in the middleware or document the exception.

**M3. Review disposition writes are not fenced.** `_stamp_review_disposition` mutates `result_summary_json` after a plain read-check; two concurrent save/skip requests could both pass `_replay_or_conflict_disposition` and one save plus one discard could both be recorded. Harmless on today's single-worker SQLite, but this is exactly the class of race the Postgres contention suite exists to catch — worth adding before multi-worker cutover.

**M4. Minimal-JS policy drift.** `app.js` contains ~100 lines of add/remove row editors for vehicles/drivers/coverages/interests — four near-identical handlers that are outside the documented allowed scope (CSRF, focus/live-region, dirty-leave, PDF.js). It's reasonable progressive enhancement, but the policy in `AGENTS.md`/`FRONTEND_STRATEGY.md` should either be amended to allow it or the handlers consolidated/justified. There's also a real but uncommitted change to `app.js` in the working tree (upload error announcement) — commit or revert it deliberately.

### Low

- `web/routes/auth.py` queries/creates `AppUser` via the ORM directly in the route; user bootstrap belongs in an application service.
- `core/application/job_dispatch.py` imports `worker.tasks` (Celery) inline — a documented exception would help, since the rule says Celery lives in `worker/` only.
- Naive `datetime.utcnow()` throughout (3,055 deprecation warnings in the suite) — already a known, deliberately deferred, repo-wide item; it will break on a future Python upgrade, so it needs a scheduled coordinated fix, not incidental changes.
- Heavy per-route duplication of the `HX-Request` fragment-vs-full-page branching and CSRF/template boilerplate; `bitrix.py`'s `_render_page` helper is the better pattern and could be extracted for all workspaces.
- `JobOperationsService.claim()` overwrites `started_at` on every retry attempt — minor telemetry inaccuracy.
- Seven stale permission-locked scratch dirs (`.pytest_tmp_*`, `.test-tmp-*`) in the repo root warrant cleanup.

## How the implementation is going

The dependency direction is correct and enforced by AST tests: routes parse/authorize HTTP, `AppRuntime` composes services, application queries return detached DTOs, presenters format only (with the H1 exception). The durable job infrastructure is genuinely well-engineered — lease-fenced atomic claim/complete, transactional outbox with UUID-only envelopes, idempotent creation, cooperative cancel/retry, beat reconciliation, and both SQLite and opt-in Postgres contention tests. Completed so far: Waves 0–1 fully, Wave 2 substantially (policy edits/deletion, customer identity writes with new aggregate versioning, Bitrix sync/preview/apply), Milestone 3 report jobs for all four export types, and Wave 3 through editable-scalar extraction review (Increments 1–5).

## How it will continue — the real critical path

The remaining feature work (Wave 3 collection editors, Wave 4 COI/Gmail, Wave 5 admin/backup) is well-scoped in the ExecPlan. But the items that actually gate production cutover are all environmental, and none of them advance by writing more Python:

1. **Docker is unavailable on this machine**, so the live Postgres contention suite and MinIO restart/orphan soak (`scripts/soak_job_infra.py --all`) have never run. Every handoff entry since increment 4 repeats this blocker. Until it runs, production async jobs stay flag-gated on unproven distributed semantics.
2. **Shared managed PostgreSQL** — per `FRONTEND_STRATEGY.md`, no production write workflow can cut over until Streamlit and FastAPI share the same Postgres, with a one-week soak. This is the single biggest sequencing gate and hasn't started.
3. **Browser/accessibility evidence** is blocked (no permitted Playwright browser); all verification is HTTP-level. The team correctly refuses to misrepresent this, but it means zero pixel/WCAG evidence exists across ~9,000 lines of new UI.
4. **Feature-flag and rollback evidence** per workflow is required by the cutover checklist and not yet recorded for anything.

## What can be done better

In priority order: (1) extract the collection-edit validation out of `web/routes/database.py` into application commands — it's the one structural violation and it grows with every editor added; (2) fix the Bitrix exception leakage and audit-export cache header — both are one-line class fixes; (3) unblock the environment gates (Docker soak, staging browser harness) before adding more feature increments, since the deferred-gates list is now longer-lived than any code gap; (4) lengthen the review-artifact TTL; (5) add the missing HTTP-level IDOR and login-throttle tests; (6) reconcile the minimal-JS policy with reality.

The pattern to preserve: the customer-identity slice (design ExecPlan → schema+commands+tests → web forms, three separate increments) is the model for how Wave 4 COI/Gmail should be built — don't let COI shortcuts repeat the `database.py` boundary drift.