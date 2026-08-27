# Extraction upload, review, and save flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-03` |
| Surface type | Long-running document workflow |
| Route or entry point | PC-03 upload/review workspace |
| Roles | Operator, admin; extraction API required |
| Migration wave | 3 |
| Status | Approved |
| Backend sources | `views/process_policies_extraction.py`, `views/process_policies_review*.py`, `views/process_policies_endorsement.py`, `core/application/extraction_jobs.py`, `core/application/extraction_review.py`, `web/routes/process_policies.py`, extraction/application services |

> **Progress note (reconciled 2026-07-28):** Wave 3 upload/job, bounded multi-file queue/cancel/retry, PDF/evidence/confidence review, scalar/collection/flat-limit editors, owner-scoped drafts, manual/endorsement paths, customer and duplicate decisions, full update diff, explicit update-versus-create, relationship actions, and per-document save/skip continuation are present. Existing-policy updates require `confirm_existing_update=True` (see `EXTRACTION.md` re-extraction semantics). Status remains Approved (not Implemented) pending focused scenario coverage, operator parity, staging telemetry, per-workflow flags, rollback, platform soak/recovery, and cutover evidence.
>
> **Happy-path note (2026-08-19):** Operators save clean documents from the workspace Ready list. Review is optional unless an existing policy must be confirmed. Succeeded job URLs redirect into review; review-save of a remaining batch item opens the next review, not another job interstitial.
>
> **Review-disposition note (2026-08-27):** System disposition is deterministic (`BLOCK` > `REVIEW` > `PASS`) and uses bounded reason codes from extractability and M9 validation. Queue direct-save is PASS-only; human reviewed save/discard and duplicate/no-op behavior remain unchanged. Confidence remains historical model metadata and cannot affect ordering or authority.

## Goal and boundaries

Turn uploaded insurance PDFs into reviewed, correctly related policy records with durable provenance and safe partial-batch behavior. The browser orchestrates user choices; classification, extraction, evidence, canonicalization, comparison, lifecycle, and persistence remain backend responsibilities.

## Parity baseline

Validate/upload batches; show bounded parallel extraction status; friendly per-file errors; record extraction run lifecycle; retain successful results; review document/product classifications, deterministic system disposition/reason codes, and multi-policy results; edit extracted scalars/collections with confidence/evidence; handle non-extractable skip, applications, endorsements, duplicate/no-op updates, renewal/replacement/same-customer relationships; save and advance queue.

## Server-rendered UX improvements

Persist queue/job state server-side, permit refresh/resume, show document preview and field evidence beside review, centralize blocking errors/warnings, and expose a clear diff/relationship decision step. Avoid implicit rerun state and hidden action outcomes.

## Information architecture and visual elements

Focused upload panel; semantic active-job list; collapsed settled activity and technical run history; per-document completion decision; PDF-left/data-right review workbench; grouped field/collection editors; collapsed changed-only duplicate diff; relationship actions; persistent save/discard controls. Use tables only for genuinely tabular policy collections and comparisons.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Start batch | Valid PDFs/API | Durable jobs and queue | ExtractionRun records/usage | Invalid items fail individually |
| Cancel/retry item | Cancellable/retryable state | Updated attempt status | Lifecycle/audit as defined | Completed items unaffected |
| Edit review field/row | Review item loaded | Dirty validated draft | None until save | Preserve value and evidence context |
| Preview duplicate/diff | Identity sufficient | Existing match/change summary | Read comparison | Ambiguity requires user decision |
| Save new/update/no-op | Valid decision | Canonical result and provenance | Transactional application-service mutation | Idempotent retry; no partial history/provenance |
| Save relationship/endorsement | Valid target/type | Linked lifecycle result | Policy link/transaction mutation | Preserve decision and show failure |
| Skip | Active item | Advance queue | Record outcome where required | Confirm dirty edits |

## User flows

Primary: batch upload → per-item extraction on the workspace → save from the Ready list, or open review when editing or confirming an update → save → next review or back to the workspace. Each file keeps an independent decision even when uploaded in one batch. Changed existing policies require the operator to view/affirm the update comparison on the review form before persistence. Branches: retry failure; skip non-extractable quote; select one policy from multi-policy doc; application saves Active; endorsement; exact duplicate no-op link; renewal/replacement/same-customer; cancel/resume batch.

## State model

Define batch and item state machines separately. Batch: validating, queued/running, partial, complete, cancelled. Item: queued, routing, extracting, failed, extracted, review dirty, decision required, saving, saved, skipped. Store durable server status and timestamps; client drafts have explicit persistence/expiry. Ambiguous save response reconciles by idempotency key/status endpoint.

## Data and validation

Display extraction run/document ids, stage/outcome/error class, document/product types, raw/canonical reviewed fields, per-field confidence/evidence, coverage rows/limits, vehicles/drivers/interests, match/diff/relationship choices. Backend owns all domain validation and exact duplicate invariants. Human corrections—not confidence or unchanged saves—feed quality truth.

## Backend and HTTP trace

- Services: extraction pipeline adapter, extraction runs, policy review/persistence, document provenance, corrections/quality, policy lifecycle/transactions.
- Capabilities: batch/job creation and status; artifact/evidence review DTO; validate draft; duplicate/diff preview; save new/update/no-op/relationship/endorsement; skip/cancel/retry.
- Use stable ids, idempotency keys, transactional saves, bounded uploads, and progress transport independent of page lifetime.

## Security, audit, telemetry, and performance

Authorize uploads/review/mutations, validate content server-side, and use short-lived document preview access. Audit run failure and reviewed save outcomes through services. Telemetry records stages, latency, tokens/cost, and errors without raw policy content. Limit file count/size, worker concurrency, polling frequency, preview memory, and editor rows.

## Accessibility and responsive behavior

Textual progress and statuses, accessible file selection/removal, native disclosure controls, evidence relationships, labeled confidence, keyboard-operable editors, error summaries, and non-color diffs are required. Focus advances to the next item heading after save/skip. Tablet/desktop is the full side-by-side editing target; narrower layouts stack the PDF before the data while preserving every decision action.

## Acceptance criteria and parity checklist

- [ ] Batch and item state machines cover partial completion and resume.
- [ ] All review branches and relationship outcomes are represented.
- [ ] Exact duplicate no-op creates no prohibited history/document/field rows.
- [x] Applications are bound evidence and save Active; quotes remain non-extractable.
- [ ] Human correction semantics are preserved.
- [ ] Idempotent save reconciliation prevents duplicate mutations.
- [x] Successful web extraction stays on the workspace Ready list (Save plus Review) instead of auto-saving. A succeeded job URL with a usable review payload continues into review.
- [x] Changed existing-policy saves require explicit server-enforced update confirmation via `confirm_existing_update` and expose a collapsed changed-only comparison.

## Dependencies, sources, and decisions

Implements PC-03 and uses FC-01. Upload/job transport uses flag-gated durable jobs with HTMX status polling; draft persistence duration and document preview technology remain API/design decisions.
