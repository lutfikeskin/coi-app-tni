# Create COI contract

| Field | Value |
|---|---|
| Contract ID | `PC-05` |
| Surface type | Document composition page |
| Route or entry point | `/coi/create*` |
| Roles | Operator and admin with `COI_COMPOSE` |
| Current state | Available in the web application |
| Backend sources | `web/routes/coi.py`, `web/presenters/coi.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `core/application/coi_delivery.py`, `core/application/coi_gmail_drafts.py` |

## Goal and boundaries

Compose a single certificate or a bulk holder package from an eligible policy, inspect a server-generated PDF preview, download the result, and optionally create Gmail drafts. The browser submits selections and form overrides. Policy data, coverage interpretation, payload construction, PDF/ZIP generation, artifact access, and Gmail operations remain server-owned.

## Current behavior

- `GET /coi/create` accepts `policy_id`, `holder`, and `mode=single|bulk` query state. The page uses the query state for deep links and refreshes.
- Policy search (`GET /coi/create/search`) returns up to ten results. Holder search (`GET /coi/create/holder-search`) returns bounded library results. Selection actions update the workspace through redirects or HTMX fragments.
- The compact three-step layout is policy and mode, holder and certificate type, then insured/operations/coverage and preview/delivery. Single mode supports one holder; bulk mode enforces the server `MAX_BULK_HOLDERS` limit. Lienholder mode exposes covered vehicle selection.
- Insured and single-holder fields are submitted as per-certificate overrides. The page states that ad-hoc holder edits are not saved to the holder library. Coverage toggles, GL presets/custom limits, operations description, deductibles, vehicle selection, and font size are parsed and validated server-side.
- The generate form sends an idempotency key. While the composition is valid, HTMX posts `/coi/create/preview` on load and after changes with a 600 ms delay. The service creates an independent, owner-scoped, expiring preview job and PDF artifact; invalid selections produce an error fragment and no visible draft artifact.
- A successful preview renders an inline PDF iframe and a browser open/download fallback. Single mode can download from the preview; generation creates a PDF or ZIP job and its status page exposes artifact preview/download and Gmail actions.
- Gmail delivery is explicit. Single delivery creates or safely retries one draft; ambiguous status can be reconciled. Bulk delivery prepares one draft per holder, then requires confirmation and supports discard, resume, and per-holder outcomes. Successful operations are not duplicated.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open/restore workspace | `GET /coi/create` | Full page or shell context with current query selection | Missing policy or ineligible policy shows an actionable state |
| Search policy | `GET /coi/create/search` | HTMX policy result fragment | Empty or stale result state remains visible |
| Search holder | `GET /coi/create/holder-search` | HTMX holder result fragment | Empty library/search state remains visible |
| Select policy/holder | `POST /coi/create/select-policy`, `/coi/create/select-holder` | URL-backed workspace update | Invalid selection or bulk-limit violation returns validation feedback |
| Add/clear holders | `POST /coi/create/holders`, query clear action | Updated selected-holder collection | Duplicate or over-limit selection is rejected |
| Change certificate type | `POST /coi/create/compose-defaults` | Coverage/lienholder section fragment | Invalid type preserves current form |
| Refresh preview | `POST /coi/create/preview` | Preview fragment with ready/error/warning state | `422` field/global errors preserve selections; selection errors leave no draft visible |
| Generate | `POST /coi/create/generate` | Redirect to artifact/job or safe Gmail path | Validation/provider errors return to the workspace with submitted values |
| View/download artifact | `GET /coi/create/preview/{job_uuid}/artifact*`, `/coi/create/jobs/{job_uuid}/{preview|artifact}` | Private inline or attachment response | Missing, stale, unauthorized, or expired artifact returns not found |
| Gmail single | `POST /coi/create/jobs/{job_uuid}/gmail-draft`, `/reconcile` | Draft result or reconciled state | Preserve prior result and surface retry/reconcile guidance |
| Gmail bulk | `POST .../gmail-drafts/{prepare|confirm|discard}` | Prepared, confirmed, partial, or completed holder results | Per-holder failures do not duplicate successful drafts |

## Data, validation, and security

The server owns policy eligibility, canonical insured/carrier values, holder lookup, coverage and GL limits, vehicle selection, PDF/ZIP bytes, recipient validation, and retention. All routes enforce `COI_COMPOSE` and scope policy, jobs, and artifacts to the actor. CSRF protects posts; generation uses idempotency; artifact routes are private, no-store, and `nosniff`. Provider tokens and raw PDF data never enter browser persistence, logs, or audit metadata. Audit records cover generation, download, and Gmail outcomes.

The form uses semantic sections and field labels, visible validation summaries, `aria-live` preview status, an iframe title, and browser download controls. On compact screens the editor and preview stack while preserving all fields and actions.

## Dependencies

Uses FC-01 for policy/holder selection, FC-04 for composition and delivery, and FC-05 for Gmail authorization. The artifact store and job operations service own preview/generation lifetime and status.
