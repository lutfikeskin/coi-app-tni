# COI compose, preview, and delivery flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-04` |
| Surface type | Document composition and external-action flow |
| Route or entry point | PC-05 after policy selection |
| Roles | Operator, admin |
| Migration wave | 4 |
| Status | Approved |
| Backend sources | `views/create_coi.py`, `views/coi/bulk_ui.py`, `views/coi/holder_ui.py`, `views/coi/preview_ui.py`, `views/coi/coi_draft_flow.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `web/routes/coi.py` |

> **Progress note (2026-07-16):** Wave 4 Increment 4 progressed coverage toggles, GL $1M/$2M presets, and operations description via shared `coi_coverage_overrides` before validate/generate. Status remains Approved (not Implemented) pending cutover evidence.
>
> **Progress note (2026-07-20):** Lienholder vehicles, live preview/download, and Gmail single/bulk prepare-confirm-reconcile are live on `/coi/create` (including post-generation actions on the compose page). Do not treat Gmail delivery as Streamlit-only.

## Goal and boundaries

Convert a selected policy and user-reviewed certificate choices into correct single or bulk ACORD PDFs and explicit delivery outcomes. The frontend never constructs the canonical COI payload, generates the PDF, holds Gmail credentials, or decides provider retry safety.

## Parity baseline

Single/bulk mode; policy-derived resets; insured/operations/holder/coverage/vehicle configuration; holder-specific operations; blocking validation and warnings; PDF generation/preview/download; ZIP bulk output; compose fallback; prepared Gmail operations; explicit confirmation; one Gmail client per batch; per-holder success/failure; ambiguous-result reconciliation; retention cleanup.

## Server-rendered UX improvements

Provide continuously visible validation, draft-safe policy/mode changes, deterministic step completion, server artifact status, and a delivery center with per-holder retry/reconciliation. Keep bulk shared versus holder-specific values explicit.

## Information architecture and visual elements

Composition workspace; shared policy/insured/certificate regions; holder collection; validation panel; preview artifact; delivery method/actions; batch results. Reusable candidates: `CompositionSection`, `HolderCollection`, `ValidationPanel`, `ArtifactViewer`, `DeliveryConfirmation`, `DeliveryResultTable`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Validate | Draft changed or requested | Blocking errors/warnings | Server validation | Map errors to fields/sections; keep draft |
| Generate/refresh | Valid draft | New short-lived artifact/version | PDF generation/audit as defined | Previous artifact marked stale; retry safe |
| Download | Ready artifact | PDF/ZIP download | Delivery audit on completed action | Expired handle offers regeneration |
| Prepare Gmail | Ready artifact + recipients | Confirmation summary | Create prepared operations | No provider call before confirmation |
| Confirm delivery | Matching confirmation token | Per-holder results | Idempotent provider operations/audit | Reconcile ambiguous outcomes before retry |
| Retry failed holder | Confirmed safe retry | Updated item result | Reuse operation semantics | Successful items are never duplicated |

## User flows

Primary single: compose → validate → generate → inspect → download/draft. Bulk: define shared data → holders/overrides → validate all → generate → confirm delivery → inspect per-holder results. Alternatives: warnings accepted, validation errors corrected, artifact expires, Gmail disconnected, provider partial/ambiguous response, safe retry, and cancellation.

## State model

Draft clean/dirty; validation unknown/valid/warning/invalid; artifact none/generating/ready/stale/expired/failed; delivery unprepared/prepared/confirmation-mismatch/sending/partial/ambiguous/succeeded/failed. Draft and operation lifetimes are distinct. Regeneration invalidates old delivery preparation.

## Data and validation

Display/collect composition concepts listed in PC-05, generated artifact metadata, and delivery recipient/result data. Backend owns holder lookup, validation, payload construction, coverage/limit projection, PDF bytes, filenames, operation confirmation hash, Gmail behavior, and retention.

## Backend and HTTP trace

- Services: COI workflow, delivery, draft operations, Gmail credentials, backup/artifact support as currently composed.
- Capabilities: validate composition; create/read/regenerate artifact; secure preview/download; prepare/confirm/status/reconcile/retry delivery batch.
- Use stable composition/artifact/operation ids, idempotency, short-lived access, and provider-safe reconciliation.

## Security, audit, telemetry, and performance

Authorize every policy/artifact/recipient action. Prevent IDOR on artifact handles. Audit COI generation/download and Gmail draft outcomes without storing PDF bytes in audit metadata. Telemetry records counts/latency/errors. Bound bulk holder counts, generation concurrency, preview size, and retained operation attachments.

## Accessibility and responsive behavior

Validation summary links to fields; generated preview has accessible document title/metadata and download alternative. Confirmation describes number of recipients/artifacts and external effect. Results are text/status, not color alone. Mobile supports full flow with stacked sections and full-screen preview.

## Acceptance criteria and parity checklist

- [ ] Single/bulk, shared/holder-specific data, validation, generation, preview, download, and delivery are represented.
- [ ] Artifact and delivery state machines are separate and refresh-safe.
- [ ] Confirmation tokens prevent form/result mismatch.
- [ ] Partial/ambiguous delivery never duplicates successful drafts.
- [ ] Canonical payload/PDF/Gmail logic remains backend-owned.
- [ ] Audit and retention behavior is explicit.

## Dependencies, sources, and decisions

Implements PC-05 and depends on FC-05. Exact composition draft persistence, artifact store, and async transport await architecture decisions.
