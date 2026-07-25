# Process Policies UX Overhaul

This ExecPlan is a living document. Maintain it according to `.agent/PLANS.md` while implementation is active.

## Purpose / Big Picture

Operators should be able to upload one or more policy PDFs, follow each extraction, and choose Save or Review without navigating technical extraction history. Existing-policy updates must remain explicit and safe. Review should place the source PDF beside editable extracted fields so discrepancies are easy to correct.

The finished flow is observable at `/policies/process`: Commercial Auto is preselected, selected files can be managed before submission, active jobs remain prominent, settled work is collapsed, and every ready document has independent Save and Review actions.

## Progress

- [x] (2026-07-20) Traced upload, durable job, review draft, duplicate comparison, direct save, and no-op behavior.
- [x] (2026-07-20) Preserved and verified the pre-existing per-document completion decision and server-enforced update confirmation.
- [x] (2026-07-20) Replaced the upload/history-heavy page with a focused uploader, manageable file selection, semantic active queue, and collapsed recent activity.
- [x] (2026-07-20) Reused one completion-decision fragment in the queue and individual job page.
- [x] (2026-07-20) Rebuilt review around the PDF-left/data-right workbench and removed trailing raw processing summaries.
- [x] (2026-07-20) Updated focused HTTP tests; the original 41-test Process Policies baseline and the broader 134-test focused architecture/security/persistence set pass.
- [x] (2026-07-20) Completed browser, accessibility, responsive, architecture/security, and full deterministic verification.
- [x] (2026-07-20) Recorded final outcomes and remaining limitations.

## Surprises & Discoveries

- The dirty branch already contained the application-layer update-confirmation guard and changed-only comparison behavior. This overhaul builds on that work instead of duplicating it.
- The main page mixed two histories: durable extraction jobs and lower-level ExtractionRun records. Jobs now drive the operator workflow; run records remain available in a secondary collapsed history.
- Queue decision rendering needs the owner-scoped review read model. A stale review artifact is isolated so it cannot make the entire queue unavailable.
- The global HTML framing policy also applied to authorized PDF responses, which prevented the review iframe fallback from loading. PDF responses now use a narrow same-origin `frame-ancestors 'self'` policy while HTML remains non-frameable and `object-src` remains disabled.

## Decision Log

- Decision: Keep decisions per document, including multi-file uploads. Rationale: duplicate, failure, and review states differ per PDF. Date: 2026-07-20.
- Decision: Keep actionable jobs expanded and settled jobs collapsed. Rationale: the operator’s next action remains visible without turning the page into a history dashboard. Date: 2026-07-20.
- Decision: Require the existing confirmation checkbox and backend guard for changed-policy updates. Rationale: opening a disclosure is not a durable or accessible acknowledgment. Date: 2026-07-20.
- Decision: Preserve collection editors but remove tables from upload status and run browsing. Rationale: vehicles, drivers, coverages, and interests are genuinely structured data; queue state is not. Date: 2026-07-20.

## Outcomes & Retrospective

The streamlined flow is implemented without route, database, extraction-contract, or persistence changes. The broader focused set passes with 134 tests, the Process Policies Playwright/accessibility workflow passes with 6 tests, and the deterministic suite passes with 928 tests and 8 documented skips. Manual browser capture at desktop and 768px confirmed no horizontal overflow, PDF-before-fields stacking, and persistent review actions. The in-app browser rejected the local HTTP origin, so the repository Playwright workflow and a local Playwright capture were used as the documented fallback. Live extraction accuracy was not run because extraction behavior did not change.

## Context and Orientation

The FastAPI adapter lives in `web/routes/process_policies.py`; presentation-only view models live in `web/presenters/process_policies.py`; Jinja fragments and page styling live under `web/templates/` and `web/static/css/`. `core/application/extraction_jobs.py` owns review loading, save authorization, idempotency, and update confirmation. The Streamlit implementation remains a parity reference and is not changed.

## Plan of Work

Group recent job details into actionable and settled presentation rows. Load review data only for successful unresolved jobs, then render the existing job decision model through one shared fragment. Recompose upload, queue, job, and review templates using existing tokens and progressive enhancement. Keep all mutations on their existing routes and forms.

## Concrete Steps

From the repository root, run focused tests while editing:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_process_policies.py tests/test_process_policies_review_form.py tests/test_policy_update_diff_display.py -v

Then run browser/accessibility coverage and the full deterministic suite documented in `docs/DEVELOPMENT.md`.

## Validation and Acceptance

Acceptance requires independent actions for each completed PDF, changed-only collapsed update comparisons, a required update checkbox, a working PDF-left/data-right review, usable native fallbacks, keyboard-visible controls, no critical accessibility violations, and no regression in authorization, CSRF, idempotency, duplicate, draft, or persistence tests.

## Idempotence and Recovery

All existing idempotency keys and Post/Redirect/Get behavior remain unchanged. Queue review-load failures are isolated per job. The UI changes are reversible without database work because no schema or extraction contract changes are introduced.

## Artifacts and Notes

The approved behavior contract is `docs/page-contracts/flows/03-extraction-upload-review-save.md`. Do not commit screenshots, uploaded PDFs, runtime databases, or generated policy artifacts.
