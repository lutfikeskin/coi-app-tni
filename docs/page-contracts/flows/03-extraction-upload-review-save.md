# Extraction upload, review, and save flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-03` |
| Surface type | Durable document extraction and review workflow |
| Route or entry point | PC-03 upload, queue, job, review, and manual routes |
| Roles | Operator and admin with `POLICY_WRITE`; upload requires extraction jobs enabled |
| Current state | Implemented by the current web workflow |
| Backend sources | `web/routes/process_policies.py`, `web/presenters/process_policies.py`, `web/presenters/process_policies_decision.py`, `core/application/extraction_jobs.py`, `core/application/extraction_review.py`, `core/application/extraction_runs.py` |

## Goal and boundaries

Process bounded insurance PDFs into reviewed policy records with provenance and independent per-file outcomes. The browser submits review choices; extraction, validation, duplicate matching, relationship decisions, canonicalization, and persistence remain backend-owned.

## Current behavior

- Upload creates one durable extraction job per accepted PDF. The queue polls server status and shows queued, running, succeeded, failed, cancelled, and settled states.
- Failed jobs expose retry when the source artifact is available, cancel applies to cancellable jobs, and discard removes a failed queue item from the workspace.
- A review page shows the source document, extracted scalars/collections/limits, evidence and confidence metadata, deterministic `BLOCK`/`REVIEW`/`PASS` disposition, match/diff, customer choice, and relationship actions.
- Review draft values are actor-scoped and stored server-side. The form carries an expected draft version; save/discard are explicit. Save uses an idempotency key, and existing-policy updates require `confirm_existing_update`.
- Queue direct save is available for `PASS` items. Human review can save, skip, or continue to the next pending item. Manual entry is a separate validated route and quote documents remain non-extractable.

## Interactions and states

| Trigger | Result | Failure behavior |
|---|---|---|
| Upload batch | Independent jobs and queue rows | Invalid PDF, size, limit, or metadata error affects only the rejected file |
| Poll/retry/cancel/discard | Updated authoritative status | Invalid state transition leaves the row and status intact |
| Open document/review | Private source or review page | Unknown, unauthorized, unavailable, or expired job returns an error |
| Edit/save draft | Refreshed actor-scoped review draft | Validation or version conflict retains submitted values |
| Save policy | Canonical create/update/no-op/relationship result | Idempotent retry prevents duplicate mutation/history/provenance |
| Skip | Record disposition and open next review where available | Dirty edits remain until explicitly handled |

## Data, security, and accessibility

PDF type/size/page limits and allowlisted review fields are validated server-side. Backend disposition and canonical policy rules are authoritative; confidence is descriptive metadata. Capability, actor, and tenant scoping protect jobs, documents, drafts, and policy writes. Audit/provenance records cover upload, extraction, review, save, skip, retry, and cancellation without raw documents or provider responses. Use textual status/error summaries, labeled editors, evidence relationships, non-color diff cues, keyboard actions, and stacked PDF/form regions on compact screens.

## Dependencies

Implements PC-03 and uses FC-01 for existing-policy matching. Database owns the saved policy projection and history.
