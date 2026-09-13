# Process Policies contract

| Field | Value |
|---|---|
| Contract ID | `PC-03` |
| Surface type | Upload, job queue, review, and manual-entry workspace |
| Route or entry point | `/policies/process`, `/policies/process/jobs/{job_uuid}*`, `/policies/process/manual`, `/policies/process/runs/{run_id}` |
| Roles | Operator and admin with `POLICY_WRITE`; uploads also require extraction jobs enabled |
| Current state | Available in the web application |
| Backend sources | `web/routes/process_policies.py`, `web/presenters/process_policies.py`, `web/presenters/process_policies_decision.py`, `core/application/extraction_jobs.py`, `core/application/extraction_review.py`, `core/application/extraction_runs.py` |

## Goal and boundaries

Turn bounded insurance PDF uploads or manual entries into reviewed policy records with provenance and safe partial-batch behavior. The browser submits files and review choices; classification, extraction, validation, duplicate matching, canonicalization, relationship decisions, and persistence remain backend responsibilities.

## Current behavior

- `GET /policies/process` renders upload controls, queue status, settled activity, and run history. Upload accepts bounded PDF files and canonical policy/document routing metadata.
- Each accepted file is a durable extraction job. The queue exposes per-file queued/running/succeeded/failed/cancelled state, status polling, retry, cancel, and discard of failed jobs.
- A successful job can be opened at `/review`. Review shows source PDF, extracted fields, evidence/confidence metadata, collection editors, deterministic disposition/reason codes, duplicate/customer matches, changed-only diff, and relationship choices.
- Review drafts are actor-scoped and can be saved or discarded. Save uses an idempotency key and expected draft version; existing-policy updates require explicit `confirm_existing_update`. `PASS` queue items can be saved directly; `REVIEW` and relationship decisions require the review path. Skip advances to the next review item.
- `/policies/process/manual` provides a server-validated manual policy entry route. `/policies/process/runs/{run_id}` shows technical extraction run history without exposing raw provider output.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Upload batch | `POST /policies/process/uploads` | Queue entries and redirect/fragment | Reject non-PDF, oversized, empty, or invalid metadata without losing other accepted files |
| Poll queue/job | `GET /policies/process/queue/status`, `/jobs/{id}/status` | Updated HTMX status | Preserve current queue on transient response failure |
| Cancel/discard/retry | `POST /jobs/{id}/{cancel|discard|retry}` | Updated queue/status | Reject unsafe state transition and retain authoritative status |
| Open review/document | `GET /jobs/{id}/review`, `/document` | Review page or private PDF | Unknown, unauthorized, unavailable, or expired item returns not found/error |
| Save draft | `POST /jobs/{id}/review/draft` | Saved or refreshed draft fragment | Version/validation conflict preserves submitted edits |
| Discard draft | `POST /jobs/{id}/review/draft/discard` | Current extraction values restored | Stale discard reports conflict |
| Save/skip | `POST /jobs/{id}/{save|skip}` | Policy result or next review | Validation, duplicate, relationship, or idempotency failure preserves review state |
| Manual entry | `GET/POST /policies/process/manual` | Create/update policy result | Field errors return the manual form with entered values |

## Data, validation, and security

PDF magic/type, size, page and job limits are checked server-side. Review editors submit allowlisted scalar, collection, and coverage limit fields; the backend owns canonical values and disposition precedence (`BLOCK` over `REVIEW` over `PASS`). Confidence is displayed as model metadata and does not determine authority. Every route is capability checked and actor scoped. Source documents, policy identifiers, provider responses, and secrets are not logged. Audit/provenance records cover upload, extraction, review, save, skip, retry, and cancellation outcomes.

Use labeled file controls, text progress and error summaries, PDF alternative access, keyboard-operable editors/actions, non-color diff markers, and stacked queue/PDF/form regions on narrow screens.

## Dependencies

Uses FC-01 for matching existing policies and FC-03 for the complete upload/review/save flow. Database owns saved policy detail and history.
