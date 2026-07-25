# Process Policies contract

| Field | Value |
|---|---|
| Contract ID | `PC-03` |
| Surface type | Page with long-running workflow |
| Route or entry point | Conceptual `/policies/process` |
| Roles | Operator, admin; configured extraction API required for upload |
| Migration wave | 3 |
| Status | Approved |
| Backend sources | `views/process_policies*.py`, `views/process_policy_limit_fields.py`, `core/application/policy_review.py`, `core/application/extraction_runs.py`, `web/routes/process_policies.py` |

> **Progress note (2026-07-15):** Wave 3 Increments 1–7 landed ExtractionRun history, secure one-PDF upload / durable `extraction.process_pdf` jobs, review with scalar/collection editors, Confirm & Save / Discard, and owner-scoped durable review drafts (refresh survival). Relationships/endorsement and multi-file batch are not migrated; status remains Approved (not Implemented).
>
> **UX remediation note (2026-07-17):** Failed-job status now prioritizes safe failure guidance, derives retry availability from the source artifact, and offers replay-safe retry actions for native and HTMX requests. The upload form exposes only canonical policy-type routing choices with Commercial Auto as the Streamlit-parity default. Live tester-document memorandum reproduction remains blocked; deterministic memorandum routing tests remain green.
>
> **UX overhaul note (2026-07-20):** Process Policies presentation now uses a focused upload surface, actionable-vs-settled queue rails, a shared completion fragment, and a PDF-left / form-right review workbench with same-origin PDF iframe embedding. See FC-03 and `docs/execplans/process_policies_ux_overhaul.md`.

## Goal and boundaries

Create or update policies from uploaded insurance documents or manual entry while requiring human review where needed. Entry comes from navigation; exits are saved policy, skipped item, remaining review queue, or cancellation. Extraction classification, canonicalization, duplicate logic, and persistence remain backend-owned.

## Parity baseline

- Two entry modes: Upload & Extract and Manual Entry.
- Accept multiple PDFs, classify/extract with bounded parallelism, show per-file progress/errors, and retain successful items when others fail.
- Review document type, policy details, confidence indicators, coverages/limits, vehicles, drivers, interests, and extraction repair notes.
- Handle non-extractable documents, multi-policy selection, duplicates/no-op updates, endorsements, renewals, replacements, same-customer links, and new policy saves.
- Application-sourced policies remain Pending; exact duplicate re-extraction must not create history/document/field rows.
- Manual entry validates required identity/policy fields and saves through `PolicyReviewService`.

## Server-rendered UX improvements

Model extraction as durable jobs with resumable queue state, per-file status, retry, cancellation, and explicit unsaved-change protection. Use a review workspace with stable sections and diff-first duplicate decisions rather than Streamlit rerun sequencing.

## Information architecture and visual elements

Page-level mode switch; upload zone/manual form; queue rail; selected-document preview/evidence; structured review workspace; duplicate/relationship decision panel; persistent save/skip controls. Data-dense coverage, vehicle, and driver content remains table/form based. Reusable candidates: `UploadQueue`, `JobProgress`, `DocumentPreview`, `ReviewTabs`, `ConfidenceField`, `CoverageEditor`, `CollectionEditor`, `DiffViewer`, `RelationshipDecision`, `StickyActionBar`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Upload PDFs | Valid files and API configured | Create extraction jobs/queue | ExtractionRun lifecycle begins | Invalid files rejected individually; successful jobs continue |
| Retry failed item | Failed/cancelled job with readable unexpired source PDF | Replay-safe new attempt and visible status | Create one fresh job/source artifact per retry action key | Explain re-upload or conflict guidance; never render a blank page/fragment |
| Select extracted policy | Multi-policy result | Load chosen candidate | None | Require explicit selection before review |
| Save reviewed item | Valid review and decision | Persist/link policy and advance queue | Policy/extraction provenance/audit mutation | Keep edits and show actionable field/global errors |
| Choose renewal/replacement/same customer | Existing match | Save defined relationship | Policy link/lifecycle mutation | No partial relationship state on failure |
| Skip item | Review item active | Remove/mark skipped and advance | Record lifecycle outcome as applicable | Confirmation when edits exist |
| Submit manual entry | Required fields valid | Create policy | PolicyReviewService save | Inline validation; do not clear form |

## User flows

Primary upload: add PDFs → extraction jobs → review first result → resolve duplicate/relationship → save → continue queue. Alternatives: partial batch failure; non-extractable skip; application forced Pending; endorsement path; no-op duplicate link; manual entry; navigation with unsaved edits.

## State model

States include API missing, idle, drag validation, uploading, queued, extracting, partial completion, failed/retryable, non-extractable, multi-policy choice, review dirty/valid/invalid, duplicate preview, relationship choice, saving, saved, skipped, and queue complete. Job state must survive refresh; unsaved field edits require explicit persistence strategy and leave confirmation.

## Data and validation

Display document metadata, extraction outcome/evidence, canonical policy/customer/carrier dates, coverage rows/limit structure, vehicles, drivers, interests, confidence, and duplicate diffs. Backend owns ontology, normalization, recency, application status, no-op semantics, and data integrity. Enforce PDF limits and server-side validation; absent source fields remain null/empty.

## Backend and HTTP trace

- Services: extraction service, `AppRuntime.extraction_runs()`, `AppRuntime.policy_review()`, policy query/persistence delegates and provenance services.
- Capabilities: create/list/read/cancel/retry extraction jobs; fetch review payload/evidence; duplicate preview; relationship choices; validate/save/skip reviewed item; manual create.
- Mutations require idempotency keys and stable job/item ids. Do not hold an HTTP request open for the full extraction batch.

## Security, audit, telemetry, and performance

Authorize uploads and policy mutations; malware/content controls belong server-side. Audit extraction failures, reviewed saves, relationship actions, manual saves, and skips through application services. Telemetry captures job latency/outcomes and provider usage without document contents. Bound file size/count, parallel workers, preview memory, and table rendering.

## Accessibility and responsive behavior

Upload supports keyboard file selection. Progress includes text and announcements without excessive live-region noise. Review labels associate confidence and errors; tabs are keyboard-operable; diff additions/removals are not color-only. Mobile may stack queue/preview/form but must retain a persistent route to queue and actions; complex editing targets tablet/desktop without blocking read-only mobile review.

## Acceptance criteria and parity checklist

- [ ] Upload, partial failure, retry, manual entry, review, duplicate, relationship, save, skip, and completion are testable.
- [ ] Application Pending and no-op duplicate invariants are explicit and server-owned.
- [ ] Coverage ontology and canonical limits are never reimplemented client-side.
- [ ] Refresh-safe job state and idempotent mutations are specified.
- [ ] Unsaved edits and validation errors survive recoverable failures.
- [ ] Audit/provenance outcomes match current services.

## Dependencies, sources, and decisions

Uses FC-03 as the detailed workflow and FC-01 for existing-policy choices. Exact job transport (polling, SSE, or websocket) is deferred to API architecture; the capability must support resumability.
