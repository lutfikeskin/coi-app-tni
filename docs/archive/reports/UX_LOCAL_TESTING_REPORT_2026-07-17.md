# Local UX Testing Report

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

**Date:** 2026-07-17  
**Environment:** Local FastAPI/Jinja/HTMX application  
**Purpose:** Document observed behavior, UX issues, and suggested follow-up work. This report does not authorize or include implementation changes.

## Executive summary

The core navigation and read-only policy workflow are generally healthy: local login succeeds, the dashboard loads, policy search and detail views work, and coverage presentation is clear. The highest-risk area is **Process Policies**, where failed jobs, retry behavior, and memorandum extraction do not provide a reliable recovery path. **Create COI** is directionally improved but still has layout defects and scalability concerns in bulk selection.

No application code, configuration, schema, or runtime behavior was changed as part of this report.

> **Implementation disposition (2026-07-17):** Remediation is tracked in [`docs/execplans/ux_local_testing_remediation_2026-07-17.md`](execplans/ux_local_testing_remediation_2026-07-17.md). UX-002 through UX-010 have implementation dispositions and focused automated coverage. UX-001's confirmed cause was a runtime configuration-composition gap, not a pipeline defect: the FastAPI runtime was constructed without the web-resolved Gemini key, so inline extraction jobs failed before any provider call. The key is now bridged from `WebSettings` into the shared runtime, a missing key fails jobs terminally with the safe `extraction_api_key_missing` code, and a live inline re-run of the memorandum workflow reached review successfully. The project venv completed 26 Playwright E2E checks, including the new Create COI viewport/zoom and holder-keyboard regressions.

## Evidence and limits

This report is based on:

1. Tester-supplied observations from a local walkthrough.
2. One tester-supplied screenshot of the Create COI page at 768 × 759 pixels.

The screenshot was visually inspected but was not copied into the repository because it contains policy/customer identifiers. Those identifiers and the local test credential are intentionally omitted from this report.

Except for the Create COI clipping issue visible in the screenshot, findings are **tester-reported** and have not yet been independently reproduced in a browser session. Console errors, network responses, keyboard behavior, screen-reader output, responsive breakpoints, and backend records were not inspected. This is therefore a UX findings backlog, not a claim of full functional or accessibility validation.

## Tested journey health

| Step | User journey | Health | Result |
|---:|---|---|---|
| 1 | Sign in with local authentication | Healthy | Login succeeds and the dashboard loads. |
| 2 | Browse policies and open a policy | Healthy with one issue | Policy list, recent extracted policies, and policy details load; Bitrix Premium Import history is overly verbose. |
| 3 | Review policy coverages | Healthy | Layout and content were reported as clear. |
| 4 | Review Additional Interests | Unnecessary in current workflow | No functional defect reported, but the section adds unused interface surface. |
| 5 | Review recent extraction uploads | Needs attention | Failed jobs appear as Retry or Review, but their status experience is unclear. |
| 6 | Retry a failed extraction | Broken | Retry opens a blank page with no recovery feedback. |
| 7 | Start a new extraction | Needs attention | The optional Policy Hint field does not communicate its purpose. |
| 8 | Extract a memorandum | Broken | A document expected to be supported returns an extraction failure. |
| 9 | Create a COI | Mostly working with visible defects | Overall organization is improved, but selected-policy content is clipped and some controls do not scale well. |
| 10 | Use COI bulk selection | Needs attention | Rendering the complete holder/additional-insured list becomes unwieldy as data grows. |
| 11 | Review operations description | Healthy | Works as expected. |
| 12 | Review drivers | Unknown | Drivers are not displayed; extraction versus presentation cause is not established. |

## Findings backlog

### UX-001 — Memorandum extraction fails

- **Priority:** Critical
- **Area:** Process Policies / document extraction
- **Evidence status:** Tester-reported; reproduction required
- **Observed:** Uploading the tested memorandum ends with “This document couldn't be extracted.”
- **Expected:** A supported memorandum should extract successfully and proceed to review. If the document is genuinely unsupported or invalid, the application should explain the reason and offer a useful next action.
- **User impact:** The primary ingestion workflow is blocked, and the user cannot distinguish a document problem from a service or extraction failure.
- **Investigation task:** Reproduce with the same local source document, then inspect the extraction job result, safe user-facing error mapping, worker/provider response, and document classification.
- **Acceptance criteria:** The memorandum either reaches review with extracted data or displays a specific, actionable failure state without exposing sensitive provider details.

