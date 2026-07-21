# Harden HTMX extraction branch for PR after Thermos review

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document is maintained in accordance with `.agent/PLANS.md`.

## Purpose / Big Picture

After this change, an operator on the FastAPI Create COI page never mistakes a failed Gmail draft for a successful certificate generation. Rejected Process Policies uploads no longer leave a full-page loading overlay stuck on screen. Auto-download after generate fires once per redirect, not on every refresh. The Process Policies queue keeps Save/Review actions outside the polled in-flight fragment so HTMX swaps cannot reset decision forms. Generation result copy and download/draft affordances live in the Create COI presenter, not the route. New page CSS uses even borders and backgrounds only—no left-accent stripes—and Process Policies / Create COI styles live in dedicated stylesheets.

## Progress

- [x] (2026-07-21) Authored this ExecPlan and indexed it in `docs/execplans/README.md`.
- [x] (2026-07-21) Milestone 1: Create COI `draft_error` / `generation_error`, notice styling, one-shot auto-download + tests.
- [x] (2026-07-21) Milestone 2: Hide extraction overlay on failed upload submit.
- [x] (2026-07-21) Milestone 3: `ProcessPoliciesDecisionView`, queue poll split, job-status soft-fail hydrate; presenter ~895 lines.
- [x] (2026-07-21) Milestone 4: `present_create_coi_generation_result` in `web/presenters/coi.py`; route loads domain state only.
- [x] (2026-07-21) Milestone 5: Removed left-accent CSS; split `process-policies.css` and `create-coi.css`.
- [x] (2026-07-21) Milestone 6: `data-coi-reset-root` PE; focused web tests + full deterministic suite (`902 passed, 8 skipped`).

## Surprises & Discoveries

- Observation: Cancel HTMX targets the full `#process-policies-queue`, so the status GET must return a poll-only fragment while cancel continues to return the full queue template.
  Evidence: `_queue_status_response(..., poll_partial=True)` vs cancel calling the default full fragment.

- Observation: System Python lacks celery/playwright; the closure gate uses `.venv` and `--ignore=tests/e2e`.
  Evidence: `.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e` → `902 passed, 8 skipped`.

## Decision Log

- Decision: Pass Gmail draft failures via a `draft_error` query param into `generation_error` on the create page; keep `generation_success` for true successes only.
  Rationale: Create redirects previously discarded `gmail_error`, producing a false success banner.
  Date/Author: 2026-07-21 / Engineering

- Decision: Split the queue into an HTMX-polled in-flight region and a static decisions region, with OOB swap of decisions on poll.
  Rationale: Nested full job views plus outerHTML poll while Save forms exist remounts decision UI.
  Date/Author: 2026-07-21 / Engineering

- Decision: Move generation presentation into `present_create_coi_generation_result`; keep a thin route loader that still fetches job/gmail state.
  Rationale: Routes must stay HTTP glue; presentation composition belongs in presenters.
  Date/Author: 2026-07-21 / Engineering

- Decision: Extract `web/presenters/process_policies_decision.py` rather than grow the main presenter further.
  Rationale: Brings `process_policies.py` under 1000 lines while keeping a clear decision DTO boundary.
  Date/Author: 2026-07-21 / Engineering

## Outcomes & Retrospective

Thermos PR-hardening on `htmx-extraction-improvement` is complete for the scoped findings. Create COI draft failures with `return_to=create` render `notice-error` / `role="alert"` instead of “Certificate generated.” Upload overlay hides on rejected submit. Auto-download strips `download=1` after one click. Queue Save/Review live in a non-polled decisions region; in-flight rows poll via `process_policies_queue_poll.html` with OOB decision refresh. Generation result formatting lives in the presenter. Left-accent table/match stripes are gone; Process Policies and Create COI CSS are split. Deterministic suite: `902 passed, 8 skipped` (e2e ignored; accuracy ignored). Ready to PR into `feat/htmx-jinja-migration`.

## Context and Orientation

Branch `htmx-extraction-improvement` will PR into `feat/htmx-jinja-migration`. A Thermos dual review found medium Create-COI Gmail/download UX bugs, a stuck extraction overlay, a Process Policies presenter over 1000 lines with nested job views in the polled queue, generation presentation living in `web/routes/coi.py`, and banned left-accent CSS in `web/static/css/pages.css`.

Key modules: `web/routes/coi.py` and `web/presenters/coi.py` for Create COI; `web/routes/process_policies.py` and `web/presenters/process_policies.py` / `process_policies_decision.py` for extraction queue/job; `web/static/js/app.js` for progressive enhancement; page CSS under `web/static/css/`.

## Plan of Work

Completed M1–M6 as recorded in Progress.

## Concrete Steps

Working directory: repository root `coi-app-tni`.

    .\.venv\Scripts\python.exe -m pytest tests/test_web_coi.py tests/test_web_coi_gmail.py tests/test_web_process_policies.py tests/test_web_shell.py -q
    .\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e

## Validation and Acceptance

Create COI: failed Gmail draft with `return_to=create` shows `notice-error` / `role="alert"` and does not say “Certificate generated.” Auto-download markup appears only when `download=1`; JS strips that query after click. Process Policies: rejected upload hides overlay; queue Save/Review works; in-flight region alone polls. Presenter `process_policies.py` stays under 1000 lines. No new left-accent borders in page CSS. Deterministic suite passes excluding accuracy and e2e.

## Idempotence and Recovery

All steps are additive file edits and tests; re-running pytest is safe.

## Artifacts and Notes

Thermos findings synthesized 2026-07-20 against `feat/htmx-jinja-migration...htmx-extraction-improvement`.

## Interfaces and Dependencies

`web/presenters/coi.py`: `generation_error` on `CreateCoiView`, `draft_error` on redirect/query, `present_create_coi_generation_result(...)`.

`web/presenters/process_policies_decision.py`: `ProcessPoliciesDecisionView` and `present_process_policies_decision`. Queue rows use that type only.
