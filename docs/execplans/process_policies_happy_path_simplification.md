# Shorten the Process Policies happy path

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agent/PLANS.md`. Work only on the migration branch `feat/htmx-jinja-migration`. Do not push this change to `main`. Do not modify Streamlit views. Do not change extraction, duplicate, customer-match, or save persistence rules. This plan changes only where the operator is sent and how many choices they see.

## Purpose / Big Picture

After this change, an operator who drops a clean PDF can save it from the Process Policies workspace without opening an extraction-job page, choosing among three similarly named buttons, or confirming the same update twice. Review remains one click away and is still required when an existing policy would be updated. Watching a single in-flight job still works, but when that job succeeds the browser continues into review instead of stopping on a second decision screen. A novice can prove this by running the focused Process Policies HTTP tests and then walking upload, queue Save, and review Save in the browser.

## Progress

- [x] (2026-08-19 15:10Z) Authored this ExecPlan from the current templates, routes, presenters, page contracts, and `tests/test_web_process_policies.py` / `tests/e2e/test_process_policies.py` assertions.
- [x] (2026-08-19 16:20Z) Milestone 1: succeeded reviewable jobs 303 / HX-Redirect to review; save and skip advance to the next review URL.
- [x] (2026-08-19 16:20Z) Milestone 2: Ready list is Save plus Review; Create a COI moved to the saved banner; ready filenames use `open_href`.
- [x] (2026-08-19 16:20Z) Milestone 3: customer assignment is one collapsed disclosure with a single Save without customer control; review back link goes to the workspace.
- [x] (2026-08-19 16:40Z) Milestone 4: HTTP tests, one E2E upload URL wait, PC-03 / FC-03, and ROADMAP updated. `tests/test_web_process_policies.py` is 26 passed. Deterministic suite: 985 passed, 14 skipped, 2 failed (pre-existing, listed below).
- [x] (2026-08-19 16:45Z) Recorded Outcomes after focused verification.

## Surprises & Discoveries

- Observation: Upload already stays on `/policies/process`. The extra hop is not the upload redirect. It is the job page that still exists as a full decision surface, plus review-save sending the operator to the next job page instead of the next review.
  Evidence: `process_policies_upload` comments and 303 to `/policies/process?uploaded=`; `process_policies_job_save` redirects to `/policies/process/jobs/{next_job_uuid}` when another pending job exists.

- Observation: Queue Save is already hidden when an existing policy needs confirmation. The repeated confirmation checkbox lives on the job completion fragment and again on the review form.
  Evidence: `web/templates/fragments/process_policies_queue_decisions.html` wraps Save behind `can_save_extracted and not requires_update_confirmation`. Both `process_policies_completion.html` and `process_policies_review.html` render `confirm_existing_update`.

- Observation: "Save and create documents" does not create policy documents. It posts `create_documents=1` and redirects to `/coi/create?policy_id=...`.
  Evidence: `process_policies_job_save` in `web/routes/process_policies.py`.

- Observation: Current HTTP tests treat the job page as the place that proves extraction finished and that three actions exist.
  Evidence: `test_upload_and_job_status_with_inline_executor` asserted `Extraction complete`, `Save and create documents`, and `Review and save` on `GET /policies/process/jobs/{id}` before this change. Those assertions now expect a 303 to `/review` and Save/Review on the workspace.

- Observation: The E2E upload test still waited for `**/policies/process/**`, which does not match `/policies/process?uploaded=1`. That wait predates this slice but became an obvious timeout once re-run.
  Evidence: `test_upload_submits_without_auth_or_csrf_failure` timed out; after updating the wait to `**/policies/process?uploaded=1*` the test passed.

- Observation: Seeded review E2E still expects `.coi-pdf-toolbar` / PDF.js page labels while the review template embeds a same-origin iframe. That is outside this happy-path cut.
  Evidence: `test_seeded_review_page_shows_editors_and_actions` and `test_review_evidence_jump_and_restore_autosave` failed looking for PDF.js chrome; Save to the Database and the new back link were visible.

## Decision Log

- Decision: Keep `/policies/process/jobs/{job_uuid}` for queued, processing, failed, cancelled, and succeeded-without-review-artifact states. When the job has succeeded and a review payload exists, a full-page GET of the job URL must 303 to `/policies/process/jobs/{job_uuid}/review`. An HTMX GET of `/policies/process/jobs/{job_uuid}/status` in that same ready state must return `HX-Redirect` to the review URL instead of swapping the completion fragment.
  Rationale: The job page is useful while work is in flight or has failed. It is the wrong place to re-ask Save versus Review after success. Redirecting both the full page and the in-page poller removes the interstitial without deleting the route.
  Date/Author: 2026-08-19 / plan author

- Decision: After a successful review save or skip, if another job is waiting, redirect to that job's review URL. After a queue save, keep returning to `/policies/process` as today.
  Rationale: Streamlit's "Create and Next" stayed inside review. Landing on another job page recreates the interstitial. Queue save already keeps the operator in the workspace, which is the short path.
  Date/Author: 2026-08-19 / plan author

- Decision: On the Ready list, show at most two actions for a directly savable document: primary Save, secondary Review. Remove "Save and create documents" from the queue and from any remaining job-completion UI. After a successful save, the existing "Policy saved" banner must offer "Create a COI" when a policy id is present, next to the existing "Open saved policy" link.
  Rationale: The third button is a misnamed jump into Create COI. The save banner is the right time to offer that jump, after the policy exists.
  Date/Author: 2026-08-19 / plan author

- Decision: Ready-row filename links and the queue Open action for a succeeded reviewable job must go to the review URL, not the job URL. In-flight and failed rows keep linking to the job URL.
  Rationale: Clicking the document name is the natural "open this file" gesture. Sending it through the job page undoes the interstitial removal.
  Date/Author: 2026-08-19 / plan author

- Decision: Ask for `confirm_existing_update` only on the review form. Do not show that checkbox on the queue or on any remaining job-status markup. Server-side rejection of an unconfirmed existing-policy update stays exactly as it is.
  Rationale: The queue already withholds Save when confirmation is required, so the operator must open review. Asking again on a job page is the double prompt.
  Date/Author: 2026-08-19 / plan author

- Decision: On review, keep every customer-assignment field and action, but show them once inside a single collapsed disclosure titled "Customer assignment" when a customer decision is pending. Render "Save without customer" only once. Do not change the posted field names (`customer_match_action`, `confirm_customer_id`, `new_customer_first_name`, `new_customer_last_name`, `deny_customer_match`).
  Rationale: The complaint is visual stacking and duplicate buttons, not missing insurance rules. Collapsing preserves the workflow while clearing the path to the field editors and Save.
  Date/Author: 2026-08-19 / plan author

- Decision: Change the workspace stepper copy from Upload / Extract / Decide to Upload / Extract / Save. Keep Review as the optional path, not a numbered required step. Do not add a fourth step.
  Rationale: The current third step names the extra decision the plan is removing.
  Date/Author: 2026-08-19 / plan author

- Decision: Do not touch Streamlit, extraction pipeline code, coverage ontology, `confirm_existing_update` server rules, customer-match backend outcomes, or durable job creation. Presentation, redirects, labels, and tests are in scope. `create_documents` may remain accepted by the save route so old clients do not 422, but no template may still post it.
  Rationale: This is a happy-path UX cut, not a domain rewrite. Keeping the unused form flag is cheaper and safer than deleting a working redirect in the same slice.
  Date/Author: 2026-08-19 / plan author

## Outcomes & Retrospective

The happy path is shorter. A clean extraction now shows Save and Review on the workspace. Opening a succeeded job URL lands on review. Review-save of a remaining batch item opens the next review. Existing-policy confirmation and customer-assignment POSTs are unchanged. Create COI is a post-save banner link.

`tests/test_web_process_policies.py` passed 26 tests, including the new `test_review_save_advances_to_next_review`. The upload E2E that checks CSRF/auth after submit passed after its URL wait was corrected. The deterministic suite ignoring accuracy and e2e was 985 passed, 14 skipped, and 2 failed that this slice did not introduce: `test_runtime_settings_parse_env_values` (Windows path separators) and `test_every_active_execplan_is_indexed` (unindexed `railway_postgres_data_import_2026-07.md` and `reduce_extraction_runtime_memory_2026-07.md`). Accuracy tests were not run. Two review E2E cases still fail on missing PDF.js toolbar chrome and one upload-page E2E fails on a pre-existing CSP inline-script console error.

Compared with the Purpose section, the operator no longer has to stop on a three-button job page. Remaining friction is the review workbench itself and the pre-existing PDF preview/E2E gaps.

## Context and Orientation

Process Policies is the operator workflow that turns uploaded insurance PDFs into saved policy records. Production Streamlit still lives on `main` in `views/process_policies.py` and stays out of this work. The FastAPI/HTMX surface lives on `feat/htmx-jinja-migration`.

An extraction job is a durable background unit of work created when a PDF is uploaded. Each job has a UUID in the URL. While it runs, the workspace polls `/policies/process/queue/status`. A single-job page also polls `/policies/process/jobs/{job_uuid}/status`. When extraction succeeds, the backend can build a review payload: the extracted fields plus duplicate, customer, and relationship decisions. Saving that review is a POST to `/policies/process/jobs/{job_uuid}/save` and is authorized with `Capability.POLICY_WRITE`, CSRF, and an idempotency key (a one-time token that makes a repeated POST safe).

The current operator path uses these files.

`web/routes/process_policies.py` owns the routes. Upload stays on the workspace. `process_policies_job_page` and `_job_status_response` always render the job page, including a completion panel after success. `process_policies_job_save` may 303 to the next job page. `_process_saved_redirect` returns `/policies/process?saved=1` and optionally `policy_id`.

`web/presenters/process_policies.py` and `web/presenters/process_policies_decision.py` format queue rows and the shared decision object (`review_href`, `can_save_extracted`, `requires_update_confirmation`, `save_action`). Queue rows always expose `job_href` as `/policies/process/jobs/{id}`.

The templates the operator actually sees are `web/templates/pages/process_policies.html` (stepper, saved banner, upload plus queue), `web/templates/fragments/process_policies_upload.html`, `web/templates/fragments/process_policies_queue.html`, `web/templates/fragments/process_policies_queue_inflight.html`, `web/templates/fragments/process_policies_queue_decisions.html` (Save, Save and create documents, Review), `web/templates/pages/process_policies_job.html`, `web/templates/fragments/process_policies_job_status.html`, `web/templates/fragments/process_policies_completion.html`, `web/templates/pages/process_policies_review.html`, and `web/templates/fragments/process_policies_review.html` (PDF plus form plus customer/duplicate chrome).

Page contracts `docs/page-contracts/pages/03-process-policies.md` and `docs/page-contracts/flows/03-extraction-upload-review-save.md` currently describe a required Save-or-Review stop after extraction and a job page as part of the flow. Those sentences must be revised when behavior changes. Architecture rules still apply: routes and templates format DTOs and issue redirects; they must not grow insurance logic.

The tests that will fail if redirects and labels change without being updated are mainly `tests/test_web_process_policies.py` (`test_upload_and_job_status_with_inline_executor`, `test_review_match_panel_and_create_new_blocked`, and any save test that expects a next-job URL without `/review`) and `tests/e2e/test_process_policies.py` if button names on the review page change. Do not weaken authorization, CSRF, or `confirm_existing_update` assertions.

## Plan of Work

Do the work as four small, independently testable milestones. After each milestone, keep this file's Progress section current. Prefer editing existing templates and the two redirect helpers over adding new routes or presenters.

### Milestone 1 — Remove the success interstitial

Change `_job_status_response` in `web/routes/process_policies.py`. After `present_process_policies_job(...)` is built, if the job can be reviewed (the presented view has a review href and the job is not in a failure or in-flight state), do not render the job page. For a normal browser GET, return `RedirectResponse` to that review href with status 303. For an HTMX request, return an empty `HTMLResponse` (or the smallest valid fragment the poller can accept) with status 200 and header `HX-Redirect` set to the same review href. Leave failed, cancelled, queued, processing, and missing-artifact success states on the job template so retry and discard keep working.

Change `process_policies_job_save` and `process_policies_job_skip` so a next pending job redirects to `/policies/process/jobs/{next_job_uuid}/review`, not `/policies/process/jobs/{next_job_uuid}`. Keep `_process_saved_redirect` for the last item and for queue saves (`return_to=queue` or HTMX queue posts).

Add or adjust one HTTP test in `tests/test_web_process_policies.py` that GETs a succeeded job URL with `follow_redirects=False` and expects 303 to `.../review`. Keep a test that GETs a failed job URL and still sees Retry or Discard on the job page.

When this milestone is done, opening a finished job no longer shows "Extraction complete" with Save and Review. The operator is already on the review workbench. A failed job is unchanged.

### Milestone 2 — Make the workspace the short path

In `web/templates/fragments/process_policies_queue_decisions.html`, delete the second form that posts `create_documents`. Keep the Save form for `can_save_extracted and not requires_update_confirmation`. Keep one Review link. When confirmation is required, the only action remains Review (you may keep the label `Review & save` in that case only). Point the filename anchor at `row.decision.review_href` when that value exists, otherwise `row.job_href`.

In `web/templates/fragments/process_policies_queue_inflight.html`, leave in-flight and failed actions as they are. Do not send processing rows to review.

In `web/templates/pages/process_policies.html`, change the stepper so step 3 is Save with helper text such as "Or review first". Change the page lede to say that files extract in the background and can be saved from this page when they are ready. On the `saved=1` banner, if `policy_id` is present, add a link to `/coi/create?policy_id={id}` labeled `Create a COI` beside `Open saved policy`.

If `process_policies_completion.html` is still included for any non-redirected state, remove `create_documents` and the confirmation checkbox from it so a missed redirect cannot resurrect the old three-button panel. Prefer that this fragment is no longer used for succeeded reviewable jobs after Milestone 1.

Presenter changes should stay small. If a template needs a single href for "open this ready document", add that as a formatted field on the queue row in `web/presenters/process_policies.py` rather than putting conditionals in three templates. Do not move save authorization or duplicate detection into the presenter.

When this milestone is done, a clean extraction shows Save and Review on the workspace. A matching existing policy shows Review only. No queue button says "documents".

### Milestone 3 — Calm the review decision stack

In `web/templates/fragments/process_policies_review.html`, keep the existing-policy summary, the differences disclosure, and the Update existing / Create as new radios visible when they apply. Those are the save decision, not chrome.

Move the customer-match block into one `details` element that starts collapsed, with summary text `Customer assignment` plus the current status label. Inside it, keep the reason text, the add-to-existing-customer button when `needs_confirm`, the first/last name fields, `Create new customer and save`, and a single `Save without customer` button. Delete the duplicate `Save without customer` control. Do not rename inputs. Do not change `formaction` targets.

Leave related-policy suggestions in their existing collapsed disclosure. Leave the review action bar as `Save to the Database` plus Discard. Keep the update-confirmation checkbox on this form only.

Optionally change the review back link from `Back to extraction` to `Back to Process Policies` and point it at `/policies/process` when the job would immediately redirect back to review. If you keep `review.job_href` as the back link, the operator would bounce. So either point the back link at the workspace or at the queue fragment route. Prefer `/policies/process`.

When this milestone is done, a new-policy review shows PDF, fields, and Save without a wall of customer buttons. Opening Customer assignment still performs the same POSTs as today.

### Milestone 4 — Tests and contracts

Update `tests/test_web_process_policies.py` to match the new redirects and labels. Specifically: `test_upload_and_job_status_with_inline_executor` must discover the job from the queue, then either follow the 303 to review or assert the 303 Location. It must not require `Save and create documents` on the job page. It should still POST `/save` for a clean document and land on `saved=1`. `test_review_match_panel_and_create_new_blocked` should assert existing-policy copy, radios, confirmation checkbox, and customer controls on the review HTML, not on the job page. Add coverage that a queue page for a clean job contains Save and Review and does not contain `Save and create documents`. Add coverage that review-save with a second pending job 303s to that job's `/review`. Keep the unconfirmed update 422 and the create-new-same-number 422.

Update E2E only if visible names used by `tests/e2e/test_process_policies.py` change. `Save to the Database` should stay. If you add a workspace assertion, keep it bounded: dropzone, Start Extraction, and after a seeded ready job, a Save button and a Review link.

Revise `docs/page-contracts/pages/03-process-policies.md` and `docs/page-contracts/flows/03-extraction-upload-review-save.md` so the primary flow is upload, extract on the workspace, save from the Ready list, or open review when the operator wants to edit or when an existing policy must be confirmed. State that a succeeded job URL continues into review. Remove language that successful extraction must stop on a three-way decision page. Add a short UX note dated with the implementation day.

Register nothing else in architecture docs unless a route is added. This plan should not add routes. Update `docs/execplans/README.md` if this file is not already listed. Add one sentence to `docs/ROADMAP.md` near-term outcomes that Process Policies happy-path friction is being cut on the migration branch without changing save rules.

## Concrete Steps

Run all commands from the repository root `C:\Users\Lutfy\Projects\coi-app-tni` using the project virtualenv.

Confirm the branch before editing.

    git branch --show-current

Expect `feat/htmx-jinja-migration`. If you are on `main`, stop and switch.

After Milestone 1, run the job-status and save HTTP tests.

    .\.venv\Scripts\python.exe -m pytest tests/test_web_process_policies.py::test_upload_and_job_status_with_inline_executor tests/test_web_process_policies.py::test_save_and_skip_review_actions tests/test_web_process_policies.py::test_review_match_panel_and_create_new_blocked -v

Expect failures until the assertions are updated in Milestone 4. During Milestone 1, a temporary failure of the form `assert "Extraction complete" in status.text` is the signal that the redirect is working. Do not leave the suite red; update those assertions in the same change set as the redirect, even if you implement tests at the end of Milestone 1 instead of waiting for Milestone 4.

After Milestones 2 and 3, re-run the same file.

    .\.venv\Scripts\python.exe -m pytest tests/test_web_process_policies.py -v

Expect the previous green count to remain, with new assertions for queue labels and next-review redirects. Do not skip failing tests.

After templates and tests are green, run the browser subset if Playwright Chromium is available as already installed in this environment.

    .\.venv\Scripts\python.exe -m pytest tests/e2e/test_process_policies.py -m e2e -v --browser chromium --browser-channel msedge

On a machine without Edge, set `PLAYWRIGHT_BROWSER_CHANNEL=none` and use bundled Chromium as documented in `docs/DEVELOPMENT.md`.

Then run the deterministic suite required by `AGENTS.md`.

    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

Do not run `tests/test_accuracy.py` unless extraction behavior changed. It must not change in this plan.

For a manual check, start the web app the same way operators do.

    .\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080

Sign in as an operator, open `http://127.0.0.1:8080/policies/process`, upload one PDF, wait until the Ready list appears, click Save, and confirm the next page is the workspace with `Policy saved` and links to the policy and Create a COI. Upload another PDF, click the filename, and confirm the browser is on `/review` rather than a job completion panel. In a two-file batch, review-save the first file and confirm the next URL ends with `/review`.

