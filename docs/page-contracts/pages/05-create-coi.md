# Create COI contract

| Field | Value |
|---|---|
| Contract ID | `PC-05` |
| Surface type | Document composition page |
| Route or entry point | Conceptual `/coi/create?policyId=...` |
| Roles | Operator, admin |
| Migration wave | 4 |
| Status | Approved |
| Backend sources | `views/create_coi.py`, `views/coi/*`, `core/application/coi_workflow.py`, `core/application/coi_delivery.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `web/routes/coi.py` |

> **Progress note (2026-07-16, end of day):** Wave 4 is code-complete on `/coi/create`: coverage toggles, GL presets including Custom, operations description, Lienholder vehicle multiselect, editable insured/holder fields, Comp/Coll deductibles, live PDF preview (optional PDF.js enhancement), single-PDF and bulk-ZIP generation, and Gmail single/bulk prepare-confirm-reconcile via `coi_gmail_drafts` / `CoiCompositionService`. Status remains Approved (not Implemented): cutover, browser/accessibility, operator-parity, and rollback evidence are still outstanding.
>
> **UX remediation note (2026-07-17):** The selected-policy rail now has an explicit content inset and responsive wrapping; Create COI displays authoritative persisted drivers or an empty state; and holder selection uses a bounded 10-result HTMX search with an independent selected collection and a server-enforced 25-holder maximum. The project venv passes the added browser viewport/200%-zoom and holder-keyboard regressions.
>
> **Visual-parity note (2026-07-20):** The HTMX page now follows the production Streamlit composition hierarchy: policy and mode first, selected-policy context, compact white insured/holder/options/coverage/operations sections, and a sticky live-preview panel on wide screens that stacks at compact widths. Existing routes, field names, HTMX targets, validation, generation, and delivery contracts are unchanged.
>
> **Post-generation note (2026-07-20):** After successful generate, `/coi/create` surfaces on-page download, optional auto-download, and Gmail draft banner/actions (in addition to the job-status page). Delivery still uses authorized job artifacts and backend Gmail prepare/confirm/reconcile.

## Goal and boundaries

Create accurate single-holder or bulk certificates from an eligible policy, preview generated PDFs, download them, and optionally create Gmail drafts. Entry is navigation or a policy handoff from Dashboard/Database; successful exits are downloaded/generated documents or recorded Gmail draft results. Coverage interpretation and PDF generation remain backend-owned.

## Parity baseline

- Select a policy using current recency/search rules and keep navigation-provided selection.
- Edit/reset insured fields, choose single versus bulk mode, configure operations/description/font size, holders, coverages, GL limit presentation, vehicles, and holder-specific operations.
- Validate missing/error and warning conditions before generation.
- Generate one or multiple PDFs, preview, download individual/bulk ZIP output, open compose fallback, or create Gmail drafts with confirmation and partial-result handling.
- Surface Gmail connect/callback/disconnect state and preserve server-side credentials.

## Server-rendered UX improvements

Use an explicit step/workspace model—policy, insured, certificate details, coverage/vehicles, holders, review/delivery—without forcing completion in a rigid wizard. Autosave only non-sensitive local draft state with clear provenance and provide side-by-side validation/preview on wide screens.

## Information architecture and visual elements

Policy context header; mode control; composition sections; holder list/editor; coverage/vehicle controls; validation summary; preview/delivery panel. Desktop may use editor plus preview; narrow layouts stack and provide a persistent review action. Reusable candidates: `PolicyContext`, `ResettableField`, `COIModeSwitch`, `OperationsEditor`, `HolderEditor`, `CoverageSelector`, `VehicleSelector`, `ValidationSummary`, `PdfPreview`, `DeliveryActions`, `BatchResult`.

## Interactions and results

| Trigger | Preconditions | Result | Backend effect | Failure behavior |
|---|---|---|---|---|
| Select/change policy | Eligible result | Reset/reconcile policy-derived form defaults | Read COI payload | Confirm before discarding dirty overrides |
| Reset section | Policy selected | Restore canonical policy values | None | Preserve unrelated sections |
| Change single/bulk mode | Valid current form | Reconfigure holder workflow | None | Confirm destructive mode-specific draft loss |
| Generate preview/PDF | Blocking validation clear | Render preview and delivery actions | Generate PDF and record production as defined | Show field/global errors; keep form |
| Download PDF/ZIP | Generated artifact valid | Browser download | Record COI audit through delivery service | Expired artifact regenerates or reports retry path |
| Create Gmail draft(s) | Connected account and explicit confirmation | Per-holder success/partial results | Idempotent email operations and audit | Preserve successes; reconcile ambiguous provider outcomes |

## User flows

Primary single: choose policy → review insured → configure certificate/coverages → add holder → validate → preview → download or Gmail draft. Bulk: choose policy → configure shared details → select holders → customize holder data if needed → confirm batch → receive per-holder outcomes. Alternatives include Gmail unavailable, validation warnings, expired preview, policy change with dirty state, and partial batch failure.

## State model

No selection, loading policy, ineligible/missing policy, clean/dirty form, validation warnings/errors, generating, preview ready, artifact expired, delivery confirmation, sending, per-item success/failure/ambiguous, and completed. Preserve form through recoverable generation/provider failures; clear provider operations only through explicit action/retention.

## Data and validation

Display/collect policy identity, insured name/address, operations descriptions, holder data, selected coverage/limit presentation, vehicles, certificate mode, and delivery recipients. Backend owns canonical COI payload, coverage derivation, GL rules, validation, holder data, PDF bytes, and Gmail operations. Do not persist generated PDFs or OAuth credentials in browser storage.

## Backend and HTTP trace

- Services: `AppRuntime.coi_workflow()`, `AppRuntime.coi_delivery()`, Gmail credential/draft operation services, portfolio/policy query.
- Capabilities: policy COI summary; validate composition; generate/refresh artifact; download; prepare/confirm/reconcile single or batch Gmail operations.
- Generation and delivery use stable operation ids and explicit confirmation; large/bulk work may be asynchronous.

## Security, audit, telemetry, and performance

Authorize policy/document access and holder/recipient operations. Audit generation/download/draft actions through application services; telemetry captures counts/outcomes, not PDF/customer contents. Use short-lived download handles, bounded preview resolution, and per-holder status. Gmail credentials never reach the frontend.

## Accessibility and responsive behavior

Use semantic sections and fieldsets; associate warnings/errors with controls; make reset actions explicit; announce preview/delivery status. PDF preview has a download alternative and accessible metadata. Bulk results are a labeled table/list. Mobile supports composition and review without horizontal form overflow; dense preview may open full-screen.

## Acceptance criteria and parity checklist

- [ ] Single and bulk modes, policy resets, holders, coverage/vehicles, validation, preview, download, and Gmail are specified.
- [ ] Canonical COI/coverage/GL decisions remain backend-owned.
- [ ] Dirty-state policy changes and mode changes are safe.
- [ ] Partial/ambiguous Gmail outcomes are reconcilable and idempotent.
- [ ] Generated artifacts are short-lived and not browser-persisted.
- [ ] All delivery actions have audit outcomes.

## Dependencies, sources, and decisions

Uses FC-01, FC-04, and FC-05. Final editor/preview layout and step navigation await concept approval; exact artifact storage and async thresholds await API planning.