### UX-002 — Retry opens a blank page

- **Priority:** Critical
- **Area:** Process Policies / failed extraction recovery
- **Evidence status:** Tester-reported; reproduction required
- **Observed:** Selecting **Retry** from a failed upload opens a blank page. No progress, success, or error state is shown.
- **Expected:** Retry should idempotently restart the extraction and show its resulting status, or explain why retry is unavailable.
- **User impact:** The recovery path appears broken and leaves the user uncertain whether any action occurred.
- **Investigation task:** Reproduce from each retryable failure state and capture the resulting HTTP response, redirect/HTMX target behavior, job record changes, and visible status transition.
- **Acceptance criteria:** Every Retry action produces one clear outcome: queued/in progress, completed and ready for review, or a recoverable error with guidance. No path renders an empty document or empty fragment.

### UX-003 — Failed-job status page does not support diagnosis or recovery

- **Priority:** Critical
- **Area:** Process Policies / Job Status
- **Evidence status:** Tester-reported; detailed state inventory required
- **Observed:** Opening a failed extraction leads to a Job Status page that is difficult to understand and does not communicate useful information.
- **Expected:** The page should state what failed in plain language, when it failed, whether retry is available, and what the user can do next.
- **User impact:** Users cannot make a confident recovery decision and may repeatedly retry or abandon valid documents.
- **Recommendation:** Establish a consistent failed-job hierarchy: status and document context, safe failure summary, timestamp/attempt information, primary recovery action, and a route back to Recent Uploads.
- **Acceptance criteria:** A user can identify the job state and the recommended next action without reading internal logs or error codes.

### UX-004 — Policy Hint is unclear

- **Priority:** High
- **Area:** Process Policies / new extraction form
- **Evidence status:** Tester-reported
- **Observed:** The optional **Policy Hint** field does not explain what value to enter or how it changes extraction.
- **Expected:** Use an understandable policy-type choice, such as Commercial (default), Personal Auto, and other supported types, or provide concise guidance and constrained values if free text is required.
- **User impact:** Users may leave the field empty, enter inconsistent text, or unintentionally influence extraction incorrectly.
- **Recommendation:** Confirm the current extraction contract before choosing the control. The interface should expose only supported routing choices and should not imply that users can supply arbitrary policy semantics.
- **Acceptance criteria:** The field label, options, default, and helper text make the effect of the choice clear to a first-time operator.

### UX-005 — Bitrix Premium Import history is too verbose for no-change syncs

- **Priority:** High
- **Area:** Browse Policies / Policy History
- **Evidence status:** Tester-reported
- **Observed:** Each scheduled Bitrix Premium Import creates a large change log even when the sync only refreshes premium data and no material policy fields change.
- **Expected:** A no-change or premium-only sync should use a compact event such as “Bitrix Premium synchronized,” with timestamp and success/failure status. Detailed field history remains appropriate when future imports materially change policy or coverage data.
- **User impact:** Repetitive system events obscure meaningful human or policy changes and make history harder to scan.
- **Acceptance criteria:** Premium-only/no-change sync entries are compact; material imported changes remain inspectable; success and failure are distinguishable.

### UX-006 — Selected-policy content is clipped in Create COI

- **Priority:** High
- **Area:** Create COI / selected policy summary
- **Evidence status:** Confirmed in tester-supplied screenshot
- **Observed:** The blue left accent overlaps the “Selected policy” heading and clips the first characters of the policy number. The section content begins too close to the card boundary, weakening alignment with the surrounding form.
- **Expected:** The accent, heading, policy details, status badge, and Clear action should remain visually separated and fully readable at the supplied viewport width.
- **User impact:** Critical policy-identification text is partially obscured, increasing the chance of selecting the wrong policy and reducing trust in the form.
- **Accessibility risk:** Clipped text is a perceivability problem. Zoom and responsive reflow behavior still require direct testing.
- **Acceptance criteria:** No text intersects the accent or container edge at supported desktop/tablet widths and browser zoom levels; all policy-identification text remains readable.

### UX-007 — COI spacing and text sizing are inconsistent