## Validation and Acceptance

The change is done only when all of the following are true.

A succeeded job with a review payload, requested as a full page with redirects disabled, returns HTTP 303 to `/policies/process/jobs/{uuid}/review`.

A failed job full page still returns HTTP 200 and offers Retry or Discard.

The workspace Ready row for a new, savable policy contains a Save button and a Review link and does not contain the string `Save and create documents`.

The workspace Ready row for an existing-policy match does not offer Save and does offer Review.

`POST /policies/process/jobs/{uuid}/save` without `confirm_existing_update` on a changed existing policy still returns 400 or 422.

`POST` of `duplicate_action=create_new` with the same policy number still returns 400 or 422.

A review save when another job is waiting returns 303 to that job's review URL.

The saved workspace banner for a numeric `policy_id` contains `/coi/create?policy_id=` and the words `Create a COI`.

Review HTML still contains the customer assignment inputs named above, with `Save without customer` appearing once.

`pytest tests/test_web_process_policies.py -v` passes. `pytest tests/e2e/test_process_policies.py -m e2e` passes when the local Playwright browser is available. The deterministic suite ignoring accuracy passes. Any skipped E2E run is reported as skipped, not as passed.

## Idempotence and Recovery

Every edit is to presentation, redirects, tests, and documentation. Re-running the plan overwrites the same templates and assertions. There is no migration and no data rewrite. If a redirect is wrong, revert the route helper and the tests that encoded it. If a template delete was too aggressive, restore `process_policies_completion.html` from git and keep it only for non-reviewable success. Do not delete job, retry, cancel, or discard routes to "simplify."

