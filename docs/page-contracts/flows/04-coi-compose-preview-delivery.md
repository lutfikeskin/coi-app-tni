# COI compose, preview, and delivery flow contract

| Field | Value |
|---|---|
| Contract ID | `FC-04` |
| Surface type | Document composition, artifact, and Gmail delivery flow |
| Route or entry point | PC-05 `/coi/create*` |
| Roles | Operator and admin with `COI_COMPOSE` |
| Current state | Implemented by the current web workflow |
| Backend sources | `web/routes/coi.py`, `web/presenters/coi.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `core/application/coi_delivery.py`, `core/application/coi_gmail_drafts.py` |

## Goal and boundaries

Turn policy and holder selections into a validated single PDF or bulk ZIP and, when requested, Gmail drafts. The browser submits form values and renders results; payload construction, PDF/ZIP bytes, artifact authorization, recipient validation, and Gmail retry safety remain server-owned.

## Current behavior

- Compose supports single or bulk mode, policy-derived insured values, holder records and per-certificate single overrides, Additional Insured/Certificate Holder/Lienholder types, coverage/GL controls, operations description, deductibles, and selected vehicles.
- `POST /coi/create/preview` validates submitted values and creates an independent owner-scoped expiring preview job/artifact. HTMX returns the preview fragment, which displays warnings/errors or an inline PDF iframe with browser fallback.
- `POST /coi/create/generate` uses an idempotency key to create a single PDF or bulk ZIP job. Job pages expose status and authorized preview/download routes.
- Gmail single and bulk actions are explicit. Bulk prepare creates one pending operation per holder, confirm processes the batch, discard clears prepared operations, and reconcile checks ambiguous single results. Per-holder outcomes preserve successful work and prevent duplicate drafts.
- The single **Gmail Draft** action creates the PDF-backed draft and opens the connected Gmail account's compose editor in a new tab. Draft status, manual links, validation errors and recovery controls render inline in the shared Gmail results panel on Create COI and on the job page without replacing the working form. A waiting tab is opened during the click gesture and navigated only after the HTMX result has swapped; unsuccessful requests close that tab. Without JavaScript the job page renders the same panel with the error or an **Open in Gmail** link; there is no same-origin handoff page.
- Delivery defaults capture the holder email and linked customer's primary email when certificates are generated, then validate and deduplicate them. The holder email goes to `To`; the customer primary email is added to `Cc` when available and not already a recipient. Single drafts can be left unaddressed; bulk preparation skips holders without a valid holder email. Ad-hoc holder email edits apply to that certificate only.
- **Gmail Drafts** in bulk mode renders the recipient review and subsequent results inline. Confirmation creates drafts with one PDF per holder; successful rows expose individual **Open in Gmail** links that open Gmail in a new tab. Reopening the same generated package resumes its existing batch.

## Interactions and states

| Trigger | Result | Failure behavior |
|---|---|---|
| Validate/preview | Ready preview or warnings/errors | Keep submitted selections and return `422` for invalid form data |
| Generate | Job/artifact status page or safe redirect | Validation/provider failure returns actionable error with submitted context |
| Preview/download | Private inline PDF or PDF/ZIP attachment | Missing, stale, unauthorized, or expired artifact returns not found |
| Prepare/confirm/discard bulk Gmail | Pending, confirmed, partial, or discarded batch | Confirmation mismatch/provider error preserves prior outcomes |
| Retry/reconcile single Gmail | Updated authoritative status | Ambiguous result is reconciled before another create attempt |

States include unselected/ineligible, clean/dirty form, validating, preview ready/expired/failed, job queued/running/succeeded/failed, and Gmail pending/sending/partial/ambiguous/succeeded/failed. Preview state is server-owned and independent per request; no browser draft store is used.

## Data, security, and accessibility

COI services own policy eligibility, holder lookup, coverage/GL projection, payload, artifacts, job status, recipient validation, and retention. Capability and actor scoping protect policy/jobs/artifacts; CSRF protects form posts; idempotency guards generation and Gmail operations. Artifacts are private, no-store, and `nosniff`; credentials and raw document content are not logged or returned in audit metadata. Use labels, linked validation summaries, announced HTMX preview status, accessible PDF title/download fallback, text outcomes, and stacked narrow-screen sections.

## Dependencies

Implements PC-05 and uses FC-05 for Gmail authorization. Job operations and artifact storage own lifetime and authorization.
