# Migrate the operational frontend to HTMX 4

This living ExecPlan follows `docs/execplans/PLANS.md`.

## Purpose / Big Picture

Agency staff should navigate without unnecessary document reloads, keep typing
through draft saves, and receive useful validation without losing selections or
document previews. Upgrade the existing FastAPI/Jinja frontend, not its business
services. Do not merge, deploy, or call live external providers.

## Progress

- [x] (2026-09-12) Inspected main c3ff565 and official HTMX 4.0.0 release/docs.
- [x] (2026-09-12) Baseline: nine static HTMX tests and three browser tests passed.
- [x] (2026-09-12) Created codex/htmx-4-migration; first edit updated AGENTS.md.
- [x] Vendor runtime and migrate attributes, events, and response contracts.
- [x] Implement scoped navigation, safe errors, and dirty-state guards.
- [x] Simplify autosave and retain COI correctness protections.
- [ ] Run focused browser tests, upgrade checker, and project closure suite.
- [ ] Review final changes and record evidence/limitations.

## Surprises & Discoveries

HTMX 4 sends HX-Target as tag#id and HX-Request-Type as full or partial. Existing
routes often inspect HX-Request alone. Its after:request event occurs before the
swap, unlike assumptions in existing autosave completion code. Unexpected error
responses swap by default, requiring explicit suppression. Upload.js uses its
own XHR for progress/cancellation; that transport is independent of HTMX.

Browser testing exposed lifecycle details that matter here: HTMX dispatches
completion events on document when the source was detached, and updates history
before before:swap. Global listeners therefore bind to document and reject
unexpected responses in after:request, before swapping or changing the URL.
Install those guards before the runtime starts load-triggered COI requests.
Morphing preserves the caret but can overwrite newer unfocused values; restore
queued live values and advance the baseline only for acknowledged values.
Form validation occurs before config:request: hx-validate=false on the review
form allows draft saves while native final submission still validates normally.

During implementation main advanced from c3ff565 to b7784b8 (COI selection and
preview fixes). Integrate that existing work into this branch, adapting its new
target parsing and inherited synchronization contracts, before final acceptance.

## Decision Log

2026-09-12, lead: pin 4.0.0 locally and keep strict CSP. Adopt explicit inheritance,
scoped boost with outerSync, scoped status swaps, form-only outerMorph, and one
targeted draft-notice partial. These address real existing custom code or reloads.
Retain autosave serialization/version/retry protections and COI stale-preview
checks. Defer global morphing, preload, animation, streaming/reactive extensions,
and upload transport replacement: no demonstrated benefit justifies their cost.

## Outcomes & Retrospective

Implementation is in progress. Baseline tests establish existing behavior only.

Intermediate acceptance: 16 migration browser tests passed together (including
both Navigation API and forced popstate cancellation). Earlier migrated COI suite:
12 passed; process/navigation/COI combined: 32 passed. Final closure evidence is
recorded below after integrating concurrent main changes.

## Context and Orientation

`web/templates/shell/base.html` loads locally vendored HTMX and external scripts.
`web/static/js/app.js` owns CSRF, validation and COI request guards;
`review-draft-autosave.js` owns one in-flight draft save, queued edits, retries,
and focus restoration. `dirty-leave.js` currently resets all baselines on swaps.
Routes in `web/routes` return full pages or targeted HTML fragments. A fragment
is HTML intended to replace one region rather than the full document.
`tests/e2e` already runs Playwright against a seeded local FastAPI server.

## Plan of Work

First vendor official 4.0.0 with license/provenance and migrate all runtime event
and attribute consumers. Use request context fields directly, and completion
hooks that run after swapping. Add small shared full/partial and target helpers;
change only response-selection branches, preserving public routes and fields.

Next boost internal navigation into #main-content with outerSync (sync the
container attributes, replace its children) and full-page selection. Keep the
shell and native mutation/download/auth/upload paths. Restore history into the
same region; initialize new controls without duplicate listeners. Update title,
active navigation and focus. Unexpected 4xx/5xx or non-HTML responses must leave
working controls intact; use hx-status for expected 409/422 HTML validation.
Guard navigation and history when dirty; cancelled navigation must retain URL
and content. Initialize baselines only for new forms or acknowledged saves.

Finally morph only the draft form, retaining stable field IDs and the PDF frame
outside the swap. A morph updates existing nodes instead of replacing them.
Preserve queued edits and successful-request baselines, stop conflict/validation
retry loops, coordinate final saves/discard with autosave, and ignore detached
responses. A targeted hx-partial should replace manual draft-notice parsing.
Remove focus restoration only when browser evidence proves it unnecessary.
Migrate COI request fingerprints to context; keep idempotency and stale guards.

## Concrete Steps

Run from the repository root with .venv/Scripts/python.exe. Use temporary files
under work. Review each bounded change before broader tests. Commands:

    ./.venv/Scripts/python.exe -m pytest tests/test_web_htmx_contracts.py -q
    npx htmx.org@4.0.0 upgrade-check -- web/templates web/static/js
    ./.venv/Scripts/python.exe -m pytest tests/e2e -q
    ./.venv/Scripts/python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

Tests use synthetic data and stubs; do not load production fixtures or provider
credentials. E2E fixtures start a local server on a free port and use system Edge
on Windows. Browser subprocesses/temp directories may require sandbox approval.

## Validation and Acceptance

Prove navigation by document-request counts, URL/title/active-link changes and
Back/Forward; retain collapsed/mobile navigation. Test cancellation while dirty,
unrelated swaps, failed save, session expiry, CSRF and non-HTML failure behavior.
Delay draft responses while editing multiple fields; check current values,
caret, bounded retries, version conflicts, final save/discard and PDF frame
identity. Test COI policy/holder switching, single/bulk generation, stale previews,
downloads and idempotency. Recheck queue polling, file selection/cancellation,
database editing and reports. Inspect browser console and rendered output.
Record actual counts and failures below; do not equate static tests with UI proof.

## Idempotence and Recovery

No schema or data migration is required. Keep changes on the migration branch;
do not alter unrelated worktrees or the Vue port. Revert migration commits as a
unit if rollback is required. Do not delete or reset unrelated work.

## Artifacts and Notes

Official source: https://four.htmx.org/announcements/2026-08-28-htmx-4.0.0-is-released
Migration: https://four.htmx.org/docs/whats-new-in-htmx-4
Events: https://four.htmx.org/docs/htmx-events-guide
Baseline browser scenarios: sidebar persistence, review autosave focus/PDF,
and COI stale preview rejection; all three passed before modification.

## Interfaces and Dependencies

Only HTMX changes version. Public URLs, submitted fields, authorization,
CSRF, draft versions and generation idempotency remain stable. Full-page versus
fragment negotiation and HX-Target parsing change to support HTMX 4 headers.
No new frontend framework, database schema, extraction logic or provider is added.

Initial record, 2026-09-12: approved plan captured before implementation.