If HTTP tests cannot find a job UUID on the queue page, the queue still emits `/policies/process/jobs/{uuid}` for in-flight rows. After Milestone 2, ready rows may only emit `/review`. Tests that scrape a job id must accept either `/policies/process/jobs/{uuid}` or `/policies/process/jobs/{uuid}/review` and then derive the job id from that path.

## Artifacts and Notes

Expected redirect after a ready job GET, once Milestone 1 is in place:

    GET /policies/process/jobs/11111111-1111-1111-1111-111111111111
    -> 303 Location: /policies/process/jobs/11111111-1111-1111-1111-111111111111/review

Expected queue actions for a clean ready document:

    button Save
    a Review

Expected queue action for a matching existing policy:

    a Review & save

Expected last-item save:

    POST /policies/process/jobs/{uuid}/save
    -> 303 Location: /policies/process?saved=1&policy_id=123

Expected mid-batch review save:

    POST /policies/process/jobs/{uuid}/save
    -> 303 Location: /policies/process/jobs/{next}/review

## Interfaces and Dependencies

No new Python types are required. Reuse `ProcessPoliciesDecisionView` in `web/presenters/process_policies_decision.py` and `ProcessPoliciesQueueRowView` in `web/presenters/process_policies.py`. If you add one field, add `open_href: str` on the queue row, set to `review_href` when present else `job_href`, and use that in the Ready list filename link.

Keep using `RedirectResponse` from Starlette and the existing `HX-Redirect` pattern already used elsewhere in the web app. Search `web/routes` for `HX-Redirect` and copy that header style rather than inventing a new polling protocol.

Do not import Streamlit. Do not call `log_event()` from routes. Do not construct extraction services inside templates. Do not add first-party JavaScript for this flow; the existing HTMX pollers and the `HX-Redirect` header are enough.

Jinja remains responsible only for rendering presenter fields. Authorization stays in `require_http_capability(Capability.POLICY_WRITE)`. CSRF stays on every POST. Idempotency keys stay required on save and retry.

## Revision note

2026-08-19: Created this plan after an operator review found the HTMX Process Policies path longer than Streamlit's upload-and-save loop. The plan locks redirects, queue actions, review chrome, and test updates so a later implementer does not reopen product questions.

2026-08-19: Implemented the four milestones on `feat/htmx-jinja-migration`. No Streamlit or save-rule changes. Living sections updated with verification evidence.