- **Priority:** High
- **Area:** Create COI / form layout
- **Evidence status:** Partially supported by screenshot; broader overlap report requires reproduction
- **Observed:** The tester reports oversized text, overlapping boxes, and insufficient spacing. In the supplied screenshot, section headings and content have inconsistent left padding, and the selected-policy block visibly collides with its accent.
- **Expected:** Cards and sections should maintain consistent padding, line height, and vertical separation without clipping or overlap across supported widths.
- **User impact:** Dense or colliding elements reduce scanability and can hide important values or actions.
- **Acceptance criteria:** The complete Create COI flow passes visual checks at supported breakpoints and common zoom levels with no clipping, collisions, or horizontal overflow.

### UX-008 — Bulk holder selection does not scale

- **Priority:** Medium
- **Area:** Create COI / Bulk mode
- **Evidence status:** Tester-reported
- **Observed:** Selecting **Bulk** renders the complete Additional Insured / Certificate Holder list, which can become very large.
- **Expected:** Provide searchable, incremental selection with a small initial result set and filtering as the user types.
- **User impact:** Large lists increase scan time, page length, rendering cost, and selection errors.
- **Recommendation:** Define result limits, search behavior, selected-item persistence, empty/no-match states, and keyboard interaction before implementation.
- **Accessibility risk:** A custom autocomplete requires explicit keyboard navigation, focus management, labels, selected-state announcements, and no-results feedback.
- **Acceptance criteria:** Users can find and select holders without loading or visually scanning the entire library; the interaction is keyboard-operable and communicates results and selections clearly.

### UX-009 — Drivers are not displayed

- **Priority:** Medium
- **Area:** Create COI / policy data presentation
- **Evidence status:** Tester-reported; root cause unknown
- **Observed:** No drivers appear in the COI workflow.
- **Expected:** If drivers were extracted and are relevant to the selected policy/COI type, display them in the appropriate section. If none exist, communicate an explicit empty state where needed.
- **User impact:** Users cannot tell whether driver data is absent from the document, lost during extraction/persistence, or hidden by the interface.
- **Investigation task:** Trace one known document through extracted data, canonical persistence/DTO output, and presentation. Do not infer or fabricate missing drivers.
- **Acceptance criteria:** The UI accurately represents the authoritative extracted/persisted driver data and distinguishes “no drivers found” from a display failure.

### UX-010 — Additional Interests is not needed in the current workflow

- **Priority:** Medium
- **Area:** Policy details
- **Evidence status:** Tester observation / product decision needed
- **Observed:** The section is currently unused and adds interface surface without helping the tested workflow.
- **Expected:** Hide or defer the section until it supports an approved user task, while preserving underlying data contracts if they are used elsewhere.
- **User impact:** Unused sections add cognitive load and make relevant policy information harder to scan.
- **Acceptance criteria:** Product owners confirm whether the section has a current user purpose; if not, it is removed from the active presentation without deleting authoritative data.

## Confirmed strengths

- Local authentication succeeds and routes to the dashboard.
- Dashboard and policy browsing load correctly.
- Recent extracted policies are visible and policy details open successfully.
- Coverage presentation is clear and requires no action from this testing pass.
- Create COI has improved organization, especially **Coverages to Include**.
- Operations Description works as expected.
- In the supplied Create COI screenshot, the policy search, Single/Bulk mode choice, holder search, expandable new-holder control, and COI type options are discoverable.

## Recommended sequencing

1. Reproduce and diagnose UX-001 through UX-003 together as the failed-extraction and recovery path.
2. Clarify the extraction routing contract before resolving UX-004.
3. Address the visible Create COI layout defects in UX-006 and UX-007, then verify responsive reflow and zoom.
4. Simplify premium-only history presentation in UX-005 without suppressing material changes.
5. Investigate driver provenance in UX-009 before making presentation changes.
6. Define scalable and accessible bulk-selection behavior for UX-008.
7. Make the product decision for UX-010.

## Verification checklist for a later implementation pass

- Run the failed extraction, Job Status, and Retry journeys in a real browser with screenshots and HTTP/console evidence.
- Re-test the memorandum using the same source file and record the extraction job outcome without placing customer documents or provider payloads in the repository.
- Exercise Create COI at supported breakpoints and at 100%, 200%, and 400% browser zoom where practical.
- Verify keyboard order, visible focus, autocomplete semantics, status announcements, error recovery, and no-results states.
- Confirm that policy history remains auditable after compacting premium-only sync events.
- Run the focused and deterministic automated suites required by `docs/TESTING.md` and `docs/CHANGE_IMPACT.md` only after implementation is authorized.
